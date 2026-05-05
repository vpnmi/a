"""千牛 mtop 接口客户端 —— Python 直发 mtop 请求,绕过 webview/JS 注入。

Sign 算法(2026-04-30 实证):
    sign = MD5(_m_h5_tk_token + "&" + t + "&" + appKey + "&" + data_json)
    其中 _m_h5_tk_token 是 Cookie 里 _m_h5_tk 的下划线前半;
    data_json 必须跟前端发出的字符串完全一致(key 顺序 + separators 都要对)。

Cookie 来源:
    千牛 CEF SQLite: %LOCALAPPDATA%\\QianniuTemp\\<uid>\\Network\\Cookies
    Chromium 80+ 用 AES-GCM(v10/v11) 加密 cookie value,key 在 Local State 里 DPAPI 加密保存。

依赖:pywin32(已装),cryptography(若无可走 fallback 用 ctypes BCrypt)。
"""
from __future__ import annotations

import base64
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

APP_KEY    = "12574478"
TTID       = "11320@taobao_pc_9.97.00N"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/117.0.0.0 Qianniu/9.97.00N Safari/537.36"
REFERER    = "https://market.m.taobao.com/"

QIANNIU_TEMP = Path.home() / "AppData" / "Local" / "QianniuTemp"


# ---------- Chromium cookie 解密 ----------

def _get_chromium_master_key(local_state_path: Path) -> bytes:
    """从 Local State JSON 读出 DPAPI 加密的 AES key,解密返回 32 字节 master key。"""
    import win32crypt  # pywin32
    data = json.loads(local_state_path.read_text(encoding="utf-8"))
    enc = base64.b64decode(data["os_crypt"]["encrypted_key"])
    if enc.startswith(b"DPAPI"):
        enc = enc[5:]
    _, plain = win32crypt.CryptUnprotectData(enc, None, None, None, 0)
    return plain


def _aes_gcm_decrypt(master_key: bytes, blob: bytes) -> bytes:
    """v10/v11 prefix + 12B nonce + ciphertext + 16B tag"""
    nonce = blob[3:15]
    body  = blob[15:]
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM(master_key).decrypt(nonce, body, None)
    except ImportError:
        # fallback: ctypes BCrypt(略,先要求 cryptography)
        raise RuntimeError("需要 pip install cryptography")


def _decrypt_cookie_value(enc: bytes, master_key: bytes) -> str:
    if not enc:
        return ""
    if enc[:3] in (b"v10", b"v11"):
        return _aes_gcm_decrypt(master_key, enc).decode("utf-8", "replace")
    # Old format(Chromium <80):整个 blob 是 DPAPI 加密的 cookie value
    import win32crypt
    return win32crypt.CryptUnprotectData(enc, None, None, None, 0)[1].decode("utf-8", "replace")


def _find_active_account_dir() -> Path:
    """选 Cookies mtime 最新的账号目录(当前活跃账号)。"""
    candidates = []
    for cookies in QIANNIU_TEMP.glob("*/Network/Cookies"):
        if cookies.is_file():
            candidates.append((cookies.stat().st_mtime, cookies.parent.parent))
    if not candidates:
        raise FileNotFoundError(f"No CEF Cookies under {QIANNIU_TEMP}")
    candidates.sort(reverse=True)
    return candidates[0][1]


def load_qianniu_cookies(host_filter: str = "taobao.com") -> dict[str, str]:
    """从千牛 CEF SQLite 读 .taobao.com 的所有 cookies,解密 encrypted_value。"""
    account_dir = _find_active_account_dir()
    db_src = account_dir / "Network" / "Cookies"
    # Local State 一般在 account_dir 上一级或同级,先尝试常见位置
    ls_candidates = [
        account_dir / "Local State",
        account_dir.parent / "Local State",
        QIANNIU_TEMP / "Local State",
    ]
    ls_path = next((p for p in ls_candidates if p.is_file()), None)
    if ls_path is None:
        # 全盘搜
        for p in QIANNIU_TEMP.rglob("Local State"):
            ls_path = p
            break
    if ls_path is None:
        raise FileNotFoundError("Local State JSON not found")

    master_key = _get_chromium_master_key(ls_path)

    # 复制 DB 避开锁
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        shutil.copy2(db_src, tmp.name)
        tmp_db = Path(tmp.name)
    try:
        conn = sqlite3.connect(tmp_db)
        cur = conn.cursor()
        cur.execute(
            "SELECT host_key, name, value, encrypted_value FROM cookies WHERE host_key LIKE ?",
            (f"%{host_filter}%",),
        )
        cookies: dict[str, str] = {}
        for host, name, value, enc in cur.fetchall():
            if value:
                cookies[name] = value
            elif enc:
                try:
                    cookies[name] = _decrypt_cookie_value(enc, master_key)
                except Exception as e:
                    print(f"[!] decrypt {name} failed: {e}", file=sys.stderr)
        conn.close()
        return cookies
    finally:
        tmp_db.unlink(missing_ok=True)


