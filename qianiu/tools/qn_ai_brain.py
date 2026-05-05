"""AI 大脑 — 千牛入站 → AI 决策 → 出站 的 glue。

混合架构:
  - **KB / RAG / Prompt 编排** = FastGPT(用户在 FastGPT 网页里管,本模块不管)
  - **千牛业务上下文 + 出站执行** = 这里

调用 active AI provider(OpenAI 兼容)。如果 provider 是 FastGPT,FastGPT 自动用配
置的 prompt + 知识库;如果直连 DeepSeek/OpenAI,只有买家上下文 + 历史。

输入:shop, buyer, user_msg
输出:dict {reply, actions, sent, error?}
  - send=False 模式:不发千牛,只返回 draft(给 [🤖 AI 草稿] 用)
  - send=True 模式:解析 [ACTION:xxx] + 触发 send_text/invite_order/HUMAN

[ACTION:xxx] 协议(让 AI 在回复末尾加,我们解析执行):
  [ACTION:HUMAN]                            → 转人工(暂停 AI 不发文本)
  [ACTION:invite_order:item=1234,sku=月卡]   → 触发 mtop 邀请下单
  (默认无 ACTION = send_text 发文本)
"""
from __future__ import annotations

import base64
import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))

# 千牛图片本地存储根(HANDOFF 实证):msgImage/<hash 前 2 位>/<full hash>.<ext>
QN_MSGIMG_ROOT = Path(r"D:\AliWorkbenchData\NewAppData\msgImage")

# inbound 文本里的图片 marker pattern(qn_inbound_dom 解析存这种格式)
# 兼容: [image:hash] / [image:hash.jpg] / [图片] hash
_IMAGE_HASH_PATTERN = re.compile(r"\[image[:\s]+([0-9a-f]{16,})(?:\.\w+)?\]"
                                   r"|hash[=:]\s*([0-9a-f]{16,})", re.IGNORECASE)
# 视觉 provider 名(sidebar config 里的)
VISION_PROVIDER_NAME = "SF-Qwen3-VL(视觉)"

from qn_session import SessionStore

ACTION_RE = re.compile(r'\[ACTION:([A-Za-z_]+)(?::([^\]]+))?\]')


# ============== context ==============

def gather_context(shop: str, buyer: str, *, store: SessionStore,
                     max_history: int = 8, with_buyer_panel: bool = False) -> dict:
    """收集买家相关上下文。
       商品/SKU/FAQ 都交给 FastGPT 的 KB(RAG 检索),这里只管买家相关:
       - 历史对话(SessionStore)
       - session 状态(ai_paused / first_seen)
       - 当前买家 UIA 画像(可选)"""
    ctx: dict[str, Any] = {"shop": shop, "buyer": buyer}

    # 历史对话
    try:
        ctx["history"] = store.recent_turns(shop=shop, buyer=buyer, k=max_history)
    except Exception:
        ctx["history"] = []

    # session 状态
    try:
        ctx["session_state"] = store.session_state(shop=shop, buyer=buyer)
    except Exception:
        ctx["session_state"] = {}

    # 当前买家画像(可选,UIA 慢 ~500ms,用户主动触发时再开)
    if with_buyer_panel:
        try:
            from qn_buyer_panel import parse_buyer_panel_uia
            panel = parse_buyer_panel_uia()
            if panel and not panel.get("error"):
                ctx["buyer_panel"] = panel
        except Exception:
            pass

    return ctx


