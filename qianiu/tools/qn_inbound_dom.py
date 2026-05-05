"""千牛入站 DOM-based 解析(2026-04-30 决定性突破后的新版)。

原理:lires-webui 的 web 聊天客户端,Chromium 把 web a11y tree 暴露给 UIA,
其中 ChatExtendView 的 TreeItemControl 节点的 Name 字段直接含完整 HTML
(每条消息的 div + data-messageid + data-clientid + data-targetid 等),
并且 video/image 的 src URL 也通过 LegacyIAccessible.Description 暴露。

提取字段(每条消息):
    msg_id       4090985815452.PNM      # 消息精确 ID
    client_id    7455456191750079052    # 客户端 ID(下载文件时用)
    direction    in / out               # 由 imui-msg-l (left, buyer) / imui-msg-r (right, us) 决定
    target_id    397197458              # buyer internal-id(我们之前缺的!)
    target_type  3                      # 单聊
    sender_id    (从 data-sender 解析)  # 发送方 internal-id
    msg_type     text/image/video/file/invite_order
    text         消息正文(若有)
    file_name    "打开文本提取【兑换码】.txt"
    file_size    "571.0B"
    media_url    https://...mp4 / .png(若 src 暴露)
    msg_image_hash  3cccb63d...(若是图片,hash 等于 msgImage 文件名)

比旧 parse_messages 强 3 个维度:
    - 直接拿 buyer internal-id(消除 buyer_map 手动录入)
    - 直接拿 video/image URL(下载方便)
    - 直接拿 messageId + clientId(精确寻址)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import uiautomation as auto

sys.path.insert(0, str(Path(__file__).parent))


# ---------- patterns ----------

# 顶层消息 div Name 形如 "<div class="J_msg imui-msg imui-msg-l aria-3" id="4088321444774.PNM" ..."
RE_MSG_TOP = re.compile(
    r'class=[^"]*?"[^"]*J_msg[^"]*imui-msg-(?P<dir>[lr])[^"]*'
    r'.*?id=[^"]*?"(?P<msgid>\d+\.PNM)"'
    r'.*?data-messageid=[^"]*?"(?P<msgid2>\d+\.PNM)"'
    r'.*?data-clientid=[^"]*?"(?P<clientid>\d+)"'
    r'.*?data-targettype=[^"]*?"(?P<ttype>\d+)"'
    r'.*?data-targetid=[^"]*?"(?P<tid>\d+)"',
    re.DOTALL,
)

# data-sender / data-senderid 可能在更深位置
RE_SENDER = re.compile(r'data-sender(?:id)?=[^"]*?"(\d+)"', re.IGNORECASE)

# video src / img src
RE_VIDEO_URL = re.compile(r'<video[^>]+src=[^"]*?"([^"]+)"', re.IGNORECASE)
RE_IMG_URL = re.compile(r'<img[^>]+src=[^"]*?"([^"]+)"', re.IGNORECASE)

# 文件卡片
RE_FILE_NAME = re.compile(r'class=[^"]*?"file-name[^"]*"[^>]*title=[^"]*?"([^"]+)"', re.IGNORECASE)
RE_FILE_SIZE = re.compile(r'class=[^"]*?"file-size[^"]*"[^>]*>\s*([^<\s]+)', re.IGNORECASE)
RE_FILE_SUFFIX = re.compile(r'class=[^"]*?"file-suffix[^"]*"[^>]*>\s*(\w+)', re.IGNORECASE)

# msgImage hash(文件名 = MD5)
RE_HASH = re.compile(r'\b([0-9a-f]{32})\b', re.IGNORECASE)


def _decode_zwsp(s: str) -> str:
    """剥掉 ChromeAccessibility 暴露 HTML 时混入的 zero-width 字符(​等)。"""
    return re.sub(r'[​‌‍﻿]', '', s or '')


def find_chatview():
    for w in auto.GetRootControl().GetChildren():
        try:
            if w.ClassName == "ChatView":
                return w
        except Exception:
            pass
    return None


def _get_legacy(c, attr: str) -> str:
    try:
        lp = c.GetLegacyIAccessiblePattern()
        if not lp:
            return ""
        if attr == "Description":
            return lp.Description or ""
        if attr == "Value":
            return lp.Value or ""
        if attr == "Help":
            return lp.Help or ""
    except Exception:
        pass
    return ""


def _walk_for_messages(root, max_depth: int = 60):
    """递归 walk,产生 (depth, ControlTypeName, Name, LegacyValue, LegacyDesc) tuples."""
    out = []

    def rec(c, d=0):
        if d > max_depth:
            return
        try:
            nm = _decode_zwsp(c.Name or "")
            ct = c.ControlTypeName
            lv = _decode_zwsp(_get_legacy(c, "Value"))
            ld = _decode_zwsp(_get_legacy(c, "Description"))
            out.append((d, ct, nm, lv, ld))
        except Exception:
            pass
        try:
            for ch in c.GetChildren():
                rec(ch, d + 1)
        except Exception:
            pass

    rec(root)
    return out


def parse_messages_dom(cv=None) -> list[dict]:
    """从 ChatView UIA 树解析所有消息。按 msg_id 去重 + 取最深的 children scope。"""
    cv = cv or find_chatview()
    if not cv:
        return []
    flat = _walk_for_messages(cv)

    # 第 1 遍:找出所有 msg_id 出现的位置(可能多处),记录每条消息的所有节点 index
    msg_positions: dict[str, list[int]] = {}
    msg_meta: dict[str, dict] = {}
    for i, (d, ct, nm, lv, ld) in enumerate(flat):
        m = RE_MSG_TOP.search(nm)
        if not m:
            continue
        mid = m.group("msgid")
        if mid not in msg_meta:
            msg_meta[mid] = {
                "msg_id": mid,
                "client_id": m.group("clientid"),
                "target_id": m.group("tid"),
                "target_type": m.group("ttype"),
                "direction": "out" if m.group("dir") == "r" else "in",
            }
        msg_positions.setdefault(mid, []).append((i, d))

    # 第 2 遍:按 msgid 输出顺序(用最早出现的 index 排序),每条消息取**最深 entry 的 children**作内容
    ordered_mids = sorted(msg_positions.keys(), key=lambda m: msg_positions[m][0][0])

    msgs: list[dict] = []
    for mid in ordered_mids:
        msg = dict(msg_meta[mid])
        # 取该 msgid 出现位置中 **depth 最浅** 的(TreeItemControl 顶层),
        # 然后扫它的整个 subtree(到下一个 anchor 为止)
        positions = sorted(msg_positions[mid], key=lambda x: x[1])
        anchor_i, anchor_d = positions[0]

        # 收集 anchor 之后 depth > anchor_d 的节点(直到 depth <= anchor_d)
        kids: list[tuple] = []
        for j in range(anchor_i + 1, len(flat)):
            jd, jct, jnm, jlv, jld = flat[j]
            if jd <= anchor_d:
                break
            kids.append((jd, jct, jnm, jlv, jld))

        # Chromium a11y 把 HTML 拆成 1 字符一个 TextControl,空格本身也是节点。
        # 直接 concat(空格 token 自己提供空格),近似还原原始 HTML。
        all_kid_text_raw = "".join((jnm or "") for _, _, jnm, _, _ in kids)
        # LegacyValue/Desc 通常一段就是完整 HTML / URL,单独 join
        all_kid_legacy = " ".join(
            ((jlv or "") + " " + (jld or "")) for _, _, _, jlv, jld in kids
        )
        all_kid_text = all_kid_text_raw + " " + all_kid_legacy

        # video URL:LegacyDesc 优先(完整 URL,无截断)
        video_url = None
        for _, jct, jnm, jlv, jld in kids:
            if jct == "HyperlinkControl" and jld and ("cloudvideocdn" in jld or "msg_video" in jld):
                video_url = jld; break
        if not video_url and ("cloudvideocdn" in all_kid_text or "msg_video" in all_kid_text):
            mv = re.search(r'https?://[^\s"<>]+(?:\.mp4|msg_video)[^\s"<>]*', all_kid_text)
            if mv: video_url = mv.group(0)

        # image URL
        image_url = None
        mi = RE_IMG_URL.search(all_kid_text)
        if mi:
            image_url = mi.group(1)
        elif "alicdn" in all_kid_text:
            mi2 = re.search(r'https?://[^\s"<>]*alicdn[^\s"<>]+', all_kid_text)
            if mi2: image_url = mi2.group(0)

        # msgImage hash(32 位 hex)
        img_hash = None
        for source in (image_url or "", all_kid_text):
            mh = RE_HASH.search(source)
            if mh:
                img_hash = mh.group(1).lower(); break

        # 文件
        file_name = None
        file_size = None
        file_suffix = None
        # 在 EditControl 的 LegacyValue 里找含完整 file-msg HTML 的 text(那是 TXT 文件那种)
        for _, jct, jnm, jlv, jld in kids:
            for txt in (jlv, jld, jnm):
                if not txt or "file-msg" not in txt:
                    continue
                if not file_name:
                    mf = RE_FILE_NAME.search(txt)
                    if mf: file_name = mf.group(1)
                if not file_size:
                    msz = RE_FILE_SIZE.search(txt)
                    if msz: file_size = msz.group(1)
                if not file_suffix:
                    msf = RE_FILE_SUFFIX.search(txt)
                    if msf: file_suffix = msf.group(1)
        # 也看看是不是只有"file-name + 标题"(更深 GroupControl 把 file-name 单独挂出来)
        if not file_name:
            # 找 GroupControl Name 形如 ".xlsx/.txt/.pdf/.mp3/..." 这种文件名
            for _, jct, jnm, _, _ in kids:
                if jct == "GroupControl" and jnm and re.search(r'\.(?:xlsx?|docx?|pdf|pptx?|zip|rar|txt|mp3|wav|m4a)$', jnm, re.IGNORECASE):
                    file_name = jnm; break

        # sender
        m_sender = RE_SENDER.search(all_kid_text)
        if m_sender:
            msg["sender_id"] = m_sender.group(1)

        # 文本提取:从 EditControl LegacyValue 里挖纯文本,或从 .msg-content-body Name 里挖
        text = None
        # bubble msg 文本通常在 EditControl 或最深 GroupControl Name(去掉 HTML 标签)
        for _, jct, jnm, jlv, _ in kids:
            cand = None
            if jct == "EditControl" and jlv and "<" not in jlv[:20]:
                cand = jlv
            elif jct == "GroupControl" and jnm and "<" not in jnm[:5] and not jnm.startswith("div#") and not jnm.startswith("msg_"):
                # 排除 "div#..." (节点选择器)、"msg_..."(messageid)
                if not jnm.endswith(".PNM") and len(jnm) > 0 and len(jnm) < 500:
                    cand = jnm
            if cand and cand.strip() and cand not in ("div", "span", "p"):
                text = cand.strip()
                break

        # 决定 msg_type
        if video_url:
            msg["msg_type"] = "video"
            msg["media_url"] = video_url
        elif image_url:
            msg["msg_type"] = "image"
            msg["media_url"] = image_url
            if img_hash: msg["image_hash"] = img_hash
        elif file_name:
            msg["msg_type"] = "file"
            msg["file_name"] = file_name
            if file_size: msg["file_size"] = file_size
            if file_suffix: msg["file_suffix"] = file_suffix
        elif text:
            msg["msg_type"] = "text"
            msg["text"] = text
        else:
            msg["msg_type"] = "unknown"

        msgs.append(msg)

    return msgs


# ---------- CLI ----------

if __name__ == "__main__":
    import json
    sys.stdout.reconfigure(encoding="utf-8")
    msgs = parse_messages_dom()
    print(f"=== 抽取到 {len(msgs)} 条消息 ===\n")
    for i, m in enumerate(msgs):
        # 简洁单行输出
        d = m.get("direction", "?")
        t = m.get("msg_type", "?")
        tid = m.get("target_id", "?")
        mid = m.get("msg_id", "")[:18]
        extra = ""
        if t == "text":
            extra = f"  text={(m.get('text') or '')[:40]!r}"
        elif t == "video":
            extra = f"  url={(m.get('media_url') or '')[:80]}..."
        elif t == "image":
            h = m.get("image_hash") or ""
            extra = f"  hash={h[:12]}  url={(m.get('media_url') or '')[:60]}"
        elif t == "file":
            extra = f"  name={m.get('file_name')!r}  size={m.get('file_size')}"
        print(f"  [{i+1:2}] {d:3} type={t:7} target={tid:>13}  msgid={mid}{extra}")

    print("\n=== 完整 JSON dump(前 3 条)===")
    print(json.dumps(msgs[:3], ensure_ascii=False, indent=2))
