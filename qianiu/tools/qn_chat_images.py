"""千牛聊天图片读取 —— 直读千牛永久图片存储目录。

千牛 9.97 用自定义协议 `pic:impicture|<hash>?filepath=<abs_path>` 在 web 聊天器里展示
图片。filepath 指向**永久存储路径**(不是 Chromium 的 LRU cache),格式:

    D:\\AliWorkbenchData\\NewAppData\\msgImage\\<hash 前 2 位>\\<完整 32 位 hash>.<ext>

例:D:\\AliWorkbenchData\\NewAppData\\msgImage\\3c\\3cccb63d55d74e830fe6781bfc1184a5.png

比 Chromium Cache_Data 优势:
- ✅ **永久存储**,不会被 LRU 驱逐
- ✅ 文件名 = 内容 MD5 hash + 原始扩展名
- ✅ 按 hash 前 2 位分桶组织(filesystem 性能友好)
- ✅ 跟 chat 里 web img.src 是一一对应(从 Network tab 拿 pic:impicture URL 就能反查)

API:
    cache = ChatImageCache()                       # 自动定位 msgImage 目录
    imgs = cache.list_images_since(unix_ts)        # 列时间窗内所有图
    p = cache.find_for_message(msg_ts, ±tol_sec)   # 单条消息匹配
    p = cache.find_by_hash("3cccb63d...")          # 直接按 hash 反查(从 web 拿到 pic:impicture 后用)
    cache.copy_to_local(p, dest)                   # 复制到 AI 可访问目录
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

# 千牛永久图片存储(NewAppData 标准位置;不同安装可能在 D:/E:/ 等盘)
PRIMARY_CANDIDATES = [
    Path("D:/AliWorkbenchData/NewAppData/msgImage"),
    Path("C:/AliWorkbenchData/NewAppData/msgImage"),
    Path("E:/AliWorkbenchData/NewAppData/msgImage"),
]

# Chromium cache fallback(永久存储不存在时用)
QIANNIU_TEMP = Path.home() / "AppData" / "Local" / "QianniuTemp"

_SIGS = [
    (b"\xff\xd8\xff",            ".jpg",  "JPEG"),
    (b"\x89PNG\r\n\x1a\n",        ".png",  "PNG"),
    (b"GIF87a",                   ".gif",  "GIF"),
    (b"GIF89a",                   ".gif",  "GIF"),
]


def _detect_type(head: bytes) -> tuple[str, str] | None:
    for sig, ext, name in _SIGS:
        if head.startswith(sig):
            return ext, name
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp", "WEBP"
    return None


def _find_msg_image_dir() -> Path | None:
    for p in PRIMARY_CANDIDATES:
        if p.is_dir():
            return p
    return None


def _find_chromium_cache_dir() -> Path | None:
    """Chromium cache 兜底(永久 msgImage 不存在时)。"""
    candidates = []
    for cache_dir in QIANNIU_TEMP.glob("*/Cache/Cache_Data"):
        if cache_dir.is_dir():
            try:
                mt = max(p.stat().st_mtime for p in cache_dir.glob("f_*") if p.is_file())
                candidates.append((mt, cache_dir))
            except (ValueError, OSError):
                pass
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][1]


class ChatImageCache:
    def __init__(self, base_dir: Path | None = None):
        if base_dir:
            self.base_dir = Path(base_dir)
            self.is_primary = "msgImage" in str(self.base_dir).lower()
        else:
            primary = _find_msg_image_dir()
            if primary:
                self.base_dir = primary
                self.is_primary = True
            else:
                fallback = _find_chromium_cache_dir()
                if not fallback:
                    raise FileNotFoundError(
                        "找不到千牛图片目录。期望:\n"
                        f"  - {PRIMARY_CANDIDATES[0]}(永久存储)\n"
                        f"  - {QIANNIU_TEMP}/<account>/Cache/Cache_Data(LRU 兜底)"
                    )
                self.base_dir = fallback
                self.is_primary = False

    def _iter_image_files(self):
        """遍历所有图片文件(永久存储:递归 hash 桶;Chromium cache:f_* 平铺)。"""
        if self.is_primary:
            for sub in self.base_dir.iterdir():
                if not sub.is_dir():
                    continue
                for f in sub.iterdir():
                    if f.is_file():
                        yield f
        else:
            for f in self.base_dir.glob("f_*"):
                if f.is_file():
                    yield f

    def list_images_since(self, since_ts: float, until_ts: float | None = None) -> list[dict]:
        """列 mtime ∈ [since, until] 的图片,按 mtime 升序。
           item: {path, mtime, type, ext, size, hash(只对永久存储有意义)}"""
        if until_ts is None:
            until_ts = time.time() + 1
        out = []
        for p in self._iter_image_files():
            mt = p.stat().st_mtime
            if mt < since_ts or mt > until_ts:
                continue
            try:
                head = p.read_bytes()[:16]
            except (OSError, PermissionError):
                continue
            tp = _detect_type(head)
            if not tp:
                continue
            ext, name = tp
            item = {
                "path": p, "mtime": mt, "type": name, "ext": ext,
                "size": p.stat().st_size,
                "hash": p.stem if self.is_primary else None,  # 永久存储里 stem = MD5 hash
            }
            out.append(item)
        out.sort(key=lambda x: x["mtime"])
        return out

    def find_for_message(self, msg_ts: float, tolerance_before: float = 5,
                          tolerance_after: float = 30) -> Path | None:
        """消息 timestamp 附近找最匹配的图片。"""
        candidates = self.list_images_since(msg_ts - tolerance_before, msg_ts + tolerance_after)
        if not candidates:
            return None
        best = min(candidates, key=lambda x: abs(x["mtime"] - msg_ts))
        return best["path"]

    def find_by_hash(self, hash_str: str) -> Path | None:
        """直接按 MD5 hash 反查(从 web `pic:impicture|<hash>?filepath=...` 提取后用)。
           只对永久存储有意义,Chromium cache 没有 hash 关联。"""
        if not self.is_primary:
            return None
        if len(hash_str) < 2:
            return None
        bucket = self.base_dir / hash_str[:2]
        if not bucket.is_dir():
            return None
        for f in bucket.iterdir():
            if f.is_file() and f.stem == hash_str:
                return f
        return None

    def copy_to_local(self, src: Path, dest_dir: Path | str = "data/qn_chat_images",
                       prefix: str = "img") -> Path:
        """复制到产线可访问位置(带正确扩展名 + 时间戳命名)。"""
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        # 永久存储已有正确扩展名;Chromium cache 需要按文件头识别扩展名
        if self.is_primary:
            dest = dest_dir / f"{prefix}_{int(src.stat().st_mtime)}_{src.name}"
        else:
            head = src.read_bytes()[:16]
            tp = _detect_type(head)
            if not tp:
                raise ValueError(f"非图片文件: {src}")
            ext, _ = tp
            dest = dest_dir / f"{prefix}_{int(src.stat().st_mtime)}_{src.name}{ext}"
        shutil.copy2(src, dest)
        return dest


# ---------- CLI ----------

if __name__ == "__main__":
    import argparse
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default=None, help="时间戳(unix epoch),默认 7 天前")
    ap.add_argument("--copy", action="store_true", help="复制到 data/qn_chat_images/")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--hash", help="按 MD5 hash 直查文件")
    args = ap.parse_args()

    cache = ChatImageCache()
    print(f"图片源: {cache.base_dir}  ({'永久存储' if cache.is_primary else 'Chromium LRU cache'})")

    if args.hash:
        p = cache.find_by_hash(args.hash)
        print(f"hash={args.hash} → {p}")
    else:
        since = float(args.since) if args.since else (time.time() - 7 * 86400)
        imgs = cache.list_images_since(since)
        print(f"\n时间窗内共 {len(imgs)} 张图片:")
        for img in imgs[-args.limit:]:
            ts_str = time.strftime("%m-%d %H:%M:%S", time.localtime(img["mtime"]))
            hashshow = f"  hash={img['hash'][:8]}" if img.get("hash") else ""
            print(f"  {img['type']:4}  {img['size']/1024:>8.1f}KB  {ts_str}  {img['path'].name}{hashshow}")
            if args.copy:
                dest = cache.copy_to_local(img["path"])
                print(f"    → {dest}")