# ---------- mtop 客户端 ----------

class MtopClient:
    def __init__(self, cookies: dict[str, str]):
        self.cookies = cookies

    @property
    def h5_tk_token(self) -> str:
        full = self.cookies.get("_m_h5_tk", "")
        return full.split("_")[0] if "_" in full else full

    def _sign(self, t: str, data_json: str) -> str:
        return hashlib.md5(f"{self.h5_tk_token}&{t}&{APP_KEY}&{data_json}".encode()).hexdigest()

    def _cookie_header(self) -> str:
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items())

    def _build_url(self, api: str, version: str, t: str, sign: str, data_json: str | None = None) -> str:
        params = {
            "jsv": "2.6.1", "appKey": APP_KEY, "t": t, "sign": sign,
            "api": api, "v": version, "ttid": TTID,
            "type": "originaljson", "dataType": "json",
        }
        if data_json is not None:  # GET 把 data 放 query
            params["data"] = data_json
        return f"https://h5api.m.taobao.com/h5/{api}/{version}/?" + urllib.parse.urlencode(params)

    def call(self, api: str, data: dict, *, version: str = "1.0", method: str = "GET") -> dict:
        """fire mtop 请求。GET:data 在 query;POST:data 在 form body(`data=<json>`)。"""
        if not self.h5_tk_token:
            raise RuntimeError("Cookie _m_h5_tk 缺失,无法签名")
        t = str(int(time.time() * 1000))
        data_json = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        sign = self._sign(t, data_json)
        if method.upper() == "POST":
            url = self._build_url(api, version, t, sign, data_json=None)
            body = urllib.parse.urlencode({"data": data_json}).encode()
            req = urllib.request.Request(url, data=body, method="POST")
            req.add_header("Content-type", "application/x-www-form-urlencoded")
            req.add_header("Origin", "https://market.m.taobao.com")
        else:
            url = self._build_url(api, version, t, sign, data_json=data_json)
            req = urllib.request.Request(url, method="GET")
        req.add_header("Cookie", self._cookie_header())
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Referer", REFERER)
        req.add_header("Accept", "application/json, text/plain, */*")
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read())


# ---------- 邀请下单 高层 API ----------

def query_items(buyer_id: str, *, keyword: str = "", page: int = 1, page_size: int = 8,
                in_activity: bool = False, client: MtopClient | None = None) -> dict:
    """商品列表(/搜索)。在 panel 打开时千牛会先 fire 这个拿候选商品。"""
    c = client or MtopClient(load_qianniu_cookies())
    return c.call(
        "mtop.alibaba.fulfillment.csr.item.query",
        {
            "buyerId": buyer_id,
            "pageSize": page_size,
            "pageIndex": page,
            "keyWord": keyword,
            "inActivity": in_activity,
            "source": "KEFU",
        },
    )


def check_item(item_id: int, *, client: MtopClient | None = None) -> dict:
    """商品校验(添加到已选时)。返回该商品是否有 SKU、能否被邀请下单。"""
    c = client or MtopClient(load_qianniu_cookies())
    return c.call(
        "mtop.alibaba.fulfillment.csr.item.check",
        {"itemId": item_id},
    )


def search_items_with_skus(*, keyword: str = "", page: int = 1, page_size: int = 8,
                            sort_key: str = "sold", desc: bool = True,
                            client: MtopClient | None = None) -> list[dict]:
    """列店铺商品 + 完整 SKU 列表(主接口,用于 AI 动态选品)。
       sort_key: 'sold'(销量) | 'price'(价格) | 默认按销量降序
       返回 list[dict],每个含 itemId / title / price / pic / skus[{skuId, price, propsName, quantity}]。"""
    c = client or MtopClient(load_qianniu_cookies())
    r = c.call(
        "mtop.taobao.qianniu.cs.item.recommend.item.search",
        {
            "pageSize": page_size, "pageNo": page,
            "keyWord": keyword, "sortKey": sort_key, "desc": desc,
            "type": 0, "queryGift": False, "isExcludeSkuStatus": True,
        },
        method="POST",
    )
    if r.get("ret") and "SUCCESS" in r["ret"][0]:
        return r.get("data", {}).get("data", []) or []
    return []


