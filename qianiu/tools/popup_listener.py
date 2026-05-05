"""
千牛气泡通知监听器
==================
监听千牛弹出的"新消息气泡"窗口,提取发送者 + 消息内容。
气泡是独立 Qt 窗口,即使千牛主窗口最小化也会出现。

工作流:
  1. 每 500ms 扫描全部桌面顶级窗口
  2. 过滤到千牛进程的窗口
  3. 检测"气泡"特征:
     - 包含 "tb..." (taobao 买家 ID 模式)
     - 包含时间标记 ("Ns", "N分钟前")
     - 类名匹配 Qt 弹窗
  4. 提取所有文本节点,匹配出:
     - 账号头部(店铺名)
     - 联系人名
     - buyer ID (tb...)
     - 时间
     - 消息内容
  5. 增量去重(同一气泡多次扫到只输出一次)
  6. 触发回调或写 JSONL

用法:
    pip install uiautomation
    python popup_listener.py                    # 监听 + 控制台打印
    python popup_listener.py --json out.jsonl   # 同时写 JSONL
    python popup_listener.py --interval 0.3     # 加快轮询
    python popup_listener.py --debug            # 列出所有候选窗口(调试用)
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
    print("ERROR: pip install uiautomation comtypes", file=sys.stderr)
    sys.exit(2)

REPO = Path(r"c:\Users\li\Desktop\curosr\qianiu")
DEFAULT_OUT = REPO / ".secrets" / "popups.jsonl"

# 千牛进程名候选
QN_PROCESS_NAMES = {'AliWorkbench.exe', 'AliRender.exe', 'AliWorkBenchAssist.exe'}

# 气泡特征:taobao buyer ID 模式
TB_ID_RE = re.compile(r'^tb\d{6,}', re.IGNORECASE)
TIME_RE = re.compile(r'^\d+[smh分秒小时]')

def get_proc_name(pid: int) -> str:
    """Get process name by PID."""
    try:
        import psutil
        return psutil.Process(pid).name()
    except Exception:
        return ""


def collect_text_recursive(ctrl, depth=0, max_depth=8) -> list[str]:
    """递归收集控件树所有可见文本。"""
    if depth > max_depth:
        return []
    out = []
    try:
        name = ctrl.Name
        if name and name.strip():
            out.append(name.strip())
    except Exception:
        pass
    try:
        children = ctrl.GetChildren()
    except Exception:
        children = []
    for c in children:
        try:
            if c.IsOffscreen:
                continue
        except Exception:
            pass
        out.extend(collect_text_recursive(c, depth + 1, max_depth))
    return out


def is_qianniu_popup(window, qn_pids: set) -> bool:
    """判断是不是千牛气泡(基于 PID + 内容启发)。"""
    try:
        if window.ProcessId not in qn_pids:
            return False
    except Exception:
        return False
    try:
        # 必须可见
        if window.IsOffscreen:
            return False
        rect = window.BoundingRectangle
        # 气泡尺寸:典型 300~600px 宽,高度变化(单条 100~200,多条更高)
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w < 200 or w > 800: return False
        if h < 80 or h > 1000: return False
    except Exception:
        return False
    # 收集文本看有无 tb ID 或时间标记
    texts = collect_text_recursive(window, max_depth=6)
    has_tb = any(TB_ID_RE.search(t) for t in texts)
    has_time = any(TIME_RE.search(t) for t in texts)
    return has_tb and has_time


def find_qn_pids() -> set:
    """从 psutil 找当前所有千牛进程 PID。"""
    pids = set()
    try:
        import psutil
        for p in psutil.process_iter(['pid', 'name']):
            try:
                if p.info['name'] in QN_PROCESS_NAMES:
                    pids.add(p.info['pid'])
            except Exception:
                continue
    except ImportError:
        pass
    return pids


def parse_popup_text(texts: list[str]) -> list[dict]:
    """解析气泡文本数组,提取 [{nick, tb_id, time, content}, ...]。

    模板(根据截图):
        ['1个账号-1个联系人', '定义新局势', 'tb423108116229...', '14s', '桌子']

    实际可能多条联系人,需要按"头像 + 名字 + tb_id + time + content"分组。
    """
    # 找出所有 tb_id 位置作为分隔
    items = []
    n = len(texts)
    i = 0
    while i < n:
        if TB_ID_RE.search(texts[i]):
            tb_id = texts[i]
            # 往前最多看 2 个文本(可能是 nick 或 store name)
            nick = texts[i - 1] if i >= 1 else ""
            # 往后找 time + content
            j = i + 1
            time_str = ""
            content = ""
            while j < n:
                if TIME_RE.search(texts[j]):
                    time_str = texts[j]
                    if j + 1 < n:
                        content = texts[j + 1]
                    break
                j += 1
            items.append({
                'nick': nick,
                'tb_id': tb_id,
                'time': time_str,
                'content': content,
            })
            i = j + 1 if j < n else n
        else:
            i += 1
    return items


def safe_attrs(c) -> dict:
    out = {}
    for attr in ['Name', 'AutomationId', 'ClassName']:
        try: out[attr] = getattr(c, attr) or ""
        except Exception: out[attr] = ""
    try:
        ct = c.ControlType
        out['ControlType'] = ct
    except Exception: pass
    try:
        r = c.BoundingRectangle
        out['Rect'] = f"({r.left},{r.top})-({r.right},{r.bottom})"
    except Exception: pass
    try: out['ProcessId'] = c.ProcessId
    except Exception: pass
    return out


def debug_list_windows():
    """调试:列出所有桌面顶级窗口 + 千牛进程窗口标记。"""
    qn_pids = find_qn_pids()
    print(f"[debug] Qianniu PIDs: {qn_pids}")
    desktop = auto.GetRootControl()
    for w in desktop.GetChildren():
        try:
            attrs = safe_attrs(w)
            in_qn = attrs.get('ProcessId') in qn_pids
            marker = '★ QN' if in_qn else '  '
            print(f"  {marker} PID={attrs.get('ProcessId'):<6}  cls={attrs.get('ClassName'):<25} name={attrs.get('Name','')[:50]!r}  rect={attrs.get('Rect','')}")
        except Exception as e:
            print(f"  [err] {e}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument('--interval', type=float, default=0.5, help='polling interval seconds')
    ap.add_argument('--json', type=Path, help='also write events to JSONL file')
    ap.add_argument('--debug', action='store_true', help='enumerate all desktop windows (one shot)')
    ap.add_argument('--show-text', action='store_true', help='print raw extracted text array per popup')
    args = ap.parse_args()

    if args.debug:
        debug_list_windows()
        return 0

    out_fp = None
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        out_fp = args.json.open('a', encoding='utf-8')

    print(f"[+] polling Qianniu popup windows every {args.interval}s")
    if args.json:
        print(f"[+] writing events to {args.json}")
    print()

    seen = {}  # signature -> last_seen_time
    SIG_TTL = 60  # seconds — 同一气泡 60 秒内不再重复

    try:
        while True:
            qn_pids = find_qn_pids()
            if not qn_pids:
                time.sleep(args.interval)
                continue
            try:
                desktop = auto.GetRootControl()
                windows = desktop.GetChildren()
            except Exception:
                time.sleep(args.interval)
                continue

            for w in windows:
                try:
                    if not is_qianniu_popup(w, qn_pids):
                        continue
                except Exception:
                    continue
                texts = collect_text_recursive(w, max_depth=6)
                items = parse_popup_text(texts)
                for it in items:
                    if not it['tb_id']:
                        continue
                    sig = f"{it['tb_id']}|{it['content']}|{it['time']}"
                    now = time.time()
                    last = seen.get(sig, 0)
                    if now - last < SIG_TTL:
                        continue
                    seen[sig] = now
                    # 清理过老的 sig
                    if len(seen) > 1000:
                        cutoff = now - SIG_TTL
                        seen.clear()
                        # rebuild sparse
                    ts = time.strftime('%H:%M:%S')
                    print(f"[{ts}] [POPUP] from={it['tb_id']!r} nick={it['nick']!r} time={it['time']!r}")
                    print(f"        content: {it['content']!r}")
                    if args.show_text:
                        print(f"        raw_texts: {texts}")
                    if out_fp:
                        out_fp.write(json.dumps({
                            'ts': time.time(),
                            'tb_id': it['tb_id'],
                            'nick': it['nick'],
                            'time': it['time'],
                            'content': it['content'],
                            'raw': texts,
                        }, ensure_ascii=False) + '\n')
                        out_fp.flush()
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print('\n[stop]')
    finally:
        if out_fp:
            out_fp.close()
    return 0


if __name__ == '__main__':
    sys.exit(main() or 0)
