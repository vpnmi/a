"""配置持久化(per-shop cookie / AI 总开关 / 全局 AI providers)。
存到 data/qn_sidebar_qt.json。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_FILE = _PROJECT_ROOT / "data" / "qn_sidebar_qt.json"

# AI provider 预设(用户点 "+ DeepSeek" 等快速建)
PROVIDER_PRESETS = {
    "DeepSeek":     {"base_url": "https://api.deepseek.com/v1",  "model": "deepseek-chat"},
    "OpenAI":       {"base_url": "https://api.openai.com/v1",    "model": "gpt-4o-mini"},
    "Moonshot":     {"base_url": "https://api.moonshot.cn/v1",   "model": "moonshot-v1-8k"},
    "智谱 GLM":      {"base_url": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash"},
    "通义千问":       {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus"},
    "Anthropic":    {"base_url": "https://api.anthropic.com/v1", "model": "claude-sonnet-4-6"},
    "OpenAI Proxy": {"base_url": "https://chat.tejiaapi.com/v1", "model": "gpt-4o-mini"},
}


DEFAULT_CONFIG: dict[str, Any] = {
    "shops": {
        # shop_name: {
        #     "cookie_file": "...",
        #     "ai_enabled": False,
        #     "rate_per_buyer_min_s": 10,
        # }
    },
    # 全局 AI providers(跨店共享)
    "ai_providers": [
        # {"name": "DeepSeek", "base_url": "...", "api_key": "sk-...", "model": "deepseek-chat"}
    ],
    "ai_active": "",   # 当前激活的 provider name
    "ui": {
        "default_tab": "pending",
        "show_avatar": True,
    },
}


def _ensure_dir():
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)


def load() -> dict[str, Any]:
    _ensure_dir()
    if not CONFIG_FILE.exists():
        return json.loads(json.dumps(DEFAULT_CONFIG))   # deep copy
    try:
        cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        # merge defaults
        for k, v in DEFAULT_CONFIG.items():
            cfg.setdefault(k, v)
        return cfg
    except Exception:
        return json.loads(json.dumps(DEFAULT_CONFIG))


def save(cfg: dict[str, Any]) -> None:
    _ensure_dir()
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------- shops ----------

# AI 模式枚举(写到 shops[shop].ai_mode):
#   "auto"  — 全自动:AI 直接发,人不参与
#   "semi"  — 半自动:AI 生成 → 写到千牛输入框,等人点发送
#   "smart" — 智能:AI 自判 → SEND 直发 / DRAFT 写输入框 / HUMAN 暂停
#   "off"   — 关闭:不调 AI(等同纯人工)
AI_MODES = ("auto", "semi", "smart", "off")


def shop_config(shop: str) -> dict:
    cfg = load()
    return cfg.get("shops", {}).get(shop, {})


def update_shop(shop: str, patch: dict) -> dict:
    cfg = load()
    shops = cfg.setdefault("shops", {})
    cur = shops.setdefault(shop, {})
    cur.update(patch)
    save(cfg)
    return cur


def get_ai_mode(shop: str) -> str:
    """读 shop 的 AI 模式。兼容旧字段 ai_enabled:
       True → "auto",False(或缺失)→ "off"。"""
    sc = shop_config(shop)
    mode = sc.get("ai_mode")
    if mode in AI_MODES:
        return mode
    return "auto" if bool(sc.get("ai_enabled")) else "off"


def set_ai_mode(shop: str, mode: str) -> None:
    """写 shop 的 AI 模式(同时同步 ai_enabled 兼容字段)。"""
    if mode not in AI_MODES:
        raise ValueError(f"invalid ai_mode {mode!r}, must be one of {AI_MODES}")
    update_shop(shop, {"ai_mode": mode, "ai_enabled": (mode != "off")})


# ---------- AI providers ----------

def list_providers() -> list[dict]:
    return load().get("ai_providers", [])


def get_active_provider() -> dict | None:
    """全局默认 provider(新店未绑定时的 fallback)。"""
    cfg = load()
    name = cfg.get("ai_active", "")
    for p in cfg.get("ai_providers", []):
        if p.get("name") == name:
            return p
    return None


def get_active_provider_for_shop(shop: str) -> dict | None:
    """resolve 顺序:shops[shop].ai_provider → 全局 ai_active → None。
    用来让每个店绑独立 FastGPT App(独立 KB / prompt / API key)。"""
    cfg = load()
    providers = cfg.get("ai_providers", []) or []
    # 1. per-shop 绑定
    sc = (cfg.get("shops") or {}).get(shop) or {}
    bound = sc.get("ai_provider") or ""
    if bound:
        for p in providers:
            if p.get("name") == bound:
                return p
        # 绑了但 provider 没了(被删/改名)→ 落到 fallback
    # 2. 全局 fallback
    name = cfg.get("ai_active") or ""
    for p in providers:
        if p.get("name") == name:
            return p
    return None


def set_shop_provider(shop: str, provider_name: str) -> None:
    """绑定 shop → provider_name。空字符串 = 解绑(回 fallback 全局 active)。"""
    update_shop(shop, {"ai_provider": provider_name or ""})


def set_active_provider(name: str) -> None:
    cfg = load()
    cfg["ai_active"] = name
    save(cfg)


def upsert_provider(provider: dict) -> None:
    """provider = {name, base_url, api_key, model}。按 name 去重(更新或插入)。"""
    cfg = load()
    providers = cfg.setdefault("ai_providers", [])
    for i, p in enumerate(providers):
        if p.get("name") == provider.get("name"):
            providers[i] = provider
            break
    else:
        providers.append(provider)
    # 第一个 provider 自动设 active
    if not cfg.get("ai_active"):
        cfg["ai_active"] = provider.get("name", "")
    save(cfg)


def delete_provider(name: str) -> None:
    cfg = load()
    cfg["ai_providers"] = [p for p in cfg.get("ai_providers", []) if p.get("name") != name]
    if cfg.get("ai_active") == name:
        cfg["ai_active"] = (cfg["ai_providers"][0]["name"] if cfg["ai_providers"] else "")
    save(cfg)
