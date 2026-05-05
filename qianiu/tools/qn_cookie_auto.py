"""千牛 cookie 自动获取 — 解 Chromium v10 加密。

千牛把 cookies 用 Chromium DPAPI v10 加密存:
  1. master_key 在 %LOCALAPPDATA%\\QianniuTemp\\LocalPrefs.json (os_crypt.encrypted_key)
     用 Windows DPAPI 包了一层(只有当前登录用户能解,免密)
  2. 单条 cookie:`v10` + 12B nonce + ciphertext + 16B GCM tag,用 master_key AES-GCM 解
  3. Cookies SQLite 在 %LOCALAPPDATA%\\QianniuTemp\\<account>\\[Network\\]Cookies

替代之前手抓 SAZ → 解 cURL 的方案。零交互,sidebar 启动即可调用。
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path
from typing import Optional


# ============== Win32 force copy(绕过千牛文件锁)==============

GENERIC_READ = 0x80000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
FILE_SHARE_DELETE = 0x00000004
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000   # 关键:配 SeBackupPrivilege 绕共享锁
SE_PRIVILEGE_ENABLED = 0x00000002
TOKEN_ADJUST_PRIVILEGES = 0x0020
TOKEN_QUERY = 0x0008


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD),
                ("HighPart", wintypes.LONG)]


class _LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", _LUID),
                ("Attributes", wintypes.DWORD)]


class _TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wintypes.DWORD),
                ("Privileges", _LUID_AND_ATTRIBUTES * 1)]


def _enable_backup_privilege() -> bool:
    """启用 SeBackupPrivilege + SeRestorePrivilege(admin 才能启)。
       用 pywin32 而非 ctypes — 后者 64-bit handle argtypes 容易踩坑。"""
    try:
        import win32api, win32security
    except ImportError:
        return False
    try:
        token = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(),
            win32security.TOKEN_ADJUST_PRIVILEGES | win32security.TOKEN_QUERY,
        )
        new_state = []
        for priv in (win32security.SE_BACKUP_NAME, win32security.SE_RESTORE_NAME):
            luid = win32security.LookupPrivilegeValue(None, priv)
            new_state.append((luid, win32security.SE_PRIVILEGE_ENABLED))
        win32security.AdjustTokenPrivileges(token, False, new_state)
        # GetLastError == 0 全启,1300 = ERROR_NOT_ALL_ASSIGNED(非 admin)
        err = win32api.GetLastError()
        return err == 0
    except Exception:
        return False


def _vss_copy(src: Path, dst: Path) -> None:
    """Volume Shadow Copy:创建 C: 快照,从快照里拷,完全绕过 live 锁。
       需要 admin。比 backup-semantics 更强,对千牛级硬锁也 work。"""
    import subprocess
    src_str = str(src)
    if not src_str[1:3] == ":\\" or src_str[0].upper() != "C":
        raise ValueError(f"VSS 只对 C: 实现,路径: {src_str}")
    # 拿 C:\ 之后的相对路径
    rel = src_str[3:]    # 'Users\li\AppData\...'

    # PowerShell 一条龙:清旧 shadow → create → copy → delete
    # 用 try/finally 确保 shadow 被删,防止堆满 64 个上限
    ps = f'''
    $ErrorActionPreference = "Stop"
    # 清光所有 ClientAccessible shadow(都是我们自己以前的残留,不影响系统备份)
    Get-WmiObject Win32_ShadowCopy | Where-Object {{ $_.ClientAccessible -eq $true }} | ForEach-Object {{
        try {{ $_.Delete() }} catch {{}}
    }}
    Start-Sleep -Milliseconds 500
    # 创建新 shadow
    $r = (Get-WmiObject -List Win32_ShadowCopy).Create("C:\\\\","ClientAccessible")
    if ($r.ReturnValue -ne 0) {{ throw "VSS create failed: ReturnValue=$($r.ReturnValue)" }}
    $sc = Get-WmiObject Win32_ShadowCopy | Where-Object {{ $_.ID -eq $r.ShadowID }}
    $shadowSrc = $sc.DeviceObject + "\\{rel}"
    try {{
        Copy-Item -LiteralPath $shadowSrc -Destination "{dst}" -Force
    }} finally {{
        try {{ $sc.Delete() }} catch {{}}
    }}
    Write-Host "OK"
    '''
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=30,
    )
    if proc.returncode != 0:
        raise OSError(f"VSS copy failed:\n  stdout: {proc.stdout[:300]}\n  "
                       f"stderr: {proc.stderr[:300]}")
    if not Path(dst).exists() or Path(dst).stat().st_size == 0:
        raise OSError(f"VSS copy produced empty/missing file: {dst}")


def _force_copy(src: Path, dst: Path) -> None:
    """绕共享锁拷千牛 Cookies。
       关键:启用 SeBackupPrivilege + FILE_FLAG_BACKUP_SEMANTICS。
       管理员模式下能 work,普通用户会 fail(SeBackupPrivilege 启不了)。"""
    if not _enable_backup_privilege():
        raise PermissionError(
            "启用 SeBackupPrivilege 失败 — 需要管理员权限。\n"
            "  关闭普通 cmd,以管理员身份重开 cmd 再跑 sidebar。"
        )

    k32 = ctypes.windll.kernel32
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    ]
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                              wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                              ctypes.c_void_p]
    k32.ReadFile.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = wintypes.BOOL

    h = k32.CreateFileW(
        str(src), GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        None, OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS,    # 配 SeBackupPrivilege 让独占锁不挡我们
        None,
    )
    if not h or h == 0xFFFFFFFFFFFFFFFF:
        raise OSError(f"CreateFileW failed for {src}: errno={ctypes.GetLastError()}")
    try:
        BUF = 64 * 1024
        buf = ctypes.create_string_buffer(BUF)
        bytes_read = wintypes.DWORD(0)
        with open(dst, "wb") as fdst:
            while True:
                ok = k32.ReadFile(h, buf, BUF, ctypes.byref(bytes_read), None)
                if not ok:
                    raise OSError(f"ReadFile failed: {ctypes.GetLastError()}")
                if bytes_read.value == 0:
                    break
                fdst.write(buf.raw[:bytes_read.value])
    finally:
        k32.CloseHandle(h)

QIANNIU_TEMP = Path(r"C:\Users\li\AppData\Local\QianniuTemp")
LOCAL_PREFS = QIANNIU_TEMP / "LocalPrefs.json"


# ============== Windows DPAPI ==============

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_unprotect(data: bytes) -> bytes:
    """CryptUnprotectData — 当前 Windows 用户解,无 prompt。"""
    in_blob = _DATA_BLOB(len(data),
                          ctypes.cast(ctypes.create_string_buffer(data),
                                      ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
    ):
        raise OSError(ctypes.GetLastError(), "CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


# ============== master key ==============

_master_key_cache: bytes | None = None


def get_master_key(local_prefs_path: Path = LOCAL_PREFS) -> bytes:
    """读 LocalPrefs.json → 解 os_crypt.encrypted_key → 返回 32 bytes AES key。"""
    global _master_key_cache
    if _master_key_cache:
        return _master_key_cache
    if not local_prefs_path.exists():
        raise FileNotFoundError(f"LocalPrefs.json 没找到: {local_prefs_path}")
    cfg = json.loads(local_prefs_path.read_text(encoding="utf-8"))
    enc_b64 = cfg.get("os_crypt", {}).get("encrypted_key")
    if not enc_b64:
        raise ValueError("LocalPrefs.json 里没 os_crypt.encrypted_key")
    enc = base64.b64decode(enc_b64)
    if not enc.startswith(b"DPAPI"):
        raise ValueError(f"encrypted_key prefix 异常: {enc[:5]!r}")
    master = _dpapi_unprotect(enc[5:])  # 跳过 'DPAPI' 前缀
    if len(master) != 32:
        raise ValueError(f"master key 长度异常: {len(master)} (期望 32)")
    _master_key_cache = master
    return master


# ============== cookie 解密 ==============

def _decrypt_v10(value: bytes, master: bytes) -> str:
    """v10 cookie:`v10` + 12B nonce + ciphertext + 16B GCM tag。"""
    if not value.startswith(b"v10"):
        raise ValueError(f"不是 v10 加密: prefix={value[:3]!r}")
    nonce = value[3:15]
    payload = value[15:]   # ciphertext + 16B tag
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise ImportError("缺依赖: pip install cryptography")
    return AESGCM(master).decrypt(nonce, payload, None).decode("utf-8", errors="replace")


# ============== account 枚举 ==============

def list_accounts() -> list[dict]:
    """枚举 QianniuTemp 下所有有 cookies 的账号目录。"""
    if not QIANNIU_TEMP.exists():
        return []
    out = []
    for sub in QIANNIU_TEMP.iterdir():
        if not sub.is_dir(): continue
        # cookies 可能在 sub/Cookies 或 sub/Network/Cookies
        cookie_path = None
        for cand in [sub / "Network" / "Cookies", sub / "Cookies"]:
            if cand.exists() and cand.stat().st_size > 1000:
                cookie_path = cand
                break
        if cookie_path:
            out.append({
                "uid": sub.name,
                "cookies_path": cookie_path,
                "size": cookie_path.stat().st_size,
                "mtime": cookie_path.stat().st_mtime,
            })
    out.sort(key=lambda x: -x["mtime"])  # 最新使用排前面
    return out


# ============== 提取所有 cookies(给定账号目录或 cookie 文件)==============

def extract_cookies(cookies_path: Path | str,
                      host_filter: str = "taobao.com") -> dict[str, str]:
    """读 cookies SQLite + DPAPI v10 解密,返回 {name: value}。
       host_filter:子串匹配 host_key,默认抓 taobao 全家桶(含 .tmall.com 等会被过滤掉)。
                   传 '' 抓全部。"""
    cookies_path = Path(cookies_path)
    if not cookies_path.exists():
        raise FileNotFoundError(cookies_path)

    master = get_master_key()

    # 复制(千牛独占锁) — 多策略 fallback:
    #   1. SQLite online backup 兼容路径(没千牛时 work)
    #   2. Win32 SeBackupPrivilege + FILE_FLAG_BACKUP_SEMANTICS(对软锁 work)
    #   3. Volume Shadow Copy(VSS,对硬锁也 work,需 admin)
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        copied = False
        # Try 1: SQLite online backup
        try:
            src_uri = f"file:{cookies_path}?mode=ro&nolock=1"
            src_conn = sqlite3.connect(src_uri, uri=True)
            dst_conn = sqlite3.connect(str(tmp_path))
            src_conn.backup(dst_conn)
            src_conn.close(); dst_conn.close()
            copied = True
        except sqlite3.OperationalError:
            pass
        # Try 2: Win32 backup-semantics
        if not copied:
            try:
                _force_copy(cookies_path, tmp_path)
                copied = True
            except Exception:
                pass
        # Try 3: VSS shadow copy
        if not copied:
            _vss_copy(cookies_path, tmp_path)
        c = sqlite3.connect(str(tmp_path))
        c.row_factory = sqlite3.Row

        sql = "SELECT host_key, name, value, encrypted_value FROM cookies"
        if host_filter:
            sql += " WHERE host_key LIKE ?"
            rows = c.execute(sql, (f"%{host_filter}%",)).fetchall()
        else:
            rows = c.execute(sql).fetchall()

        out: dict[str, str] = {}
        for r in rows:
            name = r["name"]
            if r["value"]:
                out[name] = r["value"]
                continue
            ev = r["encrypted_value"]
            if not ev:
                continue
            try:
                out[name] = _decrypt_v10(ev, master)
            except Exception:
                continue
        c.close()
        return out
    finally:
        try: tmp_path.unlink()
        except Exception: pass


# ============== Cookie 缓存(避免每次都 VSS,防 shadow 堆积)==============

import time

CACHE_DIR = Path("data/cookie_cache")
CACHE_TTL = 3 * 3600    # 3 小时刷一次,_m_h5_tk 8h 过期前再刷


def _load_cache(uid: str) -> dict | None:
    f = CACHE_DIR / f"{uid}.json"
    if not f.exists():
        return None
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        if time.time() - d.get("ts", 0) > CACHE_TTL:
            return None
        return d.get("cookies")
    except Exception:
        return None


def _save_cache(uid: str, cookies: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    f = CACHE_DIR / f"{uid}.json"
    f.write_text(json.dumps({"ts": time.time(), "cookies": cookies},
                              ensure_ascii=False), encoding="utf-8")


# ============== 主入口:按 unb 拿 cookies ==============

def get_cookies_by_unb(unb: str, *, force_refresh: bool = False) -> dict[str, str]:
    """按千牛账号 uid (unb) 拿 cookies。匹配 QianniuTemp 子目录前缀。
       缓存 3 小时,避免反复 VSS 把 shadow copies 堆满。"""
    target = None
    target_uid = None
    for acc in list_accounts():
        if acc["uid"] == unb or acc["uid"].startswith(unb):
            target = acc["cookies_path"]
            target_uid = acc["uid"]
            break
    if target is None:
        raise ValueError(f"unb={unb} 对应的账号目录没找到。已知:\n  " +
                         "\n  ".join(a["uid"] for a in list_accounts()))
    # 缓存命中
    if not force_refresh:
        cached = _load_cache(target_uid)
        if cached:
            return cached
    cookies = extract_cookies(target)
    _save_cache(target_uid, cookies)
    return cookies


def get_cookies_for_active(*, force_refresh: bool = False) -> dict[str, str]:
    """拿"最近使用"的账号 cookies(mtime 最新的子目录)。3 小时缓存。"""
    accs = list_accounts()
    if not accs:
        raise FileNotFoundError("QianniuTemp 下没找到任何 cookies")
    uid = accs[0]["uid"]
    if not force_refresh:
        cached = _load_cache(uid)
        if cached:
            return cached
    cookies = extract_cookies(accs[0]["cookies_path"])
    _save_cache(uid, cookies)
    return cookies


# ============== CLI / 自测 ==============

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print("=== 千牛 cookie 自动解 ===\n")

    # master key
    try:
        mk = get_master_key()
        print(f"✓ master key OK ({len(mk)} bytes)")
    except Exception as e:
        print(f"✗ master key fail: {e}")
        sys.exit(1)

    # accounts
    accs = list_accounts()
    print(f"\n找到 {len(accs)} 个 QianniuTemp 账号:")
    for a in accs[:10]:
        from datetime import datetime
        mtime = datetime.fromtimestamp(a["mtime"]).strftime("%Y-%m-%d %H:%M")
        print(f"  uid={a['uid']:20s} size={a['size']:>6} bytes mtime={mtime}")

    # 解最新账号 cookies
    if accs:
        print(f"\n解 最新账号 (uid={accs[0]['uid']}) 的 taobao.com cookies:")
        ck = extract_cookies(accs[0]["cookies_path"])
        # 关键字段
        keys_to_show = ["_tb_token_", "cookie2", "unb", "cna", "cnaui", "_l_g_",
                          "_nk_", "_m_h5_tk", "csg", "lLtC1_"]
        for k in keys_to_show:
            v = ck.get(k)
            if v:
                disp = v if len(v) <= 30 else v[:24] + "..."
                print(f"    {k:14s} = {disp}")
        print(f"\n  共 {len(ck)} 条 taobao cookies 解密成功")
        print(f"\n→ qn_orders / qn_mtop 直接接受这个 dict, 已可用")