def find_sku(item: dict, *, sku_keyword: str | None = None,
             sku_id: int | None = None) -> dict | None:
    """在 item.skus 里挑一个 SKU。
       sku_id 优先(精确匹配);
       sku_keyword 在 propsName 里子串匹配('月卡'/'季卡'/'七天'/'Pro 1 天体验' 等);
       两个都 None → 返回最低价 SKU。"""
    skus = item.get("skus", []) or []
    if not skus:
        return None
    if sku_id is not None:
        return next((s for s in skus if str(s.get("skuId")) == str(sku_id)), None)
    if sku_keyword:
        for s in skus:
            if sku_keyword in (s.get("propsName") or ""):
                return s
        return None
    return min(skus, key=lambda s: float(s.get("price") or 1e9))


def invite_order_smart(buyer: str, item_id: int,
                       *, sku_keyword: str | None = None, sku_id: int | None = None,
                       quantity: int = 1, remark: str = "",
                       client: MtopClient | None = None) -> dict:
    """一站式邀请下单:搜索目标商品 → 智能选 SKU → fire invite_order。
       buyer:可以是 tb-id(自动查 qn_buyer_map 转 internal-id)或 internal-id(纯数字直接用)
       sku_keyword='月卡' / '季卡' / '七天' 等,AI 用关键字描述选 SKU 比硬编码 sku_id 友好。
       两个 sku 参数都不传 → 默认最低价 SKU。"""
    # buyer 解析:纯数字 → 当作 internal-id;否则当 tb-id 查 buyer_map
    if str(buyer).isdigit() and len(str(buyer)) >= 11:
        internal_id = str(buyer)
    else:
        try:
            from qn_buyer_map import get as _get_buyer
        except ImportError:
            import sys as _sys
            _sys.path.insert(0, str(Path(__file__).parent))
            from qn_buyer_map import get as _get_buyer
        internal_id = _get_buyer(str(buyer))
        if not internal_id:
            raise ValueError(
                f"buyer_map 里找不到 tb-id={buyer!r} 的 internal-id。\n"
                f"请先录入:python tools/qn_buyer_map.py add {buyer} <internal_id> --nick <昵称>\n"
                f"(internal_id 从 Fiddler 抓包里 invite.order.send 的 encryptId 字段拿)"
            )

    c = client or MtopClient(load_qianniu_cookies())
    item = None
    for pg in range(1, 6):
        items = search_items_with_skus(page=pg, page_size=20, client=c)
        if not items:
            break
        item = next((i for i in items if int(i.get("itemId", 0)) == int(item_id)), None)
        if item:
            break
    if not item:
        raise ValueError(f"店铺商品列表里找不到 item_id={item_id}(可能下架/不在店内)")

    sku = find_sku(item, sku_keyword=sku_keyword, sku_id=sku_id)
    if not sku:
        avail = [(s.get("skuId"), s.get("propsName"), s.get("price")) for s in item.get("skus", [])]
        raise ValueError(f"找不到匹配 SKU keyword={sku_keyword!r} sku_id={sku_id!r}.\n可选 SKU: {avail}")

    print(f"[invite] buyer={buyer}({internal_id})  itemId={item_id}  "
          f"skuId={sku['skuId']} ¥{sku['price']} {sku.get('propsName','').split(':')[-1][:25]}  qty={quantity}")
    return invite_order(internal_id, int(item_id), int(sku["skuId"]),
                        quantity=quantity, remark=remark, client=c)


