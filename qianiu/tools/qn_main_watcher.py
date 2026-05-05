r"""
千牛主窗口端到端 watcher (无障碍模式)
======================================
完整闭环:
  1. 周期性扫主窗口左侧聊天列表 (ListItem)
  2. 检测带未读标记的项 (红点/数字/最后消息变化)
  3. 提取 tb_id / nick / 最后消息预览
  4. 与上次快照对比 → 新未读
  5. UIA Invoke 点击该 ListItem (后台 invoke,不抢焦点)
  6. 等聊天面板加载,读最后 N 条消息
  7. 找最新一条"对方发"的(不是自己回的)
  8. AI 生成回复(目前 echo,production 接 Claude)
  9. 输入框 SetValue + Enter 发送
  10. 标记 tb_id 已处理(冷却时间)

使用:
    python qn_main_watcher.py --discover         # 一次性 dump 主窗口结构(找到聊天列表 + 输入框定位线索)
    python qn_main_watcher.py --dry-run          # 持续扫,检测到未读只打印不操作
    python qn_main_watcher.py --confirm          # 每条发送前手动确认
    python qn_main_watcher.py                    # 全自动 production

依赖:
    pip install uiautomation comtypes psutil pyperclip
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
DEFAULT_LOG = REPO / ".secrets" / "watcher.jsonl"

QN_PROCESSES = {'AliWorkbench.exe', 'AliRender.exe', 'AliWorkBenchAssist.exe'}

TB_ID_RE = re.compile(r'tb\d{6,}', re.IGNORECASE)
UNREAD_BADGE_RE = re.compile(r'\((\d+)\s*(?:条|新|未读)?\)|(\d+)\s*未读|\(\s*(\d+)\s*\)')


# ============================================================
# 进程 + 窗口发现
# ============================================================
def find_qn_pids() -> set:
    pids = set()
    try:
        import psutil
        for p in psutil.process_iter(['pid', 'name']):
            try:
                if p.info['name'] in QN_PROCESSES:
                    pids.add(p.info['pid'])
            except Exception: continue
    except ImportError: pass
    return pids


def find_main_window(qn_pids):
    """主窗口:largest size in qianniu pids (含最小化的也读到树)。"""
    desktop = auto.GetRootControl()
    candidates = []
    for w in desktop.GetChildren():
        try:
            if w.ProcessId not in qn_pids: continue
            r = w.BoundingRectangle
            wd = max(r.right - r.left, 0)
            ht = max(r.bottom - r.top, 0)
            # 最小化时 rect 可能 (0,0),也接受
            score = wd * ht
            # 用 ClassName 过滤,主窗口通常 Qt5QWindowIcon
            cls = ''
            try: cls = w.ClassName or ''
            except Exception: pass
            if 'Qt' in cls or score > 100000:
                candidates.append((score, w, cls))
        except Exception: continue
    candidates.sort(reverse=True)
    return candidates[0][1] if candidates else None


# ============================================================
# 关键控件定位
# ============================================================
def safe_get(c, attr, default=''):
    try:
        v = getattr(c, attr)
        return v if v is not None else default
    except Exception: return default


def walk_collect(root, predicate, max_depth=15, max_nodes=20000):
    """递归找所有 predicate 命中的控件。"""
    found = []
    nodes = [0]

    def visit(c, depth=0):
        if depth > max_depth or nodes[0] > max_nodes: return
        nodes[0] += 1
        try:
            if predicate(c):
                found.append(c)
        except Exception: pass
        try:
            for child in c.GetChildren():
                visit(child, depth + 1)
        except Exception: pass

    visit(root)
    return found


def find_chat_list_items(window):
    """所有疑似聊天 ListItem(包含 tb_id)。"""
    def is_chat_item(c):
        try:
            ct = c.ControlType
            if ct != 50007: return False  # ListItem
            name = (c.Name or '') + ' ' + (safe_get(c, 'AutomationId') or '')
            # 收集所有子节点文本
            sub_texts = []
            def collect(x, d=0):
                if d > 4: return
                try:
                    n = x.Name
                    if n: sub_texts.append(n)
                except Exception: pass
                try:
                    for cc in x.GetChildren(): collect(cc, d + 1)
                except Exception: pass
            collect(c)
            full_text = name + ' ' + ' '.join(sub_texts)
            return bool(TB_ID_RE.search(full_text))
        except Exception: return False
    return walk_collect(window, is_chat_item, max_depth=20)


def extract_listitem_info(item):
    """从 ListItem 抽取 {tb_id, nick, preview, unread, name}。"""
    info = {'tb_id': '', 'nick': '', 'preview': '', 'unread': 0}
    texts = []
    def collect(c, d=0):
        if d > 5: return
        try:
            n = c.Name
            if n and n.strip(): texts.append(n.strip())
        except Exception: pass
        try:
            for cc in c.GetChildren(): collect(cc, d + 1)
        except Exception: pass
    collect(item)

    # 完整文本
    full = ' '.join(texts)
    info['raw_texts'] = texts
    # tb_id
    m = TB_ID_RE.search(full)
    if m: info['tb_id'] = m.group(0)
    # 未读数
    for t in texts:
        m = UNREAD_BADGE_RE.search(t)
        if m:
            for g in m.groups():
                if g and g.isdigit():
                    info['unread'] = max(info['unread'], int(g))
                    break
    # nick = ListItem 自己的 Name 通常含
    info['nick'] = (item.Name or '').strip()
    # 最后消息 preview = 最后一个非 tb / 非时间 / 非 nick 的字符串
    for t in reversed(texts):
        if TB_ID_RE.search(t): continue
        if re.match(r'^\d+[smh分秒]', t): continue
        if t == info['nick']: continue
        if t.startswith('('): continue
        if len(t) > 1:
            info['preview'] = t[:80]
            break
    return info


def find_input_box(window):
    """主聊天面板下方输入框 (Edit/Document, 较宽, 较下)。"""
    def is_input(c):
        try:
            ct = c.ControlType
            if ct not in (50004, 50030): return False
            r = c.BoundingRectangle
            w = r.right - r.left
            return w >= 200
        except Exception: return False
    candidates = walk_collect(window, is_input, max_depth=20)
    if not candidates: return None
    # 取最靠下的
    candidates.sort(key=lambda c: -c.BoundingRectangle.top)
    return candidates[0]


def read_chat_panel_messages(window, max_messages=10):
    """读当前打开的聊天面板的最后 N 条消息.
    千牛聊天面板每条消息通常是 ListItem 或 Custom 节点,Name 含文本。
    """
    # 找疑似消息容器:多个相似结构的子节点(List 或 ItemsView)
    # 启发式:找占据最大的 List/Document 控件
    def is_msg_panel(c):
        try:
            ct = c.ControlType
            if ct not in (50008, 50030, 50033, 50025): return False
            r = c.BoundingRectangle
            w = r.right - r.left
            h = r.bottom - r.top
            return w > 300 and h > 200
        except Exception: return False
    panels = walk_collect(window, is_msg_panel, max_depth=20)

    # 在每个面板里找连续的"消息条目"
    best_msgs = []
    for panel in panels:
        msgs = []
        def visit(c, d=0):
            if d > 3: return
            try:
                ct = c.ControlType
                if ct in (50007, 50025) and (c.Name or '').strip():
                    name = c.Name.strip()
                    if 5 < len(name) < 500 and not TB_ID_RE.search(name):
                        msgs.append({'name': name, 'rect': str(c.BoundingRectangle)})
                for cc in c.GetChildren():
                    visit(cc, d + 1)
            except Exception: pass
        visit(panel)
        if len(msgs) > len(best_msgs):
            best_msgs = msgs
    return best_msgs[-max_messages:]


# ============================================================
# AI 回复 (占位 — 替换 Claude API)
# ============================================================
def generate_reply(message_text: str, customer_nick: str, history: list) -> str:
    """Production 时:
        from anthropic import Anthropic
        client = Anthropic(api_key=...)
        resp = client.messages.create(
            model='claude-sonnet-4-6',
            max_tokens=1024,
            system='你是 <店铺名> 的客服...',
            messages=[
                {'role': 'user' if h['from'] != 'me' else 'assistant',
                 'content': h['text']}
                for h in history
            ] + [{'role': 'user', 'content': message_text}],
        )
        return resp.content[0].text
    """
    return f"您好{customer_nick},我是 AI 客服。收到您的消息:「{message_text[:30]}」,正在为您查询。"


# ============================================================
# 发送回复
# ============================================================
def send_reply(window, reply: str, confirm: bool = False) -> bool:
    inp = find_input_box(window)
    if not inp:
        print('  [!] input box not found')
        return False
    try: inp.SetActive()
    except Exception: pass
    time.sleep(0.2)
    # SetValue 优先(无障碍模式下 Edit 一般支持 ValuePattern)
    try:
        inp.GetValuePattern().SetValue(reply)
    except Exception:
        try:
            inp.Click(simulateMove=False)
            time.sleep(0.1)
            import pyperclip
            pyperclip.copy(reply)
            auto.SendKeys('{Ctrl}v', waitTime=0.05)
        except Exception as e:
            print(f'  [!] type fail: {e}')
            return False

    if confirm:
        ans = input(f'  [confirm] send {reply[:50]!r}? [y/N]: ').strip().lower()
        if ans != 'y':
            print('  [skip] user cancelled')
            return False

    time.sleep(0.2)
    auto.SendKeys('{Enter}', waitTime=0.05)
    return True


# ============================================================
# 主循环
# ============================================================
def discover_mode(window):
    """一次性 dump 主窗口的关键节点。"""
    print(f'[discover] main window: {window}')
    print(f'  rect: {window.BoundingRectangle}')
    print(f'  className: {safe_get(window, "ClassName")}')
    print(f'  name: {safe_get(window, "Name")}')

    chat_items = find_chat_list_items(window)
    print(f'\n[+] chat list items found: {len(chat_items)}')
    for i, item in enumerate(chat_items[:20]):
        info = extract_listitem_info(item)
        print(f'  [{i}] tb={info["tb_id"]:<25} nick={info["nick"][:30]!r} unread={info["unread"]} preview={info["preview"]!r}')

    inp = find_input_box(window)
    print(f'\n[+] input box: {inp}')

    msgs = read_chat_panel_messages(window, max_messages=10)
    print(f'\n[+] chat panel messages (last 10): {len(msgs)}')
    for i, m in enumerate(msgs):
        print(f'  [{i}] {m["name"][:80]!r}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument('--discover', action='store_true', help='one-shot dump key controls')
    ap.add_argument('--interval', type=float, default=2.0, help='polling interval seconds')
    ap.add_argument('--cooldown', type=float, default=15.0, help='per tb_id min seconds between replies')
    ap.add_argument('--dry-run', action='store_true', help='detect but do not send')
    ap.add_argument('--confirm', action='store_true', help='confirm before each send')
    ap.add_argument('--log', type=Path, default=DEFAULT_LOG)
    args = ap.parse_args()

    qn_pids = find_qn_pids()
    if not qn_pids:
        print('[!] Qianniu not running'); return 2
    print(f'[+] Qianniu PIDs: {qn_pids}')

    window = find_main_window(qn_pids)
    if not window:
        print('[!] main window not found'); return 2

    if args.discover:
        discover_mode(window)
        return 0

    args.log.parent.mkdir(parents=True, exist_ok=True)
    log_fp = args.log.open('a', encoding='utf-8')

    last_state = {}    # tb_id -> {preview, unread}
    last_reply = {}    # tb_id -> last reply timestamp
    print(f'[+] watcher started, interval={args.interval}s, cooldown={args.cooldown}s\n')

    while True:
        try:
            qn_pids = find_qn_pids()
            window = find_main_window(qn_pids)
            if not window:
                time.sleep(args.interval); continue

            chat_items = find_chat_list_items(window)
            now = time.time()

            for item in chat_items:
                info = extract_listitem_info(item)
                tb = info['tb_id']
                if not tb: continue

                prev = last_state.get(tb, {})
                # 检测条件:未读数 > 0 且 (preview 变了 或 之前未见)
                changed = (info['preview'] != prev.get('preview')) or \
                          (info['unread'] > prev.get('unread', 0))

                if not changed:
                    continue

                last_state[tb] = info.copy()

                # 冷却
                if now - last_reply.get(tb, 0) < args.cooldown:
                    continue

                ts = time.strftime('%H:%M:%S')
                print(f'[{ts}] [UNREAD] {tb}  nick={info["nick"][:30]!r}  unread={info["unread"]}  preview={info["preview"][:60]!r}')
                log_fp.write(json.dumps({
                    'ts': now, 'tb_id': tb, 'nick': info['nick'],
                    'preview': info['preview'], 'unread': info['unread'],
                    'event': 'unread_detected'
                }, ensure_ascii=False) + '\n')
                log_fp.flush()

                if args.dry_run:
                    print('         [DRY-RUN] skip click+reply')
                    continue

                # 点击 ListItem 进聊天
                try:
                    item.GetInvokePattern().Invoke()
                    time.sleep(0.5)  # 等聊天面板加载
                except Exception:
                    try:
                        item.Click(simulateMove=False)
                        time.sleep(0.5)
                    except Exception as e:
                        print(f'         [!] click fail: {e}')
                        continue

                # 读聊天面板
                msgs = read_chat_panel_messages(window, max_messages=8)
                if not msgs:
                    print('         [!] chat panel empty after click')
                    continue
                last_msg = msgs[-1]
                full_text = last_msg['name']
                print(f'         [FULL] {full_text[:200]!r}')

                # 生成回复
                history = [{'from': 'them', 'text': m['name']} for m in msgs]
                reply = generate_reply(full_text, info['nick'], history)
                print(f'         [AI] {reply[:80]!r}')

                # 发送
                ok = send_reply(window, reply, confirm=args.confirm)
                if ok:
                    last_reply[tb] = time.time()
                    log_fp.write(json.dumps({
                        'ts': time.time(), 'tb_id': tb,
                        'inbound': full_text, 'reply': reply,
                        'event': 'replied'
                    }, ensure_ascii=False) + '\n')
                    log_fp.flush()
                    print(f'         [+] sent')

            time.sleep(args.interval)
        except KeyboardInterrupt:
            print('\n[stop]')
            break
        except Exception as e:
            print(f'[!] loop err: {e}')
            time.sleep(args.interval)

    log_fp.close()


if __name__ == '__main__':
    sys.exit(main() or 0)
