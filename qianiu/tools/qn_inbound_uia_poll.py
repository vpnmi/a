"""
Qianniu inbound — UIA chat panel poller (production version).

Reads messages from the ChatView UIA tree.  Empirically Qianniu 9.97 uses 5
different header formats depending on context (active vs background chat,
buyer vs shop-AI sender, directional notation):

    A  "<ts><nick>"               2026-4-28 22:53:41tb423108116229:乔峰
    B  "<nick><ts>"               tb0548803202026-4-29 18:32:40
    C  "<ts><shop_ai_name>"       2026-4-20 13:41:57AI省钱助手
    D  "<from> --> <to><ts>"      tb9642709316 --> AI省钱助手2026-4-20 13:44:35
    E  "<from> --> <to>"          tb9642709316 --> tb423108116229:服务...   (no ts; ignored)

Each parsed message is classified by direction (in/out/system/unknown) and
message type (text/image/recall/system/product_card/unknown), then deduped
via a stable hash key persisted in SQLite.

Frida-free, AlibabaProtect-safe.
"""

from __future__ import annotations

import hashlib
import os
import queue
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import uiautomation as auto

sys.path.insert(0, str(Path(__file__).parent))
from qn_session import SessionStore
try:
    from qn_chat_images import ChatImageCache  # 媒体消息本地图片关联(可选)
except Exception:
    ChatImageCache = None

POLL_MS = 500
DEFAULT_DB = "data/qn_sessions.db"

# ---------- header pattern bank ----------

TS_PAT = r"\d{4}-\d{1,2}-\d{1,2} \d{1,2}:\d{2}:\d{2}"
# 买家 nick 模式:tb 数字、cntaobao*、cntalk*,可选 :汉字昵称
BUYER_NICK_PAT = r"(?:tb\d+|cntaobao\w+|cntalk\w+)(?::[^\s\-]+)?"
# 店铺侧名(包括 AI 助手 / 操作员账号),允许中文 + 字母数字
SHOP_NICK_PAT = r"[A-Za-z0-9一-鿿_]+"
# 通用 sender(buyer or shop)
ANY_NICK_PAT = rf"(?:{BUYER_NICK_PAT}|{SHOP_NICK_PAT})"

HEADER_RE_A = re.compile(rf"^({TS_PAT})({BUYER_NICK_PAT})$")
HEADER_RE_B = re.compile(rf"^({BUYER_NICK_PAT})({TS_PAT})$")
HEADER_RE_C = re.compile(rf"^({TS_PAT})([^0-9\s].*?)$")  # ts + 任意非空非数字开头
HEADER_RE_D = re.compile(rf"^(.+?) --> (.+?)({TS_PAT})$")  # X --> Y + ts
# E: 纯中文昵称(无 tb/cntaobao 前缀,无 -->)+ ts。如"定义新局势2026-5-1 07:13:15"
# 千牛 9.97 接待中心给中文昵称买家的对话,header 走这个格式。
HEADER_RE_E = re.compile(rf"^([^\d\s][^\s]{{0,30}}?)({TS_PAT})$")

# 判定一个 nick 是不是 buyer 形态(决定方向)
BUYER_NICK_TEST = re.compile(rf"^(?:tb\d+|cntaobao|cntalk)")

# 兼容 import 别名
HEADER_RE = HEADER_RE_A
NICK_RE = re.compile(rf"^{BUYER_NICK_PAT}$")

# ---------- 跳过 / 系统消息识别 ----------

SKIP_TEXTS = {"菜单", "已读", "撤回", "发货", "已发送"}
SYSTEM_INDICATORS = (
    "淘宝官方预警", "即将超时", "超30分钟", "影响人工响应率",
    "系统消息", "订单状态", "买家已付款", "买家已确认收货",
    "退款申请", "退款成功", "申请退款",
    "系统提醒", "客户端版本",
)
RECALL_INDICATORS = ("撤回了一条消息", "撤回该消息", "你撤回了")
IMAGE_PLACEHOLDERS = ("[图片]", "[picture]", "图片消息")
PRODUCT_CARD_INDICATORS = ("商品详情页",)
VOICE_INDICATORS = ("[语音]", "[voice]")
VIDEO_INDICATORS = ("[视频]", "[video]")
FILE_INDICATORS = ("[文件]", "[file]")