def build_messages(ctx: dict, user_msg: str, *, mode: str = "auto") -> list[dict]:
    """拼 OpenAI chat completions messages。
       system 段:业务上下文 + mode-specific 决策指令。
       FastGPT App 自己加基础人格 prompt + KB,这里只补会话上下文 + 模式指令。

       mode:
         - "auto"  : 不注入 ACTION 决策段(直发,免误触发 HUMAN)
         - "semi"  : 同上(后端不发,模型不需要知道决策)
         - "smart" : 注入完整决策段:SEND / DRAFT / HUMAN 三选一
         - "off"   : 不应进到这里(管线层就跳了)
    """
    sys_lines: list[str] = []
    sys_lines.append(f"# 当前会话")
    sys_lines.append(f"店铺: {ctx['shop']}")
    sys_lines.append(f"买家: {ctx['buyer']}")

    state = ctx.get("session_state") or {}
    if state.get("exists"):
        sys_lines.append(f"会话存在 · 距上次互动 {state.get('gap_seconds','?')}s")
    else:
        sys_lines.append("⭐ 首次接触(新买家)")

    panel = ctx.get("buyer_panel")
    if panel:
        sys_lines.append("")
        sys_lines.append("# 买家画像(右侧面板实时数据)")
        # 兼容两种来源:JS bridge(panelUpdate) + UIA(qn_buyer_panel)
        nick   = panel.get("buyer_nick") or ""
        vip    = panel.get("vip_level")  or ""
        credit = panel.get("credit_score")
        stars  = panel.get("credit_stars")
        good   = panel.get("good_rate")
        si     = panel.get("shop_identity") or {}
        ctype  = si.get("customer_type") if isinstance(si, dict) else ""
        if nick:   sys_lines.append(f"- 昵称: {nick}")
        if vip:    sys_lines.append(f"- 等级: {vip}")
        if credit is not None:
            tail = f"({stars}钻)" if stars else ""
            sys_lines.append(f"- 信用分: {credit} {tail}")
        if good:   sys_lines.append(f"- 好评率: {good}")
        if ctype:  sys_lines.append(f"- 客户标签: {ctype}")
        consume = panel.get("shop_consume") or []
        if consume:
            sys_lines.append(f"- 店铺消费: {' / '.join(consume)}")
        coup = panel.get("coupons")
        if coup is not None:
            sys_lines.append(f"- 已领优惠券: {coup}")
        remark = panel.get("remark") or ""
        if remark:
            sys_lines.append(f"- 商家备注: {remark}")
        # 足迹 — AI 主动接话的最大杠杆
        fp = panel.get("footprint") or []
        if fp:
            sys_lines.append("")
            sys_lines.append("## 当前正在浏览(足迹,买家最近看过的商品)")
            for f in fp[:6]:    # 最多 6 个,避免 prompt 膨胀
                iid = f.get("item_id") or "?"
                price = f.get("price") or ""
                when = f.get("when") or ""
                sys_lines.append(f"- item_id={iid}  {price}  ({when})")
            sys_lines.append("→ 如果买家咨询模糊(如\"这个怎么卖\"/\"还有吗\"),"
                              "优先以上面足迹商品为参考主动接话。")
        # 历史订单
        if not panel.get("orders_empty", True):
            orders = panel.get("orders") or []
            if orders:
                sys_lines.append(f"- 历史订单数: {len(orders)}(老买家,可主动问候)")

    if mode == "smart":
        sys_lines.append("")
        sys_lines.append(
            "# 智能决策协议(必读,你必须在每条回复末尾恰好带 1 个 ACTION 标签)\n"
            "你处于「智能模式」,根据本轮买家消息自己判断:\n"
            "- [ACTION:SEND]   → 直接发给买家。适用:简单问答/价格/上下班时间/商品介绍/普通图片识别/咨询导购\n"
            "- [ACTION:DRAFT]  → 不直接发,写到输入框等人工审。适用:涉及具体订单号/退款/换货/补差价/价格谈判/库存核实/承诺/特殊条款\n"
            "- [ACTION:HUMAN]  → 转人工并暂停 AI。适用 **且仅适用** 于:投诉/起诉/12315/差评/举报/法务/质量纠纷/敏感词\n"
            "硬规则:\n"
            "1. 每条回复末尾必须正好 1 个 ACTION,放在最后一行,前面文本是给买家的内容\n"
            "2. HUMAN 不要滥用 — 没有出现上面列的明确敏感词 / 投诉信号,绝对不能用 HUMAN\n"
            "3. 拿不准 → 用 DRAFT,而不是 HUMAN\n"
            "4. SEND 是默认档,简单咨询直接 SEND"
        )
    # auto / semi 不注入 ACTION 决策段

    messages: list[dict] = [{"role": "system", "content": "\n".join(sys_lines)}]

    # 历史(检测含图的也转 multipart,例如买家在前面对话里发过图)
    for t in ctx.get("history", []):
        role = t.get("role")
        content = (t.get("content") or "").strip()
        if role not in ("user", "assistant") or not content:
            continue
        raw_meta = t.get("raw_meta", "")
        imgs = _extract_images(content, raw_meta)
        if imgs and role == "user":
            text_part = _strip_image_markers(content) or "(发了一张图)"
            mm: list = [{"type": "text", "text": text_part}]
            for u in imgs:
                mm.append({"type": "image_url", "image_url": {"url": u}})
            messages.append({"role": role, "content": mm})
        else:
            messages.append({"role": role, "content": content})

    # 当前 user_msg 多模态:网络图 / 本地 hash / [图片]+media_path
    user_raw_meta = ctx.get("_user_msg_raw_meta", "")
    img_parts = _extract_images(user_msg or "", user_raw_meta)
    if img_parts:
        text_part = _strip_image_markers(user_msg or "")
        if not text_part:
            text_part = "(买家发了一张图片,请识别图片内容后回复)"
        mm_content: list = [{"type": "text", "text": text_part}]
        for part in img_parts:
            mm_content.append({"type": "image_url", "image_url": {"url": part}})
        messages.append({"role": "user", "content": mm_content})
    else:
        messages.append({"role": "user", "content": user_msg})
    return messages


