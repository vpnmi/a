"""千牛 AI 客服 — 知识库 Web 管理服务(Flask)。

启动方式:
  - 作为吸附栏的 thread:`from qn_kb_server import start_in_thread; start_in_thread()`
  - 独立跑:`python tools/qn_kb_server.py --port 8765`

REST API:
  GET    /                       → 主 HTML
  GET    /api/stats              → 全局统计
  GET    /api/shops              → 已知 shop 列表
  GET    /api/groups?shop_id=X   → 该店所有分组
  POST   /api/groups
  PATCH  /api/groups/<id>
  DELETE /api/groups/<id>
  GET    /api/products?shop_id=X[&group_id=Y]
  POST   /api/products
  PATCH  /api/products/<id>
  DELETE /api/products/<id>
  GET    /api/skus?product_id=X
  POST   /api/skus
  PATCH  /api/skus/<id>
  DELETE /api/skus/<id>
  GET    /api/items?shop_id=X&intent=&scope=&q=
  GET    /api/items/<id>
  POST   /api/items
  PATCH  /api/items/<id>
  DELETE /api/items/<id>
  GET    /api/prompt?shop_id=X   → 拿(fallback global)
  POST   /api/prompt             → 保存
  DELETE /api/prompt?shop_id=X   → 删 per-shop 覆盖
  POST   /api/dry_run            → 试运行 AI
  GET    /api/active_provider    → 当前激活的 AI provider (UI 显示用)
"""
from __future__ import annotations

import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from flask import Flask, jsonify, request, send_from_directory
import qn_kb as kb

# qn_sidebar_qt.config 拿激活的 AI provider
sys.path.insert(0, str(Path(__file__).parent))
try:
    from qn_sidebar_qt import config as ai_cfg
except Exception:
    ai_cfg = None


WEB_ROOT = Path(__file__).parent / "qn_kb_web"

app = Flask(__name__, static_folder=str(WEB_ROOT), static_url_path="")

# 一次性初始化 DB
kb.init_db()


# ============== static ==============

@app.route("/")
def index():
    return send_from_directory(str(WEB_ROOT), "index.html")


# ============== meta ==============

INTENT_OPTIONS = [
    {"value": "pre_sale",   "label": "售前(咨询/对比)"},
    {"value": "order",      "label": "下单/物流"},
    {"value": "after_sale", "label": "售后(退/换/赔)"},
    {"value": "marketing",  "label": "营销/优惠"},
    {"value": "account",    "label": "账户/安全"},
    {"value": "general",    "label": "通用"},
]

SCOPE_OPTIONS = [
    {"value": "global",  "label": "全店通用"},
    {"value": "group",   "label": "分组"},
    {"value": "product", "label": "商品"},
    {"value": "sku",     "label": "SKU"},
]


@app.route("/api/meta")
def api_meta():
    return jsonify({"intents": INTENT_OPTIONS, "scopes": SCOPE_OPTIONS})


@app.route("/api/stats")
def api_stats():
    shop_id = request.args.get("shop_id") or None
    return jsonify(kb.stats(shop_id))


@app.route("/api/shops")
def api_shops():
    return jsonify(kb.list_shops())


@app.route("/api/active_provider")
def api_active_provider():
    if not ai_cfg:
        return jsonify({"error": "config 模块不可用"}), 500
    p = ai_cfg.get_active_provider()
    if not p:
        return jsonify({"name": None, "model": None, "base_url": None})
    return jsonify({
        "name": p.get("name"),
        "model": p.get("model"),
        "base_url": p.get("base_url"),
    })


# ============== groups ==============

@app.route("/api/groups")
def api_list_groups():
    shop_id = request.args.get("shop_id")
    if not shop_id:
        return jsonify([])
    return jsonify(kb.list_groups(shop_id))


@app.route("/api/groups", methods=["POST"])
def api_add_group():
    d = request.get_json(force=True)
    gid = kb.add_group(
        shop_id=d["shop_id"], name=d["name"],
        parent_id=d.get("parent_id"),
        description=d.get("description", ""),
    )
    return jsonify({"id": gid})