def parse_header(text: str) -> tuple[str, str] | None:
    """返回 (ts_str, sender_raw)。sender_raw 可能含 ' --> '。"""
    if not text:
        return None
    m = HEADER_RE_A.match(text)
    if m:
        return (m.group(1), m.group(2))
    m = HEADER_RE_B.match(text)
    if m:
        return (m.group(2), m.group(1))
    # Format D 必须在 C / E 之前判定(D 也含 ts,且 sender 含 -->)
    m = HEADER_RE_D.match(text)
    if m:
        return (m.group(3), f"{m.group(1)} --> {m.group(2)}")
    # Format E: 纯中文/字符昵称 + ts(没 -->,也不是 tb/cntaobao 前缀)
    m = HEADER_RE_E.match(text)
    if m:
        sender = m.group(1).strip()
        if sender and not sender.startswith("已") and len(sender) <= 30:
            return (m.group(2), sender)
    # Format C 兜底:任何 ts + 非空 sender
    m = HEADER_RE_C.match(text)
    if m:
        sender = m.group(2).strip()
        if sender and len(sender) <= 60 and not sender.startswith("已"):
            return (m.group(1), sender)
    return None


def extract_from_side(sender_raw: str) -> str:
    """从 'X --> Y' 抽出 X(发送方);否则原样返回。"""
    if " --> " in sender_raw:
        return sender_raw.split(" --> ", 1)[0].strip()
    return sender_raw.strip()


def is_buyer_nick(s: str) -> bool:
    """判断一个 sender 是不是买家(tb 开头/cntaobao 开头)"""
    return bool(BUYER_NICK_TEST.match(s))


# ---------- ChatView 发现 ----------

def find_chat_views():
    out = []
    try:
        for w in auto.GetRootControl().GetChildren():
            try:
                if w.ClassName == "ChatView" and w.Name:
                    out.append(w)
            except Exception:
                pass
    except Exception:
        pass
    return out


def walk(root, max_depth: int = 35, limit: int = 10000) -> list[tuple[int, str, str]]:
    out: list[tuple[int, str, str]] = []
    def rec(c, d):
        if d > max_depth or len(out) >= limit:
            return
        try:
            ct = c.ControlTypeName
            nm = c.Name
        except Exception:
            return
        nm = (nm or "").strip()
        out.append((d, ct, nm))
        try:
            children = c.GetChildren()
        except Exception:
            return
        for ch in children:
            rec(ch, d + 1)
    rec(root, 0)
    return out


# ---------- 消息分类 ----------

def classify_message(text: str) -> tuple[str, bool, bool]:
    """返回 (msg_type, is_system, is_recall)。"""
    t = text or ""
    for ind in RECALL_INDICATORS:
        if ind in t:
            return ("recall", False, True)
    for ind in SYSTEM_INDICATORS:
        if ind in t:
            return ("system", True, False)
    for ind in IMAGE_PLACEHOLDERS:
        if ind in t:
            return ("image", False, False)
    for ind in VOICE_INDICATORS:
        if ind in t:
            return ("voice", False, False)
    for ind in VIDEO_INDICATORS:
        if ind in t:
            return ("video", False, False)
    for ind in FILE_INDICATORS:
        if ind in t:
            return ("file", False, False)
    if t in PRODUCT_CARD_INDICATORS:
        return ("product_card", False, False)
    if not t.strip():
        return ("empty", False, False)
    return ("text", False, False)


# ---------- 消息提取(完整版,支持所有 header 格式)----------

def parse_messages(flat: list[tuple[int, str, str]]) -> list[dict]:
    """提取 (ts_str, sender_raw, from_side, text) 每条消息。"""
    n = len(flat)
    headers: list[tuple[int, str, str, str]] = []  # (index, ts, sender_raw, from_side)
    for i, (d, ct, nm) in enumerate(flat):
        if ct != "TextControl" or not nm:
            continue
        h = parse_header(nm)
        if not h:
            continue
        ts_str, sender_raw = h
        from_side = extract_from_side(sender_raw)
        # sender 太长(>60 字符)大概率是误识别
        if len(from_side) > 60:
            continue
        headers.append((i, ts_str, sender_raw, from_side))

    msgs: list[dict] = []
    for idx, (i, ts_str, sender_raw, from_side) in enumerate(headers):
        end = headers[idx + 1][0] if idx + 1 < len(headers) else n
        text = None
        for j in range(i + 1, end):
            dj, ctj, nj = flat[j]
            if not nj or ctj != "GroupControl":
                continue
            if nj in SKIP_TEXTS:
                continue
            # 跳过 sender 自身的回显 group(name 等于 from_side 或含 sender_raw)
            if nj == from_side or nj == sender_raw:
                continue
            # 跳过 X --> Y 这种方向标记 group
            if " --> " in nj and len(nj) < 100:
                continue
            text = nj
            break
        if text is None:
            continue
        msgs.append({
            "ts_str": ts_str,
            "sender_raw": sender_raw,
            "from_side": from_side,
            "text": text,
        })
    return msgs


# ---------- 标准化 + 方向识别 ----------

