"""千牛买家信息 + 订单 panel 解析。

千牛 ChatExtendView 加载 web 应用:
    https://market.m.taobao.com/app/crs-qn/Intelligent-customer-service/index.html

页面 DOM 完整暴露当前对话买家的:
  - 信用分 / 会员等级 / 店铺身份(新客/老客/粉丝)
  - 足迹商品(最近浏览)
  - 咨询宝贝(本次会话相关)
  - **近 3 个月订单 + 历史订单**(订单号、付款时间、SKU、状态、收货地址脱敏)

数据流:
  1. 千牛 chat 切换 buyer → ChatExtendView 重载 panel(URL 含 chatNick)
  2. UIA 抓 ChatExtendView webview a11y tree → 拿 HTML
  3. 本模块 parse_buyer_panel_html(html) → 结构化 dict

用途:
  - AI 客服感知买家身份(老客 vs 新客,信用分,会员)
  - **自动发货**(检测 status='待发货' + 提取 SKU → 取兑换码 → send_text)
"""
from __future__ import annotations

import re
from typing import Optional


def _strip_html(s: str) -> str:
    """去 HTML tag,返回纯文本,合并多余空白。"""
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def parse_buyer_panel_html(html: str) -> dict:
    """从客户信息 panel HTML 解析买家画像 + 订单列表。"""
    out = {
        "buyer_nick": None,
        "credit_score": None,
        "good_rate": None,
        "vip_level": None,
        "is_new_customer": None,
        "is_member": None,
        "is_fan": None,
        "footprint_items": [],
        "asking_count": 0,
        "orders": [],
    }

    # 买家昵称
    m = re.search(r'class=["\']MemberName--memberName[^"\']*["\']>([^<]+)<', html)
    if m: out["buyer_nick"] = m.group(1).strip()

    # 信用分(从 alt 文本)
    m = re.search(r'alt=["\']买家信用分(\d+)分["\']', html)
    if m: out["credit_score"] = int(m.group(1))

    # 好评率
    m = re.search(r'好评(\d+(?:\.\d+)?%)', html)
    if m: out["good_rate"] = m.group(1)

    # 会员等级(超级/资深/...vip)
    m = re.search(r'class=["\'][^"\']*VipLevel[^"\']*["\'][^>]*?aria-label=["\']([^"\']+)["\']', html)
    if m: out["vip_level"] = m.group(1)

    # 店铺身份
    out["is_member"] = "非会员" not in html or "MemberLevel--memberLevel" in html
    out["is_fan"] = "非粉丝" not in html
    out["is_new_customer"] = "新客" in html and "newCustomer" in html

    # 咨询宝贝数
    m = re.search(r'咨询宝贝\s*\((\d+)\)', html)
    if m: out["asking_count"] = int(m.group(1))

    # 足迹商品 — 提取每个 GoodsList--goods 块的 img + price
    for goods in re.finditer(
        r'class=["\']GoodsList--goods[^"\']*["\'].*?'
        r'<img\s+src=["\']([^"\']+)["\']'
        r'.*?GoodsList--price[^>]*>\s*¥\s*([\d.]+)',
        html, re.DOTALL,
    ):
        out["footprint_items"].append({
            "img_url": goods.group(1),
            "price": float(goods.group(2)),
        })

    # 订单 — split on OrderItem--orderItem 锚点(每个块到下一个锚点为止)
    parts = re.split(r'<div class=["\']OrderItem--orderItem[^"\']*["\']', html)
    for block in parts[1:]:  # 跳过第一段(锚点之前)
        order = _parse_order_block(block)
        if order.get("order_id"):
            out["orders"].append(order)

    return out


