"""
千牛回复发送器
==============
配套 popup_listener.py。流程:
  1. popup_listener 把入站消息写到 popups.jsonl
  2. 这个脚本 tail popups.jsonl,新消息触发:
     a) 查会话历史 + 上下文 → 调 AI 生成回复
     b) 通过点击气泡里对应 tb_id 那一行,激活千牛 + 聚焦聊天
     c) UIA SetValue 输入框 + 模拟 Enter 发送
  3. 也支持人工确认模式(在发送前弹一个小确认窗口)

发送策略(两种):
  --send-mode click-bubble  (默认) 点气泡 → 进聊天 → 输入 → 发
  --send-mode chat-list     在千牛主窗口聊天列表里找 tb_id → 点击 → 输入 → 发

用法:
    python reply_sender.py --dry-run          # 只打印不发(测试)
    python reply_sender.py --confirm          # 每条发送前手动确认
    python reply_sender.py                    # 自动发送(production)

注意:
  - 千牛必须可见或在系统托盘(气泡能弹出来)
  - AI 调用部分目前是 echo("收到您的消息: ...");production 时换成 Claude API
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

try:
    import uiautomation as auto
except ImportError:
    print("ERROR: pip install uiautomation comtypes", file=sys.stderr)
    sys.exit(2)

REPO = Path(r"c:\Users\li\Desktop\curosr\qianiu")
DEFAULT_INPUT = REPO / ".secrets" / "popups.jsonl"

TB_ID_RE = re.compile(r'^tb\d+', re.IGNORECASE)


# ============================================================
# AI 回复生成 (占位 — 替换成 Claude API)
# ============================================================
def generate_reply(message: dict) -> str:
    """
    给 AI 一个消息,返回回复文本。

    Production:
        from anthropic import Anthropic
        client = Anthropic(api_key=os.environ['ANTHROPIC_API_KEY'])
        resp = client.messages.create(
            model='claude-sonnet-4-6',
            system='你是<店铺名>的客服,...',
            messages=[
                # 历史 + 当前消息
            ],
        )
        return resp.content[0].text
    """
    content = message.get('content', '').strip()
    nick = message.get('nick', '客户')
    # 简单回声(测试用)
    return f"您好{nick},我是 AI 客服。收到您的消息:「{content}」,请稍候为您查询。"


# ============================================================
# 气泡定位 + 点击
# ============================================================
def find_qn_pids() -> set:
    pids = set()
    try:
        import psutil
        for p in psutil.process_iter(['pid', 'name']):
            try:
                if p.info['name'] in {'AliWorkbench.exe', 'AliRender.exe', 'AliWorkBenchAssist.exe'}:
                    pids.add(p.info['pid'])
            except Exception: continue
    except ImportError: pass
    return pids


def find_bubble_window(qn_pids: set):
    """找到当前桌面的千牛气泡窗口。返回 control 或 None。"""
    desktop = auto.GetRootControl()
    for w in desktop.GetChildren():
        try:
            if w.ProcessId not in qn_pids: continue
            if w.IsOffscreen: continue
            r = w.BoundingRectangle
            wd = r.right - r.left
            ht = r.bottom - r.top
            if wd < 200 or wd > 800: continue
            if ht < 80 or ht > 1000: continue
            # 文本里要有 tb_id
            for t in collect_text(w, max_depth=6):
                if TB_ID_RE.search(t): return w
        except Exception: continue
    return None


def collect_text(ctrl, depth=0, max_depth=8) -> list[str]:
    if depth > max_depth: return []
    out = []
    try:
        n = ctrl.Name
        if n and n.strip(): out.append(n.strip())
    except Exception: pass
    try:
        for c in ctrl.GetChildren():
            try:
                if c.IsOffscreen: continue
            except Exception: pass
            out.extend(collect_text(c, depth + 1, max_depth))
    except Exception: pass
    return out


def find_clickable_row_for_tb(window, target_tb_id: str):
    """在气泡窗口里找包含 target_tb_id 的可点击控件,返回它。"""
    target = target_tb_id.lower()

    def walk(ctrl, depth=0):
        if depth > 8: return None
        try:
            name = (ctrl.Name or '').lower()
            if target in name:
                # 找到了 — 但可能要往上找 ListItem 之类的可点击容器
                cur = ctrl
                for _ in range(4):
                    try:
                        ct = cur.ControlType
                        # ListItem=50007, Button=50000, Pane=50033,Custom=50025
                        if ct in (50007, 50000, 50025):
                            return cur
                    except Exception: pass
                    try: cur = cur.GetParentControl()
                    except Exception: break
                return ctrl  # fallback
        except Exception: pass
        try:
            for c in ctrl.GetChildren():
                r = walk(c, depth + 1)
                if r: return r
        except Exception: pass
        return None

    return walk(window)


def click_to_open_chat(tb_id: str, qn_pids: set) -> bool:
    """通过点气泡定位到聊天。返回是否成功。"""
    bubble = find_bubble_window(qn_pids)
    if not bubble:
        print(f"[!] no bubble window visible right now")
        return False
    row = find_clickable_row_for_tb(bubble, tb_id)
    if not row:
        print(f"[!] tb_id {tb_id} row not found in bubble")
        return False
    try:
        row.Click(simulateMove=False)
        print(f"[+] clicked bubble row for {tb_id}")
        return True
    except Exception as e:
        print(f"[!] click err: {e}")
        return False


# ============================================================
# 输入框定位 + 填字 + 发送
# ============================================================
def find_qianniu_main_window(qn_pids: set):
    """主窗口(千牛工作台)— 通常 class=Qt5QWindowIcon 且 size 较大。"""
    desktop = auto.GetRootControl()
    candidates = []
    for w in desktop.GetChildren():
        try:
            if w.ProcessId not in qn_pids: continue
            if w.IsOffscreen: continue
            r = w.BoundingRectangle
            wd = r.right - r.left
            ht = r.bottom - r.top
            if wd > 600 and ht > 400:
                candidates.append((wd * ht, w))
        except Exception: continue
    candidates.sort(reverse=True)
    return candidates[0][1] if candidates else None


def find_input_box(window):
    """在窗口里找输入框 — 通常是 ControlType=Edit (50004) 或 Document (50030),
    位于窗口下方,size 较大。"""
    candidates = []

    def walk(ctrl, depth=0):
        if depth > 12: return
        try:
            ct = ctrl.ControlType
            if ct in (50004, 50030):  # Edit / Document
                r = ctrl.BoundingRectangle
                if r.right - r.left > 200:
                    candidates.append(ctrl)
        except Exception: pass
        try:
            for c in ctrl.GetChildren():
                walk(c, depth + 1)
        except Exception: pass

    walk(window)
    if not candidates: return None
    # 优先靠下的(聊天输入框总是在下方)
    candidates.sort(key=lambda c: -c.BoundingRectangle.top)
    return candidates[0]


def send_reply_via_input(text: str, qn_pids: set, confirm: bool = False) -> bool:
    """填输入框 + 模拟 Enter 发送。"""
    main = find_qianniu_main_window(qn_pids)
    if not main:
        print(f"[!] qianniu main window not found")
        return False
    try:
        main.SetActive()
    except Exception: pass
    time.sleep(0.3)

    inp = find_input_box(main)
    if not inp:
        print(f"[!] input box not found in main window")
        return False
    try:
        inp.SetActive()
    except Exception: pass
    time.sleep(0.2)

    # 设置文本(SetValue 走 ValuePattern,Qt 输入框通常支持)
    success = False
    try:
        inp.GetValuePattern().SetValue(text)
        success = True
    except Exception:
        # fallback:Click + 用 SendKeys 输入
        try:
            inp.Click(simulateMove=False)
            time.sleep(0.1)
            # 走剪贴板粘贴,避免 SendKeys 中文乱码
            import pyperclip
            pyperclip.copy(text)
            auto.SendKeys('{Ctrl}v', waitTime=0.05)
            success = True
        except Exception as e:
            print(f"[!] SetValue+paste err: {e}")
            return False

    if not success:
        return False

    if confirm:
        ans = input(f"  [confirm] send {text!r}? [y/N]: ").strip().lower()
        if ans != 'y':
            print(f"  [skip] user cancelled")
            return False

    time.sleep(0.2)
    auto.SendKeys('{Enter}', waitTime=0.05)
    return True


# ============================================================
# Main loop:tail popups.jsonl + 处理新消息
# ============================================================
def follow_jsonl(path: Path):
    """tail -f 风格 yield 新行的 dict。"""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    with path.open('r', encoding='utf-8', errors='ignore') as f:
        f.seek(0, 2)
        while True:
            line = f.readline()
            if not line:
                time.sleep(0.3)
                continue
            line = line.strip()
            if not line: continue
            try: yield json.loads(line)
            except Exception: continue


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument('--in', dest='inp', type=Path, default=DEFAULT_INPUT)
    ap.add_argument('--dry-run', action='store_true', help='print only, do not send')
    ap.add_argument('--confirm', action='store_true', help='ask before each send')
    ap.add_argument('--cooldown', type=float, default=2.0, help='min seconds between replies')
    args = ap.parse_args()

    print(f"[+] tailing {args.inp}")
    print(f"[+] dry-run={args.dry_run}  confirm={args.confirm}")
    print()

    last_send = 0
    for ev in follow_jsonl(args.inp):
        ts_str = time.strftime('%H:%M:%S')
        tb_id = ev.get('tb_id')
        content = ev.get('content', '')
        nick = ev.get('nick', '?')
        if not tb_id or not content:
            continue
        print(f"[{ts_str}] [INBOUND] {tb_id} ({nick}): {content!r}")

        # 1. 生成回复
        reply = generate_reply(ev)
        print(f"          [AI-REPLY] {reply!r}")

        if args.dry_run:
            print(f"          [DRY-RUN] (would send)")
            continue

        # 限流
        delta = time.time() - last_send
        if delta < args.cooldown:
            sleep = args.cooldown - delta
            print(f"          [throttle] waiting {sleep:.1f}s")
            time.sleep(sleep)

        # 2. 点气泡定位聊天
        qn_pids = find_qn_pids()
        if not qn_pids:
            print(f"          [!] qianniu not running"); continue
        if not click_to_open_chat(tb_id, qn_pids):
            print(f"          [!] failed to open chat (bubble may have disappeared)")
            continue

        time.sleep(0.5)  # 等聊天面板加载

        # 3. 填输入框 + 发送
        if send_reply_via_input(reply, qn_pids, confirm=args.confirm):
            print(f"          [+] sent")
            last_send = time.time()
        else:
            print(f"          [!] send failed")


if __name__ == '__main__':
    sys.exit(main() or 0)
