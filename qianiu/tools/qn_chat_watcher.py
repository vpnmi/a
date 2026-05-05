r"""
千牛消息 Watcher (production-ready)
====================================
基于 qn_explore_all.py 实证的结构:

窗口树:
  ChatView (接待中心)
   ├─ Pane: AI 咨询摘要
   ├─ Pane: 智能客服 (右侧客户信息卡)
   └─ Pane: 千牛消息聊天 (中间消息历史)
        └─ Document 'Chrome_RenderWidgetHostHWND'
              ├─ Text "<sender>YYYY-M-D HH:MM:SS"  ← 消息容器
              │   ├─ Group "<sender>" 或 Text "<time>"
              │   └─ Group "<content>"  ← ★ 消息正文
              ├─ Text "已读"  (我方已发)
              └─ Group "最新消息"  ← 未读分界

每个消息容器 Text 的 Name 形如:
  - 客户:  "定义新局势2026-4-28 21:30:53"
  - 我方:  "2026-4-28 21:35:24tb423108116229:乔峰"

工作流:
  1. 找 ChatView 窗口
  2. 找 Document '千牛消息聊天'
  3. 周期扫所有消息容器 Text 节点
  4. 解析每条:sender / time / content / direction (in/out)
  5. 检测新增 + direction='in' 的(客户新消息)
  6. AI 生成回复
  7. 找输入框(在 ChatView 内) → SetValue → Enter

用法:
    python qn_chat_watcher.py --discover         # 一次性 dump 关键控件
    python qn_chat_watcher.py --dry-run          # 检测但不发
    python qn_chat_watcher.py --confirm          # 每条手动确认
    python qn_chat_watcher.py                    # 自动
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

try:
    import uiautomation as auto
except ImportError:
    print("ERROR: pip install uiautomation comtypes psutil pyperclip", file=sys.stderr)
    sys.exit(2)

REPO = Path(r"c:\Users\li\Desktop\curosr\qianiu")
DEFAULT_LOG = REPO / ".secrets" / "chat_watcher.jsonl"

QN_PROCESSES = {'AliWorkbench.exe', 'AliRender.exe', 'AliWorkBenchAssist.exe', 'windmillworker.exe'}
TB_ID_RE = re.compile(r'tb\d{6,}', re.IGNORECASE)
# 消息容器 Text 的 Name 模式: "<sender><YYYY-M-D HH:MM:SS>" 或反过来
# 例: "定义新局势2026-4-28 21:30:53" / "2026-4-28 21:35:24tb423108116229:乔峰"
MSG_HEADER_RE = re.compile(
    r'^(?P<a>.*?)(?P<time>\d{4}-\d{1,2}-\d{1,2}\s+\d{1,2}:\d{1,2}:\d{1,2})(?P<b>.*?)$'
)


def find_qn_pids():
    pids = set()
    try:
        import psutil
        for p in psutil.process_iter(['pid', 'name']):
            try:
                if p.info['name'] in QN_PROCESSES: pids.add(p.info['pid'])
            except Exception: continue
    except ImportError: pass
    return pids


def safe_get(c, attr, default=''):
    try:
        v = getattr(c, attr)
        return v if v is not None else default
    except Exception: return default


def find_chatview_window(qn_pids):
    """ChatView class,接待中心窗口。"""
    desktop = auto.GetRootControl()
    for w in desktop.GetChildren():
        try:
            if w.ProcessId not in qn_pids: continue
            cls = safe_get(w, 'ClassName')
            if cls == 'ChatView' or '接待中心' in (safe_get(w, 'Name') or ''):
                return w
        except Exception: continue
    return None


def find_chat_document(window):
    """ChatView 内的 Document '千牛消息聊天' (Chrome_RenderWidgetHostHWND)。"""
    found = []
    def visit(c, d=0):
        if d > 8: return
        try:
            ct = safe_get(c, 'ControlType', 0)
            name = safe_get(c, 'Name') or ''
            cls = safe_get(c, 'ClassName') or ''
            if ct == 50030 and ('消息' in name or 'Chrome_RenderWidgetHostHWND' in cls):
                if '消息聊天' in name or '聊天' in name:
                    found.append((c, name))
        except Exception: pass
        try:
            for cc in c.GetChildren(): visit(cc, d + 1)
        except Exception: pass
    visit(window)
    if not found: return None
    # 优先含 '消息聊天'
    found.sort(key=lambda x: 0 if '消息聊天' in x[1] else 1)
    return found[0][0]


def find_input_box_for_chat(window):
    """聊天输入框:在 ChatView 内,排除 '搜索框',找下方的 Edit/Document。
    千牛输入框通常在最下方,大尺寸 Edit 控件。"""
    candidates = []
    def visit(c, d=0):
        if d > 15: return
        try:
            ct = safe_get(c, 'ControlType', 0)
            if ct in (50004, 50030):
                name = (safe_get(c, 'Name') or '').lower()
                if '搜索' in name: return  # skip search box
                r = c.BoundingRectangle
                w = r.right - r.left
                h = r.bottom - r.top
                if w >= 200 and h >= 30:
                    candidates.append(c)
        except Exception: pass
        try:
            for cc in c.GetChildren(): visit(cc, d + 1)
        except Exception: pass
    visit(window)
    if not candidates: return None
    # 取最靠下 + 较宽的
    candidates.sort(key=lambda c: (-c.BoundingRectangle.top, -(c.BoundingRectangle.right - c.BoundingRectangle.left)))
    return candidates[0]


def parse_msg_node(msg_node):
    """解析一个消息容器 Text 节点,返回 {sender, time, content, direction}。"""
    name = safe_get(msg_node, 'Name') or ''
    m = MSG_HEADER_RE.match(name)
    if not m: return None
    sender_part = (m.group('a') + m.group('b')).strip()
    time_part = m.group('time').strip()
    direction = 'out' if TB_ID_RE.search(sender_part) else 'in'
    sender = sender_part if sender_part else None

    # 收集子树所有非空 Name(任意 ControlType),然后排除式过滤
    all_names = []
    def walk(c, d=0):
        if d > 10: return
        try:
            n = (safe_get(c, 'Name') or '').strip()
            if n: all_names.append(n)
        except Exception: pass
        try:
            for cc in c.GetChildren(): walk(cc, d + 1)
        except Exception: pass
    walk(msg_node)

    # 排除清单
    EXCLUDE_EXACT = {sender_part, time_part, '菜单', '已读', name, ''}
    TIME_RE = re.compile(r'^\d{4}-\d{1,2}-\d{1,2}\s+\d{1,2}:\d{1,2}:\d{1,2}$')

    contents = []
    for n in all_names:
        if n in EXCLUDE_EXACT: continue
        if len(n) == 1 and 0xe000 <= ord(n) <= 0xf8ff: continue  # 私用区图标
        if TIME_RE.match(n): continue  # 任意时间戳
        if n == sender_part: continue
        # 我方消息可能含 'tb...:乔峰' 子串
        if sender_part and n in sender_part: continue
        contents.append(n)

    # 取第一个有意义的(去重)
    seen = set()
    deduped = []
    for c in contents:
        if c in seen: continue
        seen.add(c)
        deduped.append(c)
    content = deduped[0] if deduped else ''

    return {
        'sender': sender,
        'time': time_part,
        'content': content,
        'direction': direction,
        'sig': f'{sender}|{time_part}|{content[:80]}',
        '_all_candidates': deduped,  # debug
    }


def collect_messages(chat_doc, max_messages=200):
    """从 chat document 收集所有消息节点。"""
    msgs = []
    def visit(c, d=0):
        if d > 25: return
        try:
            ct = safe_get(c, 'ControlType', 0)
            n = safe_get(c, 'Name') or ''
            # 消息容器:Text + name 含时间戳
            if ct == 50020 and MSG_HEADER_RE.match(n):
                parsed = parse_msg_node(c)
                if parsed:
                    msgs.append(parsed)
                # 不递归进消息容器内部(我们已 collect_groups 处理)
                return
        except Exception: pass
        try:
            for cc in c.GetChildren(): visit(cc, d + 1)
        except Exception: pass
    visit(chat_doc)
    # 去重 + 限量
    seen = set()
    unique = []
    for m in msgs:
        if m['sig'] in seen: continue
        seen.add(m['sig'])
        unique.append(m)
    return unique[-max_messages:]


# ============================================================
# AI 回复生成 (占位)
# ============================================================
def generate_reply(message: str, customer: str, history: list) -> str:
    """Production:接 Claude API。占位回声。"""
    if not message: return ''
    return f"您好,收到您的消息「{message[:40]}」,稍等。"


# ============================================================
# 发送
# ============================================================
def send_reply(window, reply: str, confirm: bool = False) -> bool:
    inp = find_input_box_for_chat(window)
    if not inp:
        print('  [!] input box not found')
        return False
    try:
        inp.SetActive()
    except Exception: pass
    time.sleep(0.2)

    # 优先 ValuePattern,否则剪贴板
    typed = False
    try:
        inp.GetValuePattern().SetValue(reply)
        typed = True
    except Exception: pass
    if not typed:
        try:
            inp.Click(simulateMove=False)
            time.sleep(0.1)
            import pyperclip
            pyperclip.copy(reply)
            auto.SendKeys('{Ctrl}v', waitTime=0.05)
            typed = True
        except Exception as e:
            print(f'  [!] type fail: {e}')
    if not typed: return False

    if confirm:
        ans = input(f'  [confirm] send {reply[:60]!r}? [y/N]: ').strip().lower()
        if ans != 'y':
            print('  [skip] cancelled')
            return False

    time.sleep(0.2)
    auto.SendKeys('{Enter}', waitTime=0.05)
    return True


# ============================================================
# Main
# ============================================================
def discover_mode():
    pids = find_qn_pids()
    print(f'[+] PIDs: {sorted(pids)}')
    win = find_chatview_window(pids)
    print(f'[+] ChatView window: {win}')
    if not win: return
    print(f'    name: {safe_get(win, "Name")}')
    doc = find_chat_document(win)
    print(f'\n[+] chat document: {doc}')
    if doc:
        msgs = collect_messages(doc, max_messages=20)
        print(f'\n[+] last {len(msgs)} messages:')
        for m in msgs:
            arrow = '←' if m['direction'] == 'in' else '→'
            cands = m.get('_all_candidates', [])
            print(f'  [{m["time"]}] {arrow} {m["sender"][:25]:<25} : {m["content"][:80]!r}')
            if cands:
                print(f'      candidates: {cands}')

        # 调试:第一条消息节点的全树 dump
        print('\n[debug] DEEP dump of FIRST 3 message nodes raw children:')
        debug_count = 0
        def debug_visit(c, d=0):
            nonlocal debug_count
            if d > 25 or debug_count > 80: return
            try:
                ct = safe_get(c, 'ControlType', 0)
                n = (safe_get(c, 'Name') or '').strip()
                cls = safe_get(c, 'ClassName') or ''
                marker = f"[{n!r:<60}]" if n else "[<no name>]"
                print(f"    {'  '*d}{ct:<6} {cls:<30} {marker}")
                debug_count += 1
            except Exception as e:
                print(f"    {'  '*d}[ERR {e}]")
            try:
                children = list(c.GetChildren())
                if not children and d < 5:
                    print(f"    {'  '*d}  [no children via GetChildren()]")
                for cc in children: debug_visit(cc, d + 1)
            except Exception as e:
                print(f"    {'  '*d}  [getchildren err: {e}]")

        # 直接拿原始 msg_node — 用 collect_messages 内部 visit
        msg_nodes = []
        def gather(c, d=0):
            if d > 25 or len(msg_nodes) >= 3: return
            try:
                ct = safe_get(c, 'ControlType', 0)
                n = safe_get(c, 'Name') or ''
                if ct == 50020 and MSG_HEADER_RE.match(n):
                    msg_nodes.append(c)
                    return
            except Exception: pass
            try:
                for cc in c.GetChildren(): gather(cc, d + 1)
            except Exception: pass
        gather(doc)

        for i, mnode in enumerate(msg_nodes[:3]):
            print(f"\n--- msg_node[{i}] tree ---")
            debug_count = 0
            debug_visit(mnode)

    inp = find_input_box_for_chat(win)
    print(f'\n[+] input box: {inp}')
    if inp:
        try:
            r = inp.BoundingRectangle
            print(f'    size: {r.right - r.left}x{r.bottom - r.top}  at ({r.left},{r.top})')
        except Exception: pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument('--discover', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--confirm', action='store_true')
    ap.add_argument('--interval', type=float, default=2.0)
    ap.add_argument('--cooldown', type=float, default=10.0, help='per-customer reply cooldown')
    ap.add_argument('--log', type=Path, default=DEFAULT_LOG)
    args = ap.parse_args()

    if args.discover:
        discover_mode(); return 0

    pids = find_qn_pids()
    if not pids:
        print('[!] qianniu not running'); return 2

    args.log.parent.mkdir(parents=True, exist_ok=True)
    log_fp = args.log.open('a', encoding='utf-8')

    seen_sigs = set()
    last_reply_time = {}  # sender -> ts
    bootstrap = True  # 第一次:把现有消息加入 seen 不处理

    print(f'[+] watcher started, dry_run={args.dry_run}, confirm={args.confirm}\n')

    while True:
        try:
            pids = find_qn_pids()
            win = find_chatview_window(pids)
            if not win:
                time.sleep(args.interval); continue
            doc = find_chat_document(win)
            if not doc:
                time.sleep(args.interval); continue

            msgs = collect_messages(doc, max_messages=50)
            if bootstrap:
                for m in msgs: seen_sigs.add(m['sig'])
                bootstrap = False
                print(f'[+] bootstrap: ignoring {len(seen_sigs)} existing messages\n')
                time.sleep(args.interval); continue

            new_inbound = []
            for m in msgs:
                if m['sig'] in seen_sigs: continue
                seen_sigs.add(m['sig'])
                if m['direction'] == 'in' and m['content']:
                    new_inbound.append(m)

            for m in new_inbound:
                # 跳过没真实内容的(系统消息 / 转接通知)
                if not m['content'] or len(m['content']) < 1:
                    continue
                # 跳过 sender 含 '-->' (系统转接消息)
                if m['sender'] and '-->' in m['sender']:
                    continue
                ts = time.strftime('%H:%M:%S')
                print(f'[{ts}] [INBOUND] sender={m["sender"][:25]!r} time={m["time"]} content={m["content"][:80]!r}')
                log_fp.write(json.dumps({'event': 'inbound', **m, 'ts': time.time()}, ensure_ascii=False) + '\n')
                log_fp.flush()

                # 冷却
                now = time.time()
                if now - last_reply_time.get(m['sender'], 0) < args.cooldown:
                    print(f'         [throttle] {m["sender"][:25]!r} cooldown'); continue

                # AI 回复
                history_for_ai = [x for x in msgs if x['sender'] == m['sender']][-6:]
                reply = generate_reply(m['content'], m['sender'] or '客户', history_for_ai)
                print(f'         [AI] {reply[:80]!r}')

                if args.dry_run:
                    print('         [DRY-RUN] skip send'); continue

                ok = send_reply(win, reply, confirm=args.confirm)
                if ok:
                    last_reply_time[m['sender']] = time.time()
                    log_fp.write(json.dumps({'event': 'replied', 'reply': reply, 'to': m['sender'], 'ts': time.time()}, ensure_ascii=False) + '\n')
                    log_fp.flush()
                    print('         [+] sent')
                else:
                    print('         [!] send failed')

            time.sleep(args.interval)
        except KeyboardInterrupt:
            print('\n[stop]'); break
        except Exception as e:
            print(f'[!] loop err: {e}')
            time.sleep(args.interval)
    log_fp.close()


if __name__ == '__main__':
    sys.exit(main() or 0)