def mark_conversation_read(buyer_internal_id: str, *, target_type: int = 3,
                            client: MtopClient | None = None) -> dict:
    """标记会话已读(消除千牛侧未读红点)。
       2026-04-30 状态:**API 名/payload 待 reverse**。
       从 imsdk:log 抓到内部 SDK 调用名:`im.singlemsg.SetConversationRead`,
       但具体 mtop URL + payload 需要在 Fiddler 录制时**点千牛 chat 列表里一个有未读红点的买家**,
       捕获那一刻的 mtop 请求。一旦拿到 cURL,把下面 API 名 + payload 替换即可。

       理论 payload(基于 invite.order.send 命名约定推测):
           {"encryptId": <buyer_internal_id>, "encrypType": "internal", "targetType": 3}

       用途:AI brain 回复后调一次,UI 上"红点"消失,人工接手不会重复处理。
    """
    raise NotImplementedError(
        "等用户 Fiddler 抓 SetConversationRead 的 cURL,reverse 完整 API name + payload。\n"
        "操作:F12 + Fiddler 同时开 → 千牛对话列表点一个有红点的 buyer → 看 SetConversationRead 那条 mtop 请求"
    )


def invite_order(buyer_internal_id: str, item_id: int, sku_id: int,
                 *, quantity: int = 1, remark: str = "",
                 client: MtopClient | None = None) -> dict:
    """提交邀请下单(2026-04-30 reverse 完成,Fiddler 抓包实证)。
       buyer_internal_id: 不是 tb-id,是通过 item.query 拿到的 internal ID(如乔峰=2217037013544)
       item_id: 商品 ID
       sku_id: SKU ID(必填,不能为 None)
       quantity: 数量
       remark: 邀请下单消息附带的备注文本
       注意 encrypType 拼写(阿里 typo,严格保留)
    """
    c = client or MtopClient(load_qianniu_cookies())
    # itemProps 是双重序列化的 JSON 字符串数组 — 阿里这条接口的特殊设计
    item_props_str = json.dumps(
        [{"itemId": item_id, "skuId": sku_id, "quantity": quantity, "context": {"remark": remark}}],
        ensure_ascii=False, separators=(",", ":"),
    )
    return c.call(
        "mtop.taobao.qianniu.airisland.invite.order.send",
        {
            "encryptId": buyer_internal_id,
            "bizDomain": "taobao",
            "encrypType": "internal",  # ★ 拼写是 encrypType 不是 encryptType
            "itemProps": item_props_str,
        },
        version="2.0",
        method="POST",
    )


# ---------- Cookie fallback:从抓包/curl 文本解析 ----------

def parse_cookies_from_http_text(text: str) -> dict[str, str]:
    """多种来源解析 Cookie dict:
       - HTTP request raw(SAZ / cURL,有 'Cookie: ...' header 行)
       - 裸 cookie 值(`name1=v1; name2=v2; ...` 整段直接粘)
       - cURL 命令(`curl ... -H "Cookie: ..."`)"""
    def _split(s: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for chunk in s.split(";"):
            if "=" in chunk:
                k, _, v = chunk.strip().partition("=")
                if k: out[k] = v
        return out

    # 路径 1:有 'Cookie:' header 行
    for line in text.splitlines():
        idx = line.lower().find("cookie:")
        if idx < 0:
            continue
        cookie_str = line[idx + 7:].strip().rstrip("^").rstrip('"').rstrip()
        out = _split(cookie_str)
        if out:
            return out

    # 路径 2:整段当裸 cookie 值。多行合一行
    flat = " ".join(text.split())
    if "=" in flat and ";" in flat:
        out = _split(flat)
        if out:
            return out

    return {}


def load_cookies_from_file(path: str) -> dict[str, str]:
    """从 cURL.txt 或 SAZ raw 文件载 cookies。"""
    return parse_cookies_from_http_text(Path(path).read_text(encoding="utf-8", errors="replace"))


# ---------- CLI smoke test ----------

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true", help="跑一次 query_items + check_item 验证整个链路")
    ap.add_argument("--buyer", default="2217037013544", help="测试买家 ID(乔峰=2217037013544)")
    ap.add_argument("--item", type=int, default=1046055555911, help="测试商品 ID")
    args = ap.parse_args()

    if args.smoke:
        print("[1] 加载千牛 cookies...")
        ck = load_qianniu_cookies()
        print(f"    拿到 {len(ck)} 个 cookies,_m_h5_tk={ck.get('_m_h5_tk', '')[:30]}...")
        client = MtopClient(ck)
        print("[2] query_items(乔峰, inActivity=true)...")
        r1 = query_items(args.buyer, in_activity=True, client=client)
        print(f"    ret={json.dumps(r1, ensure_ascii=False)[:300]}")
        print(f"[3] check_item({args.item})...")
        r2 = check_item(args.item, client=client)
        print(f"    ret={json.dumps(r2, ensure_ascii=False)[:300]}")
