"""Endpoint table for upstream XAI / Grok endpoints.

This module keeps URL construction in one place and supports runtime-selectable
upstream routing:
- direct to grok.com
- cloudflare_worker base URL
"""

from app.platform.config.snapshot import get_config

ASSETS_CDN = "https://assets.grok.com"
WS_LIVEKIT = "wss://livekit.grok.com"
ACCEPT_TOS = "https://accounts.x.ai/auth_mgmt.AuthManagement/SetTosAcceptedVersion"


def get_base() -> str:
    mode = str(get_config("proxy.egress.mode", "direct") or "direct").strip().lower()
    if mode == "cloudflare_worker":
        worker_base = str(get_config("proxy.egress.worker_base_url", "") or "").strip().rstrip("/")
        if worker_base:
            return worker_base
    # Backward compatibility with older config keys.
    legacy_mode = str(get_config("proxy.upstream.mode", "direct") or "direct").strip().lower()
    if legacy_mode == "cloudflare_worker":
        legacy_base = str(get_config("proxy.upstream.worker_base_url", "") or "").strip().rstrip("/")
        if legacy_base:
            return legacy_base
    return "https://grok.com"


def get_assets_base() -> str:
    """Return the base URL for static asset downloads.

    Only when ``proxy.egress.mode = cloudflare_worker`` and a
    ``worker_base_url`` is set do we route resource requests through the
    worker. Otherwise keep the original ``assets.grok.com`` CDN so ``direct``
    mode behaviour is unchanged.
    """
    mode = str(get_config("proxy.egress.mode", "direct") or "direct").strip().lower()
    if mode == "cloudflare_worker":
        worker_base = str(get_config("proxy.egress.worker_base_url", "") or "").strip().rstrip("/")
        if worker_base:
            return worker_base
    legacy_mode = str(get_config("proxy.upstream.mode", "direct") or "direct").strip().lower()
    if legacy_mode == "cloudflare_worker":
        legacy_base = str(get_config("proxy.upstream.worker_base_url", "") or "").strip().rstrip("/")
        if legacy_base:
            return legacy_base
    return ASSETS_CDN


def get_chat() -> str:
    return f"{get_base()}/rest/app-chat/conversations/new"


def get_assets_upload() -> str:
    return f"{get_base()}/rest/app-chat/upload-file"


def get_assets_list() -> str:
    return f"{get_base()}/rest/assets"


def get_assets_delete() -> str:
    return f"{get_base()}/rest/assets-metadata"


def get_rate_limits() -> str:
    return f"{get_base()}/rest/rate-limits"


def get_user_settings() -> str:
    return f"{get_base()}/rest/user-settings"


def get_nsfw_mgmt() -> str:
    return f"{get_base()}/auth_mgmt.AuthManagement/UpdateUserFeatureControls"


def get_set_birth() -> str:
    return f"{get_base()}/rest/auth/set-birth-date"


def get_media_post() -> str:
    return f"{get_base()}/rest/media/post/create"


def get_media_post_link() -> str:
    return f"{get_base()}/rest/media/post/create-link"


def get_video_upscale() -> str:
    return f"{get_base()}/rest/media/video/upscale"


def get_ws_imagine() -> str:
    # Keep default Grok websocket unless upstream explicitly supports ws.
    mode = str(get_config("proxy.egress.mode", "direct") or "direct").strip().lower()
    if mode == "cloudflare_worker":
        ws_base = str(get_config("proxy.egress.worker_ws_base_url", "") or "").strip().rstrip("/")
        if ws_base:
            return f"{ws_base}/ws/imagine/listen"
    # Backward compatibility with older config keys.
    legacy_mode = str(get_config("proxy.upstream.mode", "direct") or "direct").strip().lower()
    if legacy_mode == "cloudflare_worker":
        legacy_ws_base = str(get_config("proxy.upstream.worker_ws_base_url", "") or "").strip().rstrip("/")
        if legacy_ws_base:
            return f"{legacy_ws_base}/ws/imagine/listen"
    return "wss://grok.com/ws/imagine/listen"


def get_livekit_tokens() -> str:
    return f"{get_base()}/rest/livekit/tokens"


def get_home() -> str:
    return f"{get_base()}/"


__all__ = [
    "ASSETS_CDN", "WS_LIVEKIT", "ACCEPT_TOS",
    "get_base", "get_assets_base", "get_home",
    "get_chat",
    "get_assets_upload", "get_assets_list", "get_assets_delete",
    "get_rate_limits", "get_user_settings",
    "get_nsfw_mgmt", "get_set_birth",
    "get_media_post", "get_media_post_link", "get_video_upscale",
    "get_ws_imagine", "get_livekit_tokens",
]