def _parse_order_block(block: str) -> dict:
    """单条订单 OrderItem--orderItem 块解析。"""
    o = {}
    # 订单号 + 状态
    m = re.search(r'data-order-id=["\'](\d+)["\']', block)
    if m: o["order_id"] = m.group(1)
    m = re.search(r'OrderHeader--statusTag[^>]*>\s*<span>([^<]+)</span>', block)
    if m: o["status"] = m.group(1).strip()

    # 时间 "下单 X 付款 Y"
    m = re.search(r'(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})下单[，,]\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})付款', block)
    if m:
        o["created_at"] = m.group(1)
        o["paid_at"] = m.group(2)

    # 总价 + 件数
    m = re.search(r'订单总价[：:].*?¥\s*([\d.]+).*?共(\d+)件.*?含邮费([\d.]+)', block, re.DOTALL)
    if m:
        o["total_price"] = float(m.group(1))
        o["item_count"] = int(m.group(2))
        o["shipping_fee"] = float(m.group(3))

    # 收货信息(脱敏)
    m = re.search(r'class=["\']ReceiveInfo[^"\']*["\'].*?<span>([^<]+)</span>', block, re.DOTALL)
    if m: o["shipping_addr_masked"] = _strip_html(m.group(1))

    # 子订单(商品 / SKU) — 精确锁定 SubOrder--subOrder--<hash> 外层 div(双横线锚)
    sub_orders = []
    sub_parts = re.split(r'<div class=["\']SubOrder--subOrder--[A-Za-z0-9_]+["\']', block)
    for sub_block in sub_parts[1:]:
        s = {}
        # 标题
        mt = re.search(r'aria-label=["\']商品[：:]([^;"]+);', sub_block)
        if mt: s["item_title"] = mt.group(1).strip()
        # 图
        mi = re.search(r'<img src=["\']([^"\']+)["\']\s+alt=["\']商品主图', sub_block)
        if mi: s["item_img"] = mi.group(1).lstrip(":").strip()
        # SKU 描述
        ms = re.search(r'SKU[：:]</div>\s*<div>\s*<span>\s*<span[^>]*>([^<]+)<', sub_block)
        if ms: s["sku_text"] = ms.group(1).strip()
        # 单价 + 数量
        mp = re.search(r'实收[：:].+?¥\s*([\d.]+)\s*\*\s*(\d+)', sub_block, re.DOTALL)
        if mp:
            s["unit_price"] = float(mp.group(1))
            s["qty"] = int(mp.group(2))
        # 发货 deadline
        md = re.search(r'(\d{1,2}月\d{1,2}日\d{1,2}:\d{2}前发货)', sub_block)
        if md: s["ship_deadline"] = md.group(1)
        if s:
            sub_orders.append(s)
    if sub_orders:
        o["sub_orders"] = sub_orders

    return o


# ---------- CLI / smoke test ----------

