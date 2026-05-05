# -*- coding: utf-8 -*-
"""Automates v43 full chain: attach probe_v43_inject.js, wait for template, RPC calls."""
import json
import sys
import time
from pathlib import Path

import frida

PID = int(sys.argv[1]) if len(sys.argv) > 1 else 49964
WAIT_SEC = int(sys.argv[2]) if len(sys.argv) > 2 else 120
_ROOT = Path(__file__).resolve().parent.parent
JS_PATH = _ROOT / "tools" / "probe_v43_inject.js"


def main():
    with open(JS_PATH.resolve(), "r", encoding="utf-8") as f:
        code = f.read()

    session = frida.attach(PID)
    script = session.create_script(code, runtime="v8")

    def on_message(message, _data):
        t = message.get("type")
        if t == "send":
            pl = message.get("payload")
            if isinstance(pl, dict) and pl.get("v43diag") == "skip":
                print(pl.get("text", pl))
            else:
                print(pl)
        elif t == "log":
            print(message.get("payload", message))
        elif t == "error":
            print("[JS ERROR]", message.get("stack", message))
        else:
            print(message)

    script.on("message", on_message)
    script.load()

    api = script.exports_sync

    print(
        f"\n[v43] attached pid={PID}. Send ONE full text message (Enter): template-msg-1 ({WAIT_SEC}s timeout)\n"
    )

    info = None
    for i in range(WAIT_SEC):
        info = api.info()
        if info.get("captured"):
            break
        if i % 5 == 0:
            print(f"  waiting... {i}s  hits={info.get('hits', 'n/a')}")
        time.sleep(1)

    if not info or not info.get("captured"):
        print("[FAIL] no template captured (wrong PID or LWP path not sendByReceiverScope).")
        return 1

    def dump(title, obj):
        print(f"\n{'=' * 12} {title} {'=' * 12}")
        print(json.dumps(obj, ensure_ascii=False, indent=2))

    dump("info()", api.info())
    time.sleep(0.5)
    dump("replay()", api.replay())
    time.sleep(2)

    dump('sendText("v43 注入测试 1")', api.send_text("v43 注入测试 1"))
    time.sleep(1.5)
    dump('sendText("hello AI customer service")', api.send_text("hello AI customer service"))
    time.sleep(1.5)
    dump('sendText("AI 自动回复:订单已发货")', api.send_text("AI 自动回复:订单已发货"))
    time.sleep(1.5)
    dump('sendText("覆盖测试", "template-msg-1")', api.send_text("覆盖测试", "template-msg-1"))

    print("\n[v43] chain done. Check buyer window + Qianni process.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
