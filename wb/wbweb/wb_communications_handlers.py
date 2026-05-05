# -*- coding: utf-8 -*-
"""Wildberries 客户沟通模块(Questions/Feedbacks/Chats/Templates)HTTP 处理器。

全部通过 feedbacks-api.wildberries.ru 代理转发,前端调 /api/wb/comm/* 即可。
所有写操作都需要 seller_sid 定位 token(Feedbacks/Questions/Chats 类别)。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request


FEEDBACKS_API_BASE = "https://feedbacks-api.wildberries.ru"


def _bearer_or_apikey(token: str) -> str:
    t = (token or "").strip()
    return f"Bearer {t}" if t.startswith("eyJ") else f"ApiKey {t}"


def _wb_request(method: str, path: str, token: str, *, query: dict | None = None,
                body: dict | None = None, timeout: float = 30.0):
    """调用 feedbacks-api.wildberries.ru,返回 (http_code, json_obj_or_text)。"""
    url = FEEDBACKS_API_BASE + path
    if query:
        parts = []
        for k, v in query.items():
            if v is None or v == "":
                continue
            if isinstance(v, bool):
                parts.append(f"{k}={'true' if v else 'false'}")
            else:
                parts.append(f"{k}={urllib.parse.quote(str(v), safe='')}")
        if parts:
            url += "?" + "&".join(parts)
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": _bearer_or_apikey(token),
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        from wb_api import _https_urlopen
        with _https_urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            code = resp.getcode()
            try:
                return code, json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                return code, {"_raw": raw[:2000]}
    except urllib.error.HTTPError as e:
        try:
            body_text = e.read().decode("utf-8", errors="replace")
        except Exception:
            body_text = ""
        try:
            return e.code, json.loads(body_text) if body_text.strip() else {"error": f"HTTP {e.code}"}
        except json.JSONDecodeError:
            return e.code, {"error": f"HTTP {e.code}", "detail": body_text[:800]}
    except Exception as e:
        return 502, {"error": str(e)}


def _need_token(handler, seller_sid: str):
    code, err, token = handler._resolve_user_shop_token(seller_sid)
    if code:
        handler._send_json({"ok": False, "error": err}, code)
        return None
    return token


def _require_login(handler):
    if not handler._ensure_login():
        return False
    return True


def _read_json(handler):
    p = handler._read_json_body()
    if not isinstance(p, dict):
        handler._send_json({"ok": False, "error": "请求体须为 JSON 对象"}, 400)
        return None
    return p


# ============================================================
#                          Feedbacks 评价
# ============================================================

def handle_feedbacks_new_count(handler, parsed):
    """GET /api/wb/comm/new-counts?seller_sid= - 未读问答/评价徽标。"""
    if not _require_login(handler):
        return
    sid = (urllib.parse.parse_qs(parsed.query or "").get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request("GET", "/api/v1/new-feedbacks-questions", token)
    _send_ok_or_upstream(handler, code, data)


def handle_feedbacks_count_unanswered(handler, parsed):
    """GET /api/wb/comm/feedbacks/count-unanswered?seller_sid="""
    if not _require_login(handler):
        return
    sid = (urllib.parse.parse_qs(parsed.query or "").get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request("GET", "/api/v1/feedbacks/count-unanswered", token)
    _send_ok_or_upstream(handler, code, data)


def handle_feedbacks_list(handler, parsed):
    """GET /api/wb/comm/feedbacks/list?seller_sid=&isAnswered=&nmId=&take=&skip=&order=&dateFrom=&dateTo="""
    if not _require_login(handler):
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "isAnswered": (qs.get("isAnswered") or [None])[0],
        "nmId": (qs.get("nmId") or [None])[0],
        "take": (qs.get("take") or ["30"])[0],
        "skip": (qs.get("skip") or ["0"])[0],
        "order": (qs.get("order") or ["dateDesc"])[0],
        "dateFrom": (qs.get("dateFrom") or [None])[0],
        "dateTo": (qs.get("dateTo") or [None])[0],
    }
    path = "/api/v1/feedbacks/archive" if (qs.get("archive") or [""])[0] == "1" else "/api/v1/feedbacks"
    code, data = _wb_request("GET", path, token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_feedback_detail(handler, parsed):
    """GET /api/wb/comm/feedback?seller_sid=&id="""
    if not _require_login(handler):
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0]
    fid = (qs.get("id") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request("GET", "/api/v1/feedback", token, query={"id": fid})
    _send_ok_or_upstream(handler, code, data)


def handle_feedback_answer(handler):
    """POST /api/wb/comm/feedbacks/answer  body: {seller_sid, id, text}"""
    if not _require_login(handler):
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {"id": str(p.get("id") or ""), "text": str(p.get("text") or "")}
    if not body["id"] or not body["text"].strip():
        handler._send_json({"ok": False, "error": "缺少 id 或 text"}, 400)
        return
    code, data = _wb_request("POST", "/api/v1/feedbacks/answer", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_feedback_answer_edit(handler):
    """POST /api/wb/comm/feedbacks/answer-edit  body: {seller_sid, id, text}  (底层 PATCH)"""
    if not _require_login(handler):
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {"id": str(p.get("id") or ""), "text": str(p.get("text") or "")}
    if not body["id"] or not body["text"].strip():
        handler._send_json({"ok": False, "error": "缺少 id 或 text"}, 400)
        return
    code, data = _wb_request("PATCH", "/api/v1/feedbacks/answer", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_feedback_complaint(handler):
    """POST /api/wb/comm/feedbacks/complaint  body: {seller_sid, id, supplierComplaintReason?, supplierProductValuations?}"""
    if not _require_login(handler):
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {"id": str(p.get("id") or "")}
    if "supplierComplaintReason" in p:
        body["supplierComplaintReason"] = p.get("supplierComplaintReason")
    if "supplierProductValuations" in p:
        body["supplierProductValuations"] = p.get("supplierProductValuations")
    code, data = _wb_request("POST", "/api/v1/feedbacks/actions", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_feedback_supplier_valuations(handler, parsed):
    """GET /api/wb/comm/supplier-valuations?seller_sid= - 投诉理由 / 商品评价维度字典。"""
    if not _require_login(handler):
        return
    sid = (urllib.parse.parse_qs(parsed.query or "").get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request("GET", "/api/v1/supplier-valuations", token)
    _send_ok_or_upstream(handler, code, data)


# ============================================================
#                          Questions 问答
# ============================================================

def handle_questions_count_unanswered(handler, parsed):
    if not _require_login(handler):
        return
    sid = (urllib.parse.parse_qs(parsed.query or "").get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request("GET", "/api/v1/questions/count-unanswered", token)
    _send_ok_or_upstream(handler, code, data)


def handle_questions_list(handler, parsed):
    if not _require_login(handler):
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "isAnswered": (qs.get("isAnswered") or [None])[0],
        "nmId": (qs.get("nmId") or [None])[0],
        "take": (qs.get("take") or ["30"])[0],
        "skip": (qs.get("skip") or ["0"])[0],
        "order": (qs.get("order") or ["dateDesc"])[0],
        "dateFrom": (qs.get("dateFrom") or [None])[0],
        "dateTo": (qs.get("dateTo") or [None])[0],
    }
    code, data = _wb_request("GET", "/api/v1/questions", token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_question_detail(handler, parsed):
    if not _require_login(handler):
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0]
    qid = (qs.get("id") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request("GET", "/api/v1/question", token, query={"id": qid})
    _send_ok_or_upstream(handler, code, data)


def handle_question_patch(handler):
    """POST /api/wb/comm/questions/patch  body: {seller_sid, id, wasViewed?, answer?, state?}
    - 标记已读:{wasViewed: true}
    - 回复:{answer: {text: "..."}, state: "wbRu"}
    - 拒绝:{state: "none"} 或 {reject: {...}}
    """
    if not _require_login(handler):
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {"id": str(p.get("id") or "")}
    if not body["id"]:
        handler._send_json({"ok": False, "error": "缺少 id"}, 400)
        return
    for key in ("wasViewed", "answer", "state", "reject"):
        if key in p:
            body[key] = p[key]
    code, data = _wb_request("PATCH", "/api/v1/questions", token, body=body)
    _send_ok_or_upstream(handler, code, data)


# ============================================================
#                          Chats 聊天
# ============================================================

def handle_chats_list(handler, parsed):
    if not _require_login(handler):
        return
    sid = (urllib.parse.parse_qs(parsed.query or "").get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    code, data = _wb_request("GET", "/api/v1/seller/chats", token)
    _send_ok_or_upstream(handler, code, data)


def handle_chats_events(handler, parsed):
    """GET /api/wb/comm/chats/events?seller_sid=&next= - 增量事件(游标 Unix ms)"""
    if not _require_login(handler):
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0]
    nxt = (qs.get("next") or [None])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    q = {"next": nxt} if nxt else {}
    code, data = _wb_request("GET", "/api/v1/seller/events", token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_chats_message(handler):
    """POST /api/wb/comm/chats/message  body: {seller_sid, replySign, message}"""
    if not _require_login(handler):
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {
        "replySign": str(p.get("replySign") or ""),
        "message": str(p.get("message") or ""),
    }
    if not body["replySign"] or not body["message"].strip():
        handler._send_json({"ok": False, "error": "缺少 replySign 或 message"}, 400)
        return
    code, data = _wb_request("POST", "/api/v1/seller/message", token, body=body)
    _send_ok_or_upstream(handler, code, data)


# ============================================================
#                          Templates 回复模板
# ============================================================

def handle_templates_list(handler, parsed):
    """GET /api/wb/comm/templates?seller_sid=&templateType=1|2"""
    if not _require_login(handler):
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    tt = (qs.get("templateType") or ["2"])[0]
    code, data = _wb_request("GET", "/api/v1/templates", token, query={"templateType": tt})
    _send_ok_or_upstream(handler, code, data)


def handle_templates_create(handler):
    """POST /api/wb/comm/templates/create  body: {seller_sid, templateType, name, text}"""
    if not _require_login(handler):
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {
        "templateType": int(p.get("templateType") or 2),
        "name": str(p.get("name") or "").strip(),
        "text": str(p.get("text") or "").strip(),
    }
    if not body["name"] or not body["text"]:
        handler._send_json({"ok": False, "error": "缺少 name 或 text"}, 400)
        return
    code, data = _wb_request("POST", "/api/v1/templates", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_templates_update(handler):
    if not _require_login(handler):
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {
        "id": int(p.get("id") or 0),
        "name": str(p.get("name") or "").strip(),
        "text": str(p.get("text") or "").strip(),
    }
    code, data = _wb_request("PATCH", "/api/v1/templates", token, body=body)
    _send_ok_or_upstream(handler, code, data)


def handle_templates_delete(handler):
    if not _require_login(handler):
        return
    p = _read_json(handler)
    if p is None:
        return
    token = _need_token(handler, p.get("seller_sid") or "")
    if not token:
        return
    body = {"id": int(p.get("id") or 0)}
    code, data = _wb_request("DELETE", "/api/v1/templates", token, body=body)
    _send_ok_or_upstream(handler, code, data)


# ============================================================
#                          Reports 导出
# ============================================================

def handle_questions_report(handler, parsed):
    if not _require_login(handler):
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "dateFrom": (qs.get("dateFrom") or [None])[0],
        "dateTo": (qs.get("dateTo") or [None])[0],
        "isAnswered": (qs.get("isAnswered") or [None])[0],
    }
    code, data = _wb_request("GET", "/api/v1/questions/report", token, query=q)
    _send_ok_or_upstream(handler, code, data)


def handle_feedbacks_report(handler, parsed):
    if not _require_login(handler):
        return
    qs = urllib.parse.parse_qs(parsed.query or "")
    sid = (qs.get("seller_sid") or [""])[0]
    token = _need_token(handler, sid)
    if not token:
        return
    q = {
        "dateFrom": (qs.get("dateFrom") or [None])[0],
        "dateTo": (qs.get("dateTo") or [None])[0],
        "isAnswered": (qs.get("isAnswered") or [None])[0],
    }
    code, data = _wb_request("GET", "/api/v1/feedbacks/report", token, query=q)
    _send_ok_or_upstream(handler, code, data)


# ============================================================
#                          工具
# ============================================================

def _send_ok_or_upstream(handler, code: int, data):
    """WB 返回 200/201 视为成功,其它转发 HTTP code 和错误详情到前端。"""
    if 200 <= code < 300:
        if isinstance(data, dict):
            handler._send_json({"ok": True, "data": data})
        else:
            handler._send_json({"ok": True, "data": {"raw": data}})
    else:
        payload = {"ok": False, "error": f"WB HTTP {code}"}
        if isinstance(data, dict):
            if data.get("error"):
                payload["error"] = data["error"]
            payload["detail"] = data
        else:
            payload["detail"] = str(data)[:1000]
        handler._send_json(payload, 200)  # 前端按 ok=false 处理,HTTP 200 避免被 auth-guard 误判