@app.route("/api/groups/<int:gid>", methods=["PATCH"])
def api_update_group(gid):
    d = request.get_json(force=True)
    patch = {}
    if "name" in d: patch["name"] = d["name"]
    if "description" in d: patch["description"] = d["description"]
    if "parent_id" in d: patch["parent_id"] = d["parent_id"]
    if "sort_order" in d: patch["sort_order"] = d["sort_order"]
    kb.update_group(gid, **patch)
    return jsonify({"ok": True})


@app.route("/api/groups/<int:gid>", methods=["DELETE"])
def api_delete_group(gid):
    kb.delete_group(gid)
    return jsonify({"ok": True})


# ============== products ==============

@app.route("/api/products")
def api_list_products():
    shop_id = request.args.get("shop_id")
    if not shop_id: return jsonify([])
    gid_str = request.args.get("group_id")
    if gid_str == "":
        return jsonify(kb.list_products(shop_id, group_id=None))   # 未分组
    if gid_str is None:
        return jsonify(kb.list_products(shop_id))                  # 全部
    return jsonify(kb.list_products(shop_id, group_id=int(gid_str)))


@app.route("/api/products", methods=["POST"])
def api_add_product():
    d = request.get_json(force=True)
    pid = kb.add_product(
        shop_id=d["shop_id"], title=d["title"],
        group_id=d.get("group_id"), item_id=d.get("item_id", ""),
        summary=d.get("summary", ""),
    )
    return jsonify({"id": pid})


@app.route("/api/products/<int:pid>", methods=["PATCH"])
def api_update_product(pid):
    d = request.get_json(force=True)
    kb.update_product(pid, **{k: v for k, v in d.items()
                                if k in {"group_id", "item_id", "title", "summary", "enabled"}})
    return jsonify({"ok": True})


@app.route("/api/products/<int:pid>", methods=["DELETE"])
def api_delete_product(pid):
    kb.delete_product(pid)
    return jsonify({"ok": True})


# ============== skus ==============

@app.route("/api/skus")
def api_list_skus():
    pid = request.args.get("product_id", type=int)
    if not pid: return jsonify([])
    return jsonify(kb.list_skus(pid))


@app.route("/api/skus", methods=["POST"])
def api_add_sku():
    d = request.get_json(force=True)
    sid = kb.add_sku(
        product_id=d["product_id"], sku_keyword=d["sku_keyword"],
        price=d.get("price"), stock=d.get("stock"),
        redeem_format=d.get("redeem_format", ""),
    )
    return jsonify({"id": sid})


@app.route("/api/skus/<int:sid>", methods=["PATCH"])
def api_update_sku(sid):
    d = request.get_json(force=True)
    kb.update_sku(sid, **{k: v for k, v in d.items()
                            if k in {"sku_keyword", "price", "stock", "redeem_format"}})
    return jsonify({"ok": True})


@app.route("/api/skus/<int:sid>", methods=["DELETE"])
def api_delete_sku(sid):
    kb.delete_sku(sid)
    return jsonify({"ok": True})


# ============== knowledge items ==============

@app.route("/api/items")
def api_list_items():
    shop_id = request.args.get("shop_id")
    if not shop_id: return jsonify([])
    intent = request.args.get("intent") or None
    scope = request.args.get("scope") or None
    target = request.args.get("scope_target", type=int)
    q = request.args.get("q") or None
    return jsonify(kb.list_items(shop_id, intent=intent, scope=scope,
                                   scope_target=target, q=q))


@app.route("/api/items/<int:iid>")
def api_get_item(iid):
    item = kb.get_item(iid)
    if not item: return jsonify({"error": "not found"}), 404
    return jsonify(item)