# ============== 图片解析 ==============

_IMG_URL_RE      = re.compile(r'\[图片\](https?://\S+)')
_IMG_HASH_RE     = re.compile(r'\[image[:\s]*([0-9a-f]{16,})(?:\.\w+)?\]', re.IGNORECASE)
_IMPIC_RE        = re.compile(r'pic:impicture\|([0-9a-f]{16,})', re.IGNORECASE)
# 入站 image 消息:content="[图片]",raw_meta 含 media_path=...
_MEDIA_PATH_RE   = re.compile(r'media_path=([^\s]+(?:\.\w+)?)', re.IGNORECASE)
_IMAGE_PLACEHOLDER_RE = re.compile(r'\[图片\]|\[picture\]|图片消息')


def _hash_to_local_path(hash_str: str) -> Path | None:
    """`abcdef123...` → `D:\\AliWorkbenchData\\NewAppData\\msgImage\\ab\\abcdef123...<ext>`"""
    if not QN_MSGIMG_ROOT.exists() or len(hash_str) < 4:
        return None
    sub = QN_MSGIMG_ROOT / hash_str[:2]
    if not sub.exists():
        return None
    # 文件名 = hash + 任意扩展(.jpg / .png / .gif)
    for f in sub.iterdir():
        if f.is_file() and f.stem.lower() == hash_str.lower():
            return f
    return None


def _local_to_data_url(path: Path, *, max_kb: int = 1024) -> str | None:
    """读本地图 → base64 data URL。
       对齐 Anthropic/Claude 视觉推荐:长边 ≤ 1568px,JPEG q=85,上限 ~1MB。
       原图已合规(尺寸+体积都 OK)不二次压缩,直接发原 bytes。"""
    try:
        data = path.read_bytes()
        ext = path.suffix.lower().lstrip(".") or "jpeg"
        mime = {"jpg": "jpeg"}.get(ext, ext)
        try:
            from io import BytesIO
            from PIL import Image
            im = Image.open(BytesIO(data))
            oversize_dim   = max(im.size) > 1568
            oversize_bytes = len(data) > 800 * 1024
            if oversize_dim or oversize_bytes:
                if im.mode != "RGB":
                    im = im.convert("RGB")
                if oversize_dim:
                    im.thumbnail((1568, 1568))
                # q=85 起,只在仍超 max_kb 时才降一档
                for q in (85, 75, 65, 55):
                    buf = BytesIO()
                    im.save(buf, format="JPEG", quality=q, optimize=True)
                    if buf.tell() <= max_kb * 1024:
                        data = buf.getvalue()
                        mime = "jpeg"
                        break
                else:
                    data = buf.getvalue()
                    mime = "jpeg"
        except ImportError:
            pass    # 没 PIL 就硬塞原图
        except Exception:
            pass
        return f"data:image/{mime};base64,{base64.b64encode(data).decode()}"
    except Exception:
        return None


