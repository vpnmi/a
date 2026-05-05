"""
千牛 CEF DevTools 探测 + 启用器
================================

千牛部分聊天/装修/商品面板用 CEF 渲染。如果能开 --remote-debugging-port,
就能用 Chrome DevTools Protocol (CDP) 注入 JS 拿到聊天 DOM、Hook WebSocket、
甚至直接调用页面里现成的 sendMessage 函数 — 比逆原生 DLL 简单得多。

用法:
    # 1. 检测当前是否已开端口
    python probe_cef.py scan

    # 2. 修改快捷方式启用 (会备份原快捷方式)
    python probe_cef.py enable --port 9222

    # 3. 列出可用 webview targets
    python probe_cef.py targets --port 9222

    # 4. 在指定 target 注入 JS,Hook 它的 WebSocket
    python probe_cef.py hook-ws --port 9222 --target-index 0

依赖:
    pip install requests websocket-client

注意:
    - CEF 要求父进程启动时就带 --remote-debugging-port,运行后再加无效
    - libcef.dll 老版本 (CEF < 60) 不支持远程调试 — 千牛的 libcef 200MB,
      大概率是 CEF 100+,支持
    - 千牛主壳是 Qt,不是 CEF — CEF 仅是嵌入面板。所以要看的是子进程
      AliRender.exe 的命令行,而不是 AliWorkbench.exe
    - AliRender.exe 是 CEF 子进程,SafeGuard 通常不监控,这是攻击面优势
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

try:
    import requests
except ImportError:
    print("ERROR: pip install requests websocket-client", file=sys.stderr); sys.exit(2)

try:
    import websocket  # websocket-client
except ImportError:
    websocket = None  # only needed for hook-ws


SHORTCUT = Path(r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\千牛工作台\千牛工作台.lnk")
EXE = Path(r"D:\软件安装\千牛\AliWorkbench.exe")


def list_qianniu_processes() -> list[dict]:
    """Return list of {pid, name, cmdline} for all running Qianniu-related processes."""
    ps = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process | Where-Object {$_.Name -match 'AliWorkbench|AliRender|AliWorkBenchAssist|windmill'} | "
         "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"],
        capture_output=True, text=True
    )
    if ps.returncode != 0 or not ps.stdout.strip():
        return []
    data = json.loads(ps.stdout)
    if isinstance(data, dict): data = [data]
    return [{"pid": d["ProcessId"], "name": d["Name"], "cmdline": d.get("CommandLine") or ""} for d in data]


def cmd_scan(args):
    procs = list_qianniu_processes()
    if not procs:
        print("[!] no Qianniu processes running"); return 1
    print(f"[+] {len(procs)} Qianniu-related process(es):")
    found_port = None
    for p in procs:
        port = None
        for tok in p["cmdline"].split():
            if tok.startswith("--remote-debugging-port="):
                port = int(tok.split("=", 1)[1])
                break
            if tok == "--remote-debugging-port" and False:
                pass  # value style not used by Chromium
        marker = f"  [DEBUG PORT={port}]" if port else ""
        print(f"  pid={p['pid']:>6}  {p['name']}{marker}")
        if port: found_port = port

    # try common ports anyway
    print("\n[*] probing common ports 9222-9230 ...")
    for port in range(9222, 9231):
        try:
            r = requests.get(f"http://127.0.0.1:{port}/json/version", timeout=0.5)
            if r.ok:
                v = r.json()
                print(f"  [+] port {port} → {v.get('Browser')} | {v.get('User-Agent','')[:60]}")
                found_port = port
        except Exception:
            pass

    if found_port:
        print(f"\n[OK] DevTools available on port {found_port}")
        print(f"     open http://127.0.0.1:{found_port} in Chrome/Edge")
    else:
        print("\n[!] no DevTools port detected. Run 'enable' to add launch flag.")
    return 0


def cmd_enable(args):
    """Modify the start-menu shortcut to add --remote-debugging-port=N."""
    if not SHORTCUT.exists():
        print(f"[-] shortcut not found: {SHORTCUT}", file=sys.stderr); return 2
    backup = SHORTCUT.with_suffix(".lnk.bak")
    if not backup.exists():
        shutil.copy2(SHORTCUT, backup)
        print(f"[+] backup → {backup}")

    flag = f"--remote-debugging-port={args.port}"
    # Use WScript.Shell via PowerShell to read+modify args
    ps = f"""
$lnk = '{SHORTCUT}'
$sh = New-Object -ComObject WScript.Shell
$s = $sh.CreateShortcut($lnk)
$args = $s.Arguments
if ($args -notmatch 'remote-debugging-port') {{
    if ($args) {{ $s.Arguments = "$args {flag}" }} else {{ $s.Arguments = '{flag}' }}
    $s.Save()
    Write-Output "MODIFIED: $($s.Arguments)"
}} else {{
    Write-Output "ALREADY HAS DEBUG PORT: $args"
}}
"""
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    print(r.stdout.strip())
    if r.returncode != 0:
        print(r.stderr, file=sys.stderr); return r.returncode
    print(f"\n[+] Now: close Qianniu fully, then launch from Start Menu.")
    print(f"    After login, run:  python probe_cef.py targets --port {args.port}")
    return 0


def cmd_disable(args):
    if not SHORTCUT.exists():
        print(f"[-] shortcut not found"); return 2
    backup = SHORTCUT.with_suffix(".lnk.bak")
    if backup.exists():
        shutil.copy2(backup, SHORTCUT)
        print(f"[+] restored from {backup}")
        return 0
    # otherwise strip flag manually
    ps = f"""