@app.route("/api/items", methods=["POST"])
def api_add_item():
    d = request.get_json(force=True)
    iid = kb.add_item(
        shop_id=d["shop_id"], scope=d["scope"],
        scope_target=d.get("scope_target"), intent=d.get("intent"),
        answer=d["answer"],
        question_aliases=d.get("question_aliases", []),
        subtopics=d.get("subtopics", []),
        answer_template=d.get("answer_template", ""),
        conditions=d.get("conditions", {}),
        priority=d.get("priority", 0),
        enabled=d.get("enabled", True),
    )
    return jsonify({"id": iid})


@app.route("/api/items/<int:iid>", methods=["PATCH"])
def api_update_item(iid):
    d = request.get_json(force=True)
    kb.update_item(iid, **d)
    return jsonify({"ok": True})


@app.route("/api/items/<int:iid>", methods=["DELETE"])
def api_delete_item(iid):
    kb.delete_item(iid)
    return jsonify({"ok": True})


# ============== prompts ==============

@app.route("/api/prompt")
def api_get_prompt():
    shop_id = request.args.get("shop_id") or None
    p = kb.get_prompt(shop_id)
    return jsonify(p)


@app.route("/api/prompt", methods=["POST"])
def api_save_prompt():
    d = request.get_json(force=True)
    shop_id = d.get("shop_id")  # None = 全局
    patch = {}
    for k in ("role_persona", "guard_rules", "output_format",
                "escalation_keywords", "close_phrases",
                "max_history_turns", "max_kb_chunks"):
        if k in d:
            patch[k] = d[k]
    kb.save_prompt(shop_id, **patch)
    return jsonify({"ok": True})


@app.route("/api/prompt", methods=["DELETE"])
def api_delete_shop_prompt():
    shop_id = request.args.get("shop_id")
    if not shop_id: return jsonify({"error": "shop_id required"}), 400
    kb.delete_shop_prompt(shop_id)
    return jsonify({"ok": True})


# ============== dry run ==============

@app.route("/api/dry_run", methods=["POST"])
def api_dry_run():
    """试运行:拼 prompt + 调当前 active AI provider,返回 reply。

    POST body:
      shop_id:    str
      user_msg:   str
      sample_history: [{role,content}]?  optional 假历史
      buyer_tags: [str]?
      pretend_intent: str?  # 不做意图分类时手动指定
    """
    d = request.get_json(force=True)
    shop_id = d.get("shop_id")
    user_msg = (d.get("user_msg") or "").strip()
    if not user_msg:
        return jsonify({"error": "user_msg 必填"}), 400

    # 1. prompt
    p = kb.get_prompt(shop_id)

    # 2. 知识(MVP 全塞 enabled 的)
    items = kb.list_items(shop_id, enabled_only=True)
    max_chunks = p.get("max_kb_chunks", 5)
    items_for_prompt = items[:max_chunks * 4]  # 留点余量,前端进一步排序

    # 3. compose
    composed = compose_prompt(p, shop_id, items_for_prompt,
                                history=d.get("sample_history", []),
                                buyer_tags=d.get("buyer_tags", []),
                                user_msg=user_msg)

    # 4. call AI
    if not ai_cfg:
        return jsonify({"composed": composed, "reply": None,
                         "error": "config 模块不可用"}), 500
    provider = ai_cfg.get_active_provider()
    if not provider:
        return jsonify({"composed": composed, "reply": None,
                         "error": "未设置 active provider(去吸附栏 ⚙ 设置 添加)"}), 400

    try:
        t0 = time.time()
        reply = call_openai_compat(provider, composed)
        dt = round(time.time() - t0, 2)
        return jsonify({
            "composed": composed,
            "reply": reply,
            "provider": {"name": provider.get("name"), "model": provider.get("model")},
            "latency_s": dt,
        })
    except Exception as e:
        return jsonify({"composed": composed, "reply": None,
                         "error": f"{type(e).__name__}: {e}"}), 500


