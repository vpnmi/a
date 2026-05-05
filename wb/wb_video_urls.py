# -*- coding: utf-8 -*-
"""从 WB card.json / card_media 结构中尽量提取可内嵌播放的视频 URL（去重保序）。"""
from __future__ import annotations

import json
from typing import Any

_VIDEO_EXT = (".mp4", ".webm", ".m3u8", ".mpd")
_VIDEO_KEYS = frozenset(
    {
        "video",
        "videoUrl",
        "video_url",
        "previewVideo",
        "preview_video",
        "hls",
        "url",
        "src",
        "mp4",
        "file",
        "path",
    }
)


def _looks_like_video_url(s: str) -> bool:
    low = s.lower().split("?")[0]
    if any(low.endswith(ext) for ext in _VIDEO_EXT):
        return True
    if "/video" in low or "videocard" in low or "videocontent" in low:
        return True
    return False


def _walk(obj: Any, out: list[str], seen: set[str], limit: int) -> None:
    if len(out) >= limit:
        return
    if isinstance(obj, str):
        s = obj.strip()
        if not s.startswith("http"):
            return
        if not _looks_like_video_url(s):
            return
        if s not in seen:
            seen.add(s)
            out.append(s)
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            ks = str(k).lower() if k is not None else ""
            if isinstance(v, str) and v.strip().startswith("http"):
                if ks in _VIDEO_KEYS or "video" in ks or "hls" in ks:
                    s = v.strip()
                    if _looks_like_video_url(s) and s not in seen:
                        seen.add(s)
                        out.append(s)
                        if len(out) >= limit:
                            return
            _walk(v, out, seen, limit)
    elif isinstance(obj, list):
        for x in obj:
            _walk(x, out, seen, limit)


def extract_video_urls_from_card(
    card: dict | None,
    *,
    media_json: dict | None = None,
    limit: int = 12,
) -> list[str]:
    """
    从 card.json 对象与可选的 card_media_json 合并扫描。
    """
    out: list[str] = []
    seen: set[str] = set()
    if isinstance(card, dict):
        _walk(card, out, seen, limit)
    if isinstance(media_json, dict) and len(out) < limit:
        _walk(media_json, out, seen, limit)
    return out


def parse_json_if_str(v: Any) -> Any:
    if isinstance(v, str) and v.strip():
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return None
    return v