def parse_buyer_panel_uia(cv=None) -> dict:
    """直接从千牛 ChatView 子树的"智能客服"webview 抓订单 + 买家画像。
       不依赖 HTML 复制,实时 UIA 读取。
       前提:ChatExtendView 当前显示了客户信息 panel(用户切到了一个买家)。"""
    import uiautomation as auto

    if cv is None:
        for w in auto.GetRootControl().GetChildren():
            try:
                if w.ClassName == "ChatView":
                    cv = w; break
            except: pass
    if cv is None:
        return {}

    # 找 智能客服 webview
    target = None
    def find_wv(c, d=0):
        nonlocal target
        if target or d > 50: return
        try:
            cn = c.ClassName or ''
            nm = c.Name or ''
            if cn.startswith('Chrome_RenderWidget') and ('智能客服' in nm or 'Intelligent' in (c.AutomationId or '')):
                target = c; return
        except: return
        try:
            for ch in c.GetChildren(): find_wv(ch, d+1)
        except: pass
    find_wv(cv)
    if not target:
        return {"error": "智能客服 webview 没找到(ChatExtendView 可能没显示客户信息 panel)"}

    # 收集所有非空 Name + LegacyValue + LegacyDesc
    nodes = []
    def collect(c, d=0):
        if d > 60: return
        try:
            nm = c.Name or ''
            ct = c.ControlTypeName
            try:
                lp = c.GetLegacyIAccessiblePattern()
                lv = (lp.Value or '') if lp else ''
            except: lv = ''
            if nm.strip() or lv.strip():
                nodes.append((d, ct, nm.strip(), lv.strip()))
        except: pass
        try:
            for ch in c.GetChildren(): collect(ch, d+1)
        except: pass
    collect(target)

    out = {
        "buyer_nick": None, "credit_score": None, "good_rate": None, "vip_level": None,
        "is_new_customer": False, "is_member": False, "is_fan": False,
        "asking_count": 0, "orders": [],
    }

    # 买家 nick - 在 GroupControl Name 形如 "买家昵称 XXX"
    for d, ct, nm, _ in nodes:
        m = re.search(r'买家昵称\s+(\S+)', nm)
        if m:
            out["buyer_nick"] = m.group(1)
            break

    # 信用分
    for d, ct, nm, _ in nodes:
        m = re.search(r'买家信用分(\d+)分', nm)
        if m:
            out["credit_score"] = int(m.group(1))
            break

    # 好评率
    for d, ct, nm, _ in nodes:
        m = re.search(r'好评(\d+(?:\.\d+)?%)', nm)
        if m:
            out["good_rate"] = m.group(1); break

    # 会员/粉丝/新客
    full_text = " ".join(nm for _,_,nm,_ in nodes)
    out["is_new_customer"] = "新客" in full_text
    out["is_member"] = ("会员" in full_text and "非会员" not in full_text)
    out["is_fan"] = ("粉丝" in full_text and "非粉丝" not in full_text)
    if "超级" in full_text and "淘气值" in full_text: out["vip_level"] = "超级"

    # 咨询宝贝数
    m = re.search(r'咨询宝贝\s*\((\d+)\)', full_text)
    if m: out["asking_count"] = int(m.group(1))

    # 订单 — UIA 把每条订单的核心数据放在一个 GroupControl Name 里(聚合字符串)
    # Name 形如 "商品:XXX; 状态; 实收: ¥X * N SKU: XXX 发货时间: XXX"
    # 同时另有 GroupControl Name "订单:状态 <orderId>" 给出订单号
    seen_orders = set()
    cur_order: dict = None
    for d, ct, nm, _ in nodes:
        # 订单 ID 节点:Name 形如 "订单:待发货  3298754643579013472"
        m_oid = re.search(r'订单[:：]([^\s]+)\s+(\d{15,20})', nm)
        if m_oid:
            oid = m_oid.group(2)
            if oid in seen_orders: continue
            seen_orders.add(oid)
            cur_order = {
                "order_id": oid,
                "status": m_oid.group(1),
                "sub_orders": [],
            }
            out["orders"].append(cur_order)
            continue

        # 订单总价
        if cur_order is not None:
            m = re.search(r'订单总价[:：]\s*¥\s*([\d.]+).*?共(\d+)件', nm)
            if m:
                cur_order["total_price"] = float(m.group(1))
                cur_order["item_count"] = int(m.group(2))
                continue
            # 付款时间
            m = re.search(r'(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})付款', nm)
            if m and "paid_at" not in cur_order:
                cur_order["paid_at"] = m.group(1)
                continue
            # 商品聚合(超浓缩单节点)— 商品/SKU 都用中文冒号 `:` 或全角 `:`
            if re.search(r'商品[:：]', nm) and ("SKU" in nm or "实收" in nm):
                sub = {}
                mt = re.search(r'商品[:：]\s*([^;]+);', nm)
                if mt: sub["item_title"] = mt.group(1).strip()
                # SKU: <内容> 发货时间(用 lookahead 锚到"发货时间")
                ms = re.search(r'SKU[:：]\s*(.+?)\s+发货时间', nm)
                if ms: sub["sku_text"] = ms.group(1).strip()
                mp = re.search(r'实收[:：]\s*¥\s*([\d.]+)\s*\*\s*(\d+)', nm)
                if mp:
                    sub["unit_price"] = float(mp.group(1))
                    sub["qty"] = int(mp.group(2))
                md = re.search(r'发货时间[:：]\s*(\d{1,2}月\d{1,2}日\d{1,2}[:：]\d{2}前发货)', nm)
                if md: sub["ship_deadline"] = md.group(1)
                if sub:
                    cur_order["sub_orders"].append(sub)

    return out


if __name__ == "__main__":
    import argparse, json, sys
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", help="HTML 文件路径(本地保存的 panel HTML)")
    ap.add_argument("--uia", action="store_true", help="实时从千牛 UIA 抓")
    args = ap.parse_args()
    if args.uia:
        result = parse_buyer_panel_uia()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.html:
        from pathlib import Path
        html = Path(args.html).read_text(encoding="utf-8", errors="replace")
        result = parse_buyer_panel_html(html)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("用法:\n  python qn_buyer_panel.py --uia     # 实时从千牛抓\n  python qn_buyer_panel.py --html <file>")