def normalize_buyer(sender_or_from: str) -> str:
    """tb423108116229:乔峰 → tb423108116229; cntaobao学位211 → 学位211"""
    s = sender_or_from.strip()
    if s.startswith("cntaobao"):
        s = s[len("cntaobao"):]
    if ":" in s:
        left, _ = s.split(":", 1)
        if left.startswith("tb") and any(c.isdigit() for c in left):
            return left
    return s


def detect_direction(from_side: str, my_senders: set[str]) -> str:
    """返回 'in' / 'out'。
    白名单优先:in my_senders → out。
    其它一律 in(包括中文昵称买家如"定义新局势"、tb 前缀买家、cntaobao 旧格式)。
    历史 bug:旧版 fallback="out" 让所有中文昵称买家被误判为店铺侧 → record_inbound 一次没调用。"""
    norm = normalize_buyer(from_side)
    if from_side in my_senders or norm in my_senders:
        return "out"
    return "in"


# ---------- 稳定去重 key ----------

def make_dedup_key(*, shop: str, buyer: str, ts_str: str, text: str, direction: str) -> str:
    h = hashlib.sha1()
    h.update(f"{shop}|{buyer}|{ts_str}|{direction}|{text}".encode("utf-8"))
    return h.hexdigest()[:16]


# ---------- Poller ----------

class ChatViewPoller:
    def __init__(
        self,
        out_queue: queue.Queue | None = None,
        db_path: str = DEFAULT_DB,
        default_shop: str = "学位211",
        my_senders: set[str] | None = None,
    ):
        self.out_queue = out_queue
        self.store = SessionStore(db_path)
        self.default_shop = default_shop
        # 默认 my_senders:店铺名 + 常见店铺 AI 助手名
        self.my_senders: set[str] = set(my_senders) if my_senders else set()
        self.my_senders.add(default_shop)
        for default_ai in ("AI省钱助手", "智能客服", "客服助手"):
            self.my_senders.add(default_ai)
        # 千牛 ChatView 里"我侧"消息常见标识(店铺一方说话时 from_side 显示这个)
        for self_tag in ("我", "Me", "me", "自己", "客服"):
            self.my_senders.add(self_tag)
        self._stop = threading.Event()
        self._seen: set[str] = set()  # dedup_keys we already emitted/recorded
        self._first_poll: dict[str, bool] = {}
        self._thread = None
        # 图片缓存关联(image 类型消息 → 本地 cache 文件路径)
        self._img_cache = None
        if ChatImageCache is not None:
            try:
                self._img_cache = ChatImageCache()
            except Exception as e:
                print(f"[uia-poll] ChatImageCache init failed: {e}", file=sys.stderr)

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="qn-uia-poll")
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        print("[uia-poll] watching for ChatView windows...")
        while not self._stop.is_set():
            try:
                self._poll_once()
            except Exception as e:
                print(f"[uia-poll] error: {e}")
            self._stop.wait(POLL_MS / 1000.0)

    def _poll_once(self):
        chats = find_chat_views()
        if not chats:
            return
        for win in chats:
            try:
                wid = win.Name or "unknown"
            except Exception:
                wid = "unknown"
            try:
                flat = walk(win, max_depth=35, limit=10000)
            except Exception as e:
                print(f"[uia-poll] walk failed for {wid}: {e}")
                continue
            msgs = parse_messages(flat)

            first_time = wid not in self._first_poll
            self._first_poll[wid] = True

            for m in msgs:
                self._handle(win_id=wid, msg=m, first_time=first_time)

    def _handle(self, win_id: str, msg: dict, first_time: bool):
        from_side = msg["from_side"]
        text = msg["text"]
        ts_str = msg["ts_str"]
        sender_raw = msg["sender_raw"]

        direction = detect_direction(from_side, self.my_senders)
        msg_type, is_system, is_recall = classify_message(text)

        # 系统消息一律不做业务路由(不进 SessionStore inbound,只打日志)
        if is_system:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] [system  ] {sender_raw[:30]} → {text[:80]}")
            return
        if is_recall:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] [recall  ] {sender_raw[:30]}")
            return

        buyer = normalize_buyer(from_side) if direction == "in" else normalize_buyer(self._counter_party(msg, direction))
        if not buyer or buyer == self.default_shop:
            return  # 没识别出买家

        dedup_key = make_dedup_key(
            shop=self.default_shop, buyer=buyer, ts_str=ts_str,
            text=text, direction=direction,
        )
        if dedup_key in self._seen:
            return
        self._seen.add(dedup_key)

        # 媒体消息(image/file/video):尝试关联本地 cache 文件 — 实时 + 历史路径都用
        media_path = None
        if msg_type in ("image", "video", "file") and self._img_cache:
            try:
                msg_unix_ts = int(time.mktime(time.strptime(ts_str, "%Y-%m-%d %H:%M:%S")))
                p = self._img_cache.find_for_message(msg_unix_ts, tolerance_before=5, tolerance_after=30)
                if p:
                    media_path = str(p)
            except Exception:
                pass

        if first_time:
            # 历史回填,不发 emit。带上 media_path 供 ai_brain 识图
            self._record_history(direction, buyer, text, ts_str, msg_type, sender_raw,
                                  media_path=media_path)
            return

        # 实时写库 + emit
        if direction == "in":
            extra = f" sender_raw={sender_raw}"
            if media_path:
                extra += f" media_path={media_path}"
            self.store.record_inbound(
                shop=self.default_shop, buyer=buyer, mid=dedup_key, text=text,
                raw_meta=f"source=uia_poll msg_type={msg_type}{extra}",
            )
            print(f"[{datetime.now().strftime('%H:%M:%S')}] [inbound ] buyer={buyer} type={msg_type} text={text[:80]}"
                  + (f"  media={media_path}" if media_path else ""))
            if self.out_queue is not None and msg_type in ("text", "product_card", "image", "video", "file"):
                try:
                    self.out_queue.put_nowait({
                        "shop": self.default_shop, "buyer": buyer, "mid": dedup_key,
                        "text": text, "ts_str": ts_str, "msg_type": msg_type,
                        "media_path": media_path,
                        "source": "uia_poll",
                    })
                except queue.Full:
                    pass
        elif direction == "out":
            self.store.record_outbound(
                shop=self.default_shop, buyer=buyer, text=text,
                ai_decision=f"manual_or_ai|type={msg_type}",
            )
            print(f"[{datetime.now().strftime('%H:%M:%S')}] [outbound] buyer={buyer} type={msg_type} text={text[:80]}")

    def _counter_party(self, msg: dict, direction: str) -> str:
        """对于 out 方向,from_side 是店铺,我们要的是 to_side。
           尝试从 sender_raw 里 ' --> ' 后面拿。"""
        sender_raw = msg["sender_raw"]
        if direction == "out" and " --> " in sender_raw:
            return sender_raw.split(" --> ", 1)[1].strip()
        # 没 -->,无法精确知道 buyer;返回 unknown 让上层过滤
        return "unknown"

    def _record_history(self, direction, buyer, text, ts_str, msg_type, sender_raw,
                          *, media_path: str | None = None):
        try:
            if direction == "in":
                meta = f"source=uia_poll_history msg_type={msg_type} sender_raw={sender_raw}"
                if media_path:
                    meta += f" media_path={media_path}"
                self.store.record_inbound(
                    shop=self.default_shop, buyer=buyer, mid=None, text=text,
                    raw_meta=meta,
                )
            elif direction == "out":
                self.store.record_outbound(
                    shop=self.default_shop, buyer=buyer, text=text,
                    ai_decision=f"history|type={msg_type}",
                )
        except Exception:
            pass