$lnk = '{SHORTCUT}'
$sh = New-Object -ComObject WScript.Shell
$s = $sh.CreateShortcut($lnk)
$s.Arguments = ($s.Arguments -replace '--remote-debugging-port=\\d+\\s*','').Trim()
$s.Save()
Write-Output "ARGS NOW: $($s.Arguments)"
"""
    r = subprocess.run(["powershell","-NoProfile","-Command", ps], capture_output=True, text=True)
    print(r.stdout.strip())
    return 0


def cmd_targets(args):
    url = f"http://127.0.0.1:{args.port}/json"
    try:
        r = requests.get(url, timeout=2)
        r.raise_for_status()
    except Exception as e:
        print(f"[-] cannot reach {url}: {e}", file=sys.stderr); return 2
    targets = r.json()
    print(f"[+] {len(targets)} CDP target(s):")
    for i, t in enumerate(targets):
        print(f"\n  [{i}] type={t.get('type')}  title={t.get('title','')[:80]}")
        print(f"      url={t.get('url','')[:120]}")
        print(f"      ws={t.get('webSocketDebuggerUrl','')}")
    return 0


def cmd_hook_ws(args):
    """Inject JS into a CEF target that wraps WebSocket and prints all frames."""
    if websocket is None:
        print("ERROR: pip install websocket-client", file=sys.stderr); return 2
    targets = requests.get(f"http://127.0.0.1:{args.port}/json", timeout=2).json()
    if not (0 <= args.target_index < len(targets)):
        print(f"[-] target index out of range (0..{len(targets)-1})"); return 2
    t = targets[args.target_index]
    ws_url = t["webSocketDebuggerUrl"]
    print(f"[+] attaching to: {t.get('title')} | {t.get('url','')[:80]}")

    js = r"""
(function() {
    if (window.__qn_ws_hooked__) return '[already hooked]';
    window.__qn_ws_hooked__ = true;
    window.__qn_ws_log__ = [];
    const origSend = WebSocket.prototype.send;
    WebSocket.prototype.send = function(data) {
        try {
            const repr = (typeof data === 'string') ? data
                : (data instanceof ArrayBuffer ? '[ArrayBuffer ' + data.byteLength + 'B]'
                : '[Blob ' + (data && data.size) + 'B]');
            window.__qn_ws_log__.push({dir:'OUT', t:Date.now(), url:this.url, data: repr.slice(0,500)});
            console.log('[QN-WS-OUT]', this.url, repr.slice(0,500));
        } catch(e) {}
        return origSend.apply(this, arguments);
    };
    const origAdd = WebSocket.prototype.addEventListener;
    WebSocket.prototype.addEventListener = function(type, fn, opts) {
        if (type === 'message') {
            const wrapped = function(ev) {
                try {
                    const repr = (typeof ev.data === 'string') ? ev.data
                        : (ev.data instanceof ArrayBuffer ? '[ArrayBuffer ' + ev.data.byteLength + 'B]' : '[Blob]');
                    window.__qn_ws_log__.push({dir:'IN', t:Date.now(), url:this.url, data: repr.slice(0,500)});
                    console.log('[QN-WS-IN]', this.url, repr.slice(0,500));
                } catch(e) {}
                return fn.apply(this, arguments);
            };
            return origAdd.call(this, type, wrapped, opts);
        }
        return origAdd.apply(this, arguments);
    };
    return '[hook installed: window.__qn_ws_log__]';
})();
"""

    ws = websocket.create_connection(ws_url, timeout=5)
    msg_id = 0

    def send(method, params=None):
        nonlocal msg_id
        msg_id += 1
        ws.send(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
        # collect responses (also events) until we see our id
        while True:
            r = json.loads(ws.recv())
            if r.get("id") == msg_id:
                return r

    send("Runtime.enable")
    res = send("Runtime.evaluate", {"expression": js, "returnByValue": True})
    val = res.get("result", {}).get("result", {}).get("value")
    print(f"[+] inject result: {val}")

    print(f"[*] now use Qianniu — sending/receiving messages will print here.")
    print(f"[*] target also accumulates log in window.__qn_ws_log__ (inspect via DevTools).")
    # Subscribe to console events
    send("Console.enable")
    try:
        while True:
            raw = ws.recv()
            try:
                ev = json.loads(raw)
            except Exception:
                continue
            if ev.get("method") == "Console.messageAdded":
                m = ev["params"]["message"]
                if "QN-WS" in (m.get("text") or ""):
                    print(f"  {m['text']}")
    except KeyboardInterrupt:
        print("\n[*] disconnected")
    finally:
        ws.close()
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("scan", help="probe running Qianniu processes for DevTools port")

    en = sub.add_parser("enable", help="modify start-menu shortcut to add debug port")
    en.add_argument("--port", type=int, default=9222)

    sub.add_parser("disable", help="remove debug-port flag from shortcut")

    tg = sub.add_parser("targets", help="list CDP targets")
    tg.add_argument("--port", type=int, default=9222)

    hk = sub.add_parser("hook-ws", help="inject WebSocket logger into a target")
    hk.add_argument("--port", type=int, default=9222)
    hk.add_argument("--target-index", type=int, default=0)

    args = ap.parse_args()
    return {
        "scan": cmd_scan,
        "enable": cmd_enable,
        "disable": cmd_disable,
        "targets": cmd_targets,
        "hook-ws": cmd_hook_ws,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main() or 0)
