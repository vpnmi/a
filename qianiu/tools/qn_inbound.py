"""
Qianniu inbound watcher.

Attaches Frida to the Qianniu PID hosting the ACCS long connection, loads
`probe_runtime.js`, and pipes inbound/outbound events into:

  1. SQLite via SessionStore (for AI context)
  2. an asyncio queue passed in by the caller (for live routing)

The probe is responsible for parsing LWP frames; this Python side is just
glue + persistence + reattach.

Usage as a library:
    from qn_inbound import InboundWatcher
    import queue
    q = queue.Queue()
    w = InboundWatcher(out_queue=q, db_path="data/qn_sessions.db")
    w.start()                           # spawns Frida session in background
    while True:
        evt = q.get()                   # {type, sender, receiver, text, mid, ts}
        ...

Usage as a standalone debug CLI (just dumps events to stdout + DB):
    python tools/qn_inbound.py
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import frida  # pip install frida

sys.path.insert(0, str(Path(__file__).parent))
from qn_session import SessionStore

PROBE_FILE = Path(__file__).parent / "probe_runtime.js"
DEFAULT_DB = "data/qn_sessions.db"
PID_HINT = 49964  # most-recent winner PID; override via env QN_PID
RECONNECT_DELAY_SECONDS = 5
QN_WINNER_FINDER = Path(__file__).parent / "find_winner_pid.py"


def find_qianniu_pid() -> int | None:
    """Resolve the right Qianniu PID. Strategy:
       1. $QN_PID env var if set
       2. PID_HINT if it's still alive AND has libaccs.dll loaded
       3. fall back to find_winner_pid.py
    """
    env_pid = os.environ.get("QN_PID")
    if env_pid:
        try:
            return int(env_pid)
        except ValueError:
            pass

    if _pid_has_libaccs(PID_HINT):
        return PID_HINT

    if QN_WINNER_FINDER.is_file():
        try:
            out = subprocess.check_output(
                [sys.executable, str(QN_WINNER_FINDER), "--quiet"],
                timeout=30, stderr=subprocess.STDOUT,
            ).decode("utf-8", errors="ignore")
            for line in out.splitlines():
                line = line.strip()
                if line.isdigit():
                    return int(line)
        except Exception:
            pass

    return None


def _pid_has_libaccs(pid: int) -> bool:
    try:
        for m in frida.get_local_device().enumerate_processes():
            if m.pid == pid:
                ses = frida.attach(pid)
                try:
                    mods = ses.enumerate_modules()
                    return any(m.name.lower() == "libaccs.dll" for m in mods)
                finally:
                    ses.detach()
    except Exception:
        return False
    return False


class InboundWatcher:
    def __init__(
        self,
        out_queue: queue.Queue | None = None,
        db_path: str = DEFAULT_DB,
        my_shops: set[str] | None = None,
    ):
        self.out_queue = out_queue
        self.store = SessionStore(db_path)
        self.my_shops = set(my_shops) if my_shops else None  # None = accept all
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._session = None
        self._script = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_forever, daemon=True, name="qn-inbound")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._script:
            try: self._script.unload()
            except Exception: pass
        if self._session:
            try: self._session.detach()
            except Exception: pass

    def _run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                pid = find_qianniu_pid()
                if not pid:
                    print("[qn-inbound] no Qianniu PID found, retrying...", file=sys.stderr)
                    self._stop.wait(RECONNECT_DELAY_SECONDS)
                    continue
                self._attach_and_watch(pid)
            except frida.ProcessNotFoundError:
                print("[qn-inbound] Qianniu process gone, will reattach", file=sys.stderr)
            except frida.TransportError as e:
                print(f"[qn-inbound] transport error: {e}", file=sys.stderr)
            except Exception as e:
                print(f"[qn-inbound] unexpected error: {e}", file=sys.stderr)
            self._stop.wait(RECONNECT_DELAY_SECONDS)

    def _attach_and_watch(self, pid: int) -> None:
        print(f"[qn-inbound] attaching to PID {pid}")
        self._session = frida.attach(pid)
        detached = threading.Event()

        def _on_detached(*args):
            print(f"[qn-inbound] session detached: {args}")
            detached.set()

        self._session.on("detached", _on_detached)
        src = PROBE_FILE.read_text(encoding="utf-8")
        self._script = self._session.create_script(src)
        self._script.on("message", self._on_message)
        self._script.load()
        print("[qn-inbound] probe loaded, waiting for events...")
        # block until either we asked to stop OR session got detached by Qianniu/AlibabaProtect
        while not self._stop.is_set() and not detached.is_set():
            self._stop.wait(2)
        if detached.is_set():
            print("[qn-inbound] reattaching after detach...")

    def _on_message(self, message: dict, data) -> None:
        if message.get("type") != "send":
            # frida 'error' / 'log' messages — print but don't crash
            print(f"[qn-inbound][probe-msg] {message}", file=sys.stderr)
            return
        evt = message.get("payload") or {}
        kind = evt.get("type")
        if kind not in ("inbound", "outbound"):
            return
        sender = evt.get("sender", "")
        receiver = evt.get("receiver", "")
        if not sender or not receiver:
            return

        # 多店铺过滤:只关注 receiver(入站) 或 sender(出站) 是我家店的
        if kind == "inbound":
            shop, buyer = receiver, sender
        else:  # outbound
            shop, buyer = sender, receiver
        if self.my_shops is not None and shop not in self.my_shops:
            return

        text = evt.get("text", "") or ""
        mid = evt.get("mid")

        if kind == "inbound":
            new = self.store.record_inbound(shop=shop, buyer=buyer, mid=mid, text=text,
                                            raw_meta=json.dumps(evt, ensure_ascii=False))
            if not new:
                return  # dedupe: already recorded this mid
        else:
            self.store.record_outbound(shop=shop, buyer=buyer, text=text, ai_decision="manual_or_ai")

        print(f"[{kind}] shop={shop}  buyer={buyer}  mid={mid}  text={text[:80]}")

        if self.out_queue is not None and kind == "inbound":
            try:
                self.out_queue.put_nowait({
                    "shop": shop, "buyer": buyer, "mid": mid, "text": text, "ts": evt.get("ts"),
                })
            except queue.Full:
                print("[qn-inbound] out_queue full, dropping event", file=sys.stderr)


if __name__ == "__main__":
    q = queue.Queue(maxsize=1024)
    my_shops_env = os.environ.get("QN_MY_SHOPS")
    my_shops = set(s.strip() for s in my_shops_env.split(",") if s.strip()) if my_shops_env else None
    w = InboundWatcher(out_queue=q, my_shops=my_shops)
    w.start()
    print(f"[main] inbound watcher running (my_shops={my_shops or 'ALL'})")
    print(f"[main] DB: {DEFAULT_DB}  •  press Ctrl-C to stop")
    try:
        while True:
            try:
                evt = q.get(timeout=1.0)
                print(f"[main][routed] {evt}")
            except queue.Empty:
                pass
    except KeyboardInterrupt:
        print("\n[main] stopping...")
        w.stop()