def _extract_images(text: str, raw_meta: str = "") -> list[str]:
    """从消息文本+raw_meta 里抽所有图片引用,返回 vision API 用的 url 列表。
       网络图直接 URL,本地 hash/路径转 data: URL。"""
    out: list[str] = []
    text = text or ""
    raw_meta = raw_meta or ""
    # 1. 网络图(bridge 注入格式 [图片]https://...)
    for u in _IMG_URL_RE.findall(text):
        out.append(u)
    # 2. [image:hash] 格式
    for h in _IMG_HASH_RE.findall(text):
        p = _hash_to_local_path(h)
        if p:
            durl = _local_to_data_url(p)
            if durl: out.append(durl)
    # 3. pic:impicture|hash 格式
    for h in _IMPIC_RE.findall(text):
        p = _hash_to_local_path(h)
        if p:
            durl = _local_to_data_url(p)
            if durl: out.append(durl)
    # 4. 入站消息:content="[图片]" + raw_meta="...media_path=D:\..."
    if not out and raw_meta:
        for path_str in _MEDIA_PATH_RE.findall(raw_meta):
            p = Path(path_str)
            if p.exists():
                durl = _local_to_data_url(p)
                if durl: out.append(durl)
    return out


def _strip_image_markers(text: str) -> str:
    """去掉所有图片 marker,只留纯文字部分。"""
    t = _IMG_URL_RE.sub('', text)
    t = _IMG_HASH_RE.sub('', t)
    t = _IMPIC_RE.sub('', t)
    t = _IMAGE_PLACEHOLDER_RE.sub('', t)
    return t.strip()


def _messages_have_images(messages: list[dict]) -> bool:
    """检测 messages 里有没有 multipart content 且含 image_url。"""
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            for part in c:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    return True
    return False


# ============== AI call ==============