def _auto_detect_shop() -> str | None:
    """从千牛 title 自动解析卖家昵称(跟 qn_sidebar 同款)。"""
    try:
        import win32gui, win32process, psutil
        candidates = []
        def cb(hwnd, _):
            try:
                if not win32gui.IsWindowVisible(hwnd): return True
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                proc = psutil.Process(pid).name().lower()
                if "aliworkbench" not in proc and "qianniu" not in proc and "alirender" not in proc:
                    return True
                title = win32gui.GetWindowText(hwnd)
                if title and ":" in title:
                    candidates.append(title)
            except Exception: pass
            return True
        win32gui.EnumWindows(cb, None)
        pat = re.compile(r'(tb\d+):([^-]+?)-(?:千牛工作台|接待中心)')
        for title in candidates:
            m = pat.search(title)
            if m: return m.group(2).strip()
    except Exception: pass
    return None


if __name__ == "__main__":
    q = queue.Queue(maxsize=1024)
    # 优先 env override → 自动检测 → 默认 "学位211"
    default_shop = os.environ.get("QN_DEFAULT_SHOP") or _auto_detect_shop() or "学位211"
    my_senders_env = os.environ.get("QN_MY_SENDERS")
    my_senders = set(s.strip() for s in my_senders_env.split(",") if s.strip()) if my_senders_env else None

    print(f"[main] default_shop={default_shop}  DB={DEFAULT_DB}  poll={POLL_MS}ms")
    if my_senders:
        print(f"[main] my_senders override: {my_senders}")
    print("[main] press Ctrl-C to stop\n")

    p = ChatViewPoller(out_queue=q, default_shop=default_shop, my_senders=my_senders)
    p.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[main] stopping...")
        p.stop()