def compose_prompt(prompt: dict, shop_id: str | None,
                     items: list[dict], history: list[dict],
                     buyer_tags: list[str], user_msg: str) -> list[dict]:
    """拼成 OpenAI chat completions 格式 messages list。"""
    persona = prompt.get("role_persona", "").replace("{{shop_name}}", shop_id or "本店")
    guard = "\n".join(f"- {r}" for r in prompt.get("guard_rules", []))
    output = prompt.get("output_format", "")

    sys_text = f"""{persona}

【硬规则(必须遵守)】
{guard}

【输出格式】
{output}"""

    # 知识块
    if items:
        kb_blocks = []
        for it in items:
            qa = it.get("question_aliases") or []
            scope_label = f"[{it.get('scope', '?')}]"
            intent_label = f"[{it.get('intent') or '通用'}]"
            kb_blocks.append(
                f"{scope_label}{intent_label} 问:{' / '.join(qa) if qa else '(无别名)'}\n"
                f"答:{it.get('answer', '')}"
            )
        kb_text = "\n\n".join(kb_blocks)
        sys_text += f"\n\n【店铺知识(优先按这些回答)】\n{kb_text}"

    if buyer_tags:
        sys_text += f"\n\n【买家画像】{', '.join(buyer_tags)}"

    messages = [{"role": "system", "content": sys_text}]
    for h in history:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": user_msg})
    return messages


def call_openai_compat(provider: dict, messages: list[dict],
                         max_tokens: int = 300) -> str:
    """打 OpenAI 兼容 /chat/completions。"""
    base = provider["base_url"].rstrip("/")
    url = f"{base}/chat/completions"
    payload = json.dumps({
        "model": provider["model"],
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.7,
        "stream": False,
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, method="POST",
        headers={
            "Authorization": f"Bearer {provider['api_key']}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        body = json.loads(r.read().decode("utf-8", errors="replace"))
    return (body.get("choices") or [{}])[0].get("message", {}).get("content", "")


# ============== 启动 ==============
#
# **关键**:Flask 的 app.run() 内部会注册 signal handler(SIGINT 等),而 Python 的
# signal.signal() 只能在主线程调用,所以 app.run() 在 thread 里会抛
# `ValueError: signal only works in main thread of the main interpreter` 静默失败,
# 浏览器看到空白页。
# 解法:直接用 werkzeug.make_server() 起服务,完全绕开 signal 注册。

from werkzeug.serving import make_server


class _ServerThread(threading.Thread):
    def __init__(self, host: str, port: int):
        super().__init__(daemon=True, name=f"qn-kb-server:{port}")
        self.host = host
        self.port = port
        # make_server 在主线程里建好(可能因端口占用抛 OSError),让上层 catch
        self.srv = make_server(host, port, app, threaded=True)

    def run(self):
        try:
            self.srv.serve_forever()
        except Exception as e:
            print(f"[kb_server] serve error: {e}", file=sys.stderr)

    def shutdown(self):
        try:
            self.srv.shutdown()
        except Exception:
            pass


_server: _ServerThread | None = None


def start_in_thread(host: str = "127.0.0.1", port: int = 7777,
                     auto_fallback_range: int = 20) -> str:
    """启动 server thread。已启动则返回现有 url。
       端口被占时自动 +1 +2 ... 找空闲(范围 auto_fallback_range 个)。"""
    global _server
    if _server and _server.is_alive():
        return f"http://{_server.host}:{_server.port}"

    last_err: Exception | None = None
    for try_port in range(port, port + max(1, auto_fallback_range)):
        try:
            srv = _ServerThread(host, try_port)
            srv.start()
            _server = srv
            print(f"[kb_server] running at http://{host}:{try_port}", file=sys.stderr)
            return f"http://{host}:{try_port}"
        except OSError as e:
            last_err = e
            continue
    raise last_err or RuntimeError("no port available")


def stop_server() -> None:
    global _server
    if _server:
        _server.shutdown()
        _server = None


def server_url() -> str | None:
    if _server and _server.is_alive():
        return f"http://{_server.host}:{_server.port}"
    return None


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=7777)
    args = ap.parse_args()
    # 独立运行时也用 make_server(no signal hack 也能 ctrl-C,因为我们是主线程)
    print(f"[kb_server] http://{args.host}:{args.port}")
    srv = make_server(args.host, args.port, app, threaded=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