def call_active_provider(messages: list[dict], *, shop: str | None = None,
                            max_tokens: int = 400,
                            temperature: float = 0.7, timeout: int = 60) -> str:
    """调 AI provider(OpenAI 兼容)。
    所有路(含图)都走主 provider(FastGPT App)— 主 App 已用 vision 模型 + KB,
    一条路同时享 RAG 知识库 + 视觉识图。"""
    try:
        from qn_sidebar_qt import config as cfg
    except Exception as e:
        raise RuntimeError(f"sidebar config 不可用: {e}")
    p = (cfg.get_active_provider_for_shop(shop) if shop
          else cfg.get_active_provider())
    if not p:
        raise RuntimeError("没有可用 AI provider,先去 ⚙ 设置 → AI Provider 添加 + 绑定本店")
    has_image = _messages_have_images(messages)
    if has_image:
        print(f"[ai_brain] 含图 → 用 {p.get('name')}(vision via App workflow)",
                file=sys.stderr)

    base = p["base_url"].rstrip("/")
    url = f"{base}/chat/completions"
    payload = {
        "model": p.get("model") or "gpt-4o-mini",
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={
            "Authorization": f"Bearer {p['api_key']}",
            "Content-Type": "application/json",
            # 加 UA 绕过 Cloudflare WAF 默认 bot 拦截(urllib 默认 UA 被 challenge)
            "User-Agent": "qn-sidebar/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        resp = json.loads(r.read().decode("utf-8", errors="replace"))
    return (resp.get("choices") or [{}])[0].get("message", {}).get("content", "")


# ============== action parsing ==============

def parse_actions(reply: str) -> tuple[str, list[dict]]:
    """从 AI 回复里抽 [ACTION:xxx] 标记。返回 (clean_text, actions[])。"""
    actions = []
    for m in ACTION_RE.finditer(reply):
        action = m.group(1).lower()
        params_str = (m.group(2) or "").strip()
        params: dict[str, str] = {}
        for kv in params_str.split(","):
            kv = kv.strip()
            if "=" in kv:
                k, v = kv.split("=", 1)
                params[k.strip()] = v.strip()
        actions.append({"action": action, "params": params})
    cleaned = ACTION_RE.sub("", reply).strip()
    return cleaned, actions


# ============== 主入口 ==============

def respond(shop: str, buyer: str, user_msg: str, *,
              store: SessionStore | None = None, send: bool = True,
              max_tokens: int = 400, with_buyer_panel: bool = False,
              skip_switch: bool = False,
              user_msg_raw_meta: str = "",
              mode: str = "auto",
              inbound_ts: int | None = None,
              buyer_panel: dict | None = None) -> dict:
    """生成 AI 回复并按 mode 分流出站。
    mode:
      - "auto"  : send=True 时,AI 回复直接 send_text(原行为)
      - "semi"  : 强制 send=False — 回复返还,管线层用 write_to_input 写到输入框
      - "smart" : 注入决策段,AI 自带 [ACTION:SEND/DRAFT/HUMAN];
                  SEND→send_text,DRAFT→write_to_input,HUMAN→pause_ai
      - "off"   : 不该到这里(管线层应已跳过)

    skip_switch=True 调用方保证 ChatView 已切到 target buyer,
    send_text/write_to_input 内不再做冗余 ensure_chat_with(省 ~2s)。
    user_msg_raw_meta:user_msg 关联的 raw_meta(用来从 media_path= 解出本地图片路径,
    入站 [图片] 消息必传 — 否则 ai_brain 看不到图片)。"""
    if store is None:
        store = SessionStore("data/qn_sessions.db")

    # 检查是否已暂停 AI
    state = store.session_state(shop=shop, buyer=buyer)
    if state.get("ai_paused"):
        return {"reply": None, "actions": [], "sent": False,
                "error": "该买家已暂停 AI(在 detail 页点 [▶ 恢复 AI])"}

    # gather + call(打 trace 看具体耗时)
    import time as _t
    try:
        _t0 = _t.time()
        ctx = gather_context(shop, buyer, store=store,
                                with_buyer_panel=with_buyer_panel)
        ctx["_user_msg_raw_meta"] = user_msg_raw_meta or ""
        # JS bridge 推过来的实时面板优先级最高,覆盖 UIA 抓到的
        if buyer_panel:
            ctx["buyer_panel"] = buyer_panel
        _t_gather = _t.time() - _t0
        messages = build_messages(ctx, user_msg, mode=mode)
        _t1 = _t.time()
        raw = call_active_provider(messages, shop=shop, max_tokens=max_tokens)
        _t_llm = _t.time() - _t1
        print(f"[respond:{buyer}] mode={mode} gather={_t_gather:.2f}s "
               f"LLM={_t_llm:.2f}s reply_len={len(raw)}",
               file=sys.stderr, flush=True)
    except Exception as e:
        return {"reply": None, "actions": [], "sent": False,
                "error": f"{type(e).__name__}: {e}"}

    cleaned, actions = parse_actions(raw)

    # send=False:只返 draft(供 UI [🤖 AI 草稿] 或半自动管线层处理)
    if not send:
        return {"reply": cleaned, "raw_reply": raw,
                "actions": actions, "sent": False, "messages": messages,
                "mode": mode}

    # ===== 抢答闸:LLM 生成期间(5-10s)如果人工/bridge 已经先回了买家,
    #       AI 这次回复直接丢弃,避免双发让买家懵 =====
    if inbound_ts is not None:
        try:
            if store.has_replied_after(shop=shop, buyer=buyer, since_ts=inbound_ts):
                print(f"[respond:{buyer}] 抢答闸命中:已有人在 AI 生成期间回过 → 跳过发送",
                       file=sys.stderr, flush=True)
                return {"reply": cleaned, "actions": actions, "sent": False,
                        "mode": mode, "skipped": "human_first",
                        "note": "人工抢先回过 → AI 本轮跳过发送"}
        except Exception as e:
            print(f"[respond:{buyer}] 抢答闸查询失败,放行: {e}", file=sys.stderr)

    # send=True 但 mode=semi:管线层应该传 send=False;若误传 send=True,这里降级返 draft
    if mode == "semi":
        return {"reply": cleaned, "raw_reply": raw, "actions": actions,
                "sent": False, "messages": messages, "mode": mode,
                "note": "semi 模式:回复请由管线层 write_to_input 写到输入框"}

    # 决策动作:智能模式优先
    notes = []

    # HUMAN — 转人工不发文本。
    # 架构:HUMAN 规则只在 smart 模式由 sidebar 在 build_messages 注入,
    #       FastGPT systemPrompt 已不含 HUMAN 规则(用户后台删了)。
    # 所以 auto/semi 模式 AI 不应产生 [ACTION:HUMAN];即便意外产生(模型 hallucinate),
    # 也只在 smart 模式响应,其他模式忽略 → cleaned 文本继续走正常发送。
    if mode == "smart" and any(a["action"] == "human" for a in actions):
        store.pause_ai(shop, buyer, paused=True)
        return {"reply": cleaned, "actions": actions, "sent": False,
                "mode": mode, "note": "已转人工,该买家 AI 暂停"}

    # DRAFT(智能模式)— 写到输入框,不发
    if mode == "smart" and any(a["action"] == "draft" for a in actions):
        sent_ok = False
        try:
            from qn_outbound_uia import write_to_input
            ok = bool(write_to_input(buyer, cleaned, skip_switch=skip_switch))
        except Exception as e:
            return {"reply": cleaned, "actions": actions, "sent": False,
                    "mode": mode, "error": f"write_to_input: {type(e).__name__}: {e}"}
        return {"reply": cleaned, "actions": actions, "sent": False,
                "mode": mode,
                "note": "AI 标 DRAFT → 已写入千牛输入框,等人工审" if ok
                       else "DRAFT 写入输入框失败"}

    # SEND(智能默认)/ auto 模式 — 真发
    sent_ok = False
    err = None
    if cleaned:
        try:
            from qn_outbound_uia import send_text
            _t2 = _t.time()
            sent_ok = bool(send_text(buyer, cleaned, skip_switch=skip_switch))
            _t_send = _t.time() - _t2
            print(f"[respond:{buyer}] send_text={_t_send:.2f}s ok={sent_ok}",
                   file=sys.stderr, flush=True)
            if sent_ok:
                store.record_outbound(shop=shop, buyer=buyer, text=cleaned,
                                       ai_decision=f"ai_brain_{mode}")
        except Exception as e:
            err = f"send_text: {type(e).__name__}: {e}"

    # 副作用 actions
    for a in actions:
        if a["action"] == "invite_order":
            iid = a["params"].get("item")
            sku = a["params"].get("sku")
            if not iid:
                notes.append("invite_order 缺 item")
                continue
            try:
                from qn_mtop import invite_order_smart
                r = invite_order_smart(buyer=buyer, item_id=int(iid),
                                          sku_keyword=sku or None,
                                          quantity=1, remark="AI 推荐")
                ret = (r.get("ret") or [""])[0] if isinstance(r, dict) else str(r)
                if "SUCCESS" in ret:
                    notes.append(f"invite_order: {ret}")
                    store.record_outbound(shop=shop, buyer=buyer,
                                           text=f"[invite_order] item={iid} sku={sku}",
                                           ai_decision="ai_brain_invite")
                else:
                    notes.append(f"invite_order failed: {ret}")
            except Exception as e:
                notes.append(f"invite_order err: {type(e).__name__}: {e}")
        elif a["action"] in ("human", "send", "draft"):
            pass   # 决策类已在前面处理
        else:
            notes.append(f"unknown action: {a['action']}")

    return {"reply": cleaned, "actions": actions, "sent": sent_ok,
            "mode": mode, "error": err, "notes": notes}


# ============== CLI smoke ==============

if __name__ == "__main__":
    import argparse
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--shop", required=True)
    ap.add_argument("--buyer", required=True)
    ap.add_argument("--msg", required=True, help="模拟买家发的消息")
    ap.add_argument("--send", action="store_true", help="真发千牛(默认 draft only)")
    ap.add_argument("--with-panel", action="store_true",
                     help="抓 buyer_panel(慢,要千牛在前台)")
    args = ap.parse_args()

    r = respond(args.shop, args.buyer, args.msg,
                  send=args.send, with_buyer_panel=args.with_panel)
    print(json.dumps(r, ensure_ascii=False, indent=2))
