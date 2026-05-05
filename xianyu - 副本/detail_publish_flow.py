# -*- coding: utf-8 -*-
"""
获取详情与一键采集发布流程：提取商品 ID、拉详情、组包、页面 fetch 发布。
主窗口只做委托调用，逻辑在本模块。
"""

import os
import re
import json
import time
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox


def extract_item_id(arg):
    """从输入中提取商品 ID（支持 URL 或纯数字）。"""
    arg = (arg or "").strip()
    if not arg:
        return ""
    m = re.search(r"id=(\d+)", arg)
    if m:
        return m.group(1)
    return arg if arg.isdigit() else ""


def fetch_item_detail_flow(main_window):
    """获取商品详情：先取 Cookie，再请求详情并刷新详情结果框。"""
    def after():
        if not main_window._need_cookie():
            return
        item_arg = main_window.item_input.text().strip()
        item_id = extract_item_id(item_arg)
        if not item_id:
            QMessageBox.warning(main_window, "提示", "请输入有效的商品 ID 或 URL")
            return
        main_window.detail_result.setText("正在获取（Python 直接请求，挤爆时回退浏览器注入）...")
        main_window._log(f"获取详情 开始 item_id={item_id} 使用 Python aiohttp（挤爆时回退浏览器注入）")
        main_window._log(f"Cookie 状态: _m_h5_tk=有(前8位{main_window.cookie_dict.get('_m_h5_tk', '')[:8]}...) unb={'有' if main_window.cookie_dict.get('unb') else '无'} 共{len(main_window.cookie_dict)}个")
        try:
            from fetch_item_detail import fetch_item_detail_with_fallback
            result = fetch_item_detail_with_fallback(
                item_id, main_window.cookie_str, main_window=main_window, log_fn=main_window._log
            )
            on_detail_result(main_window, result, item_id)
        except Exception as e:
            main_window._log(f"获取详情 异常: {type(e).__name__}: {e}")
            main_window.detail_result.setText(f"错误: {str(e)}")
    main_window._get_web_cookie_then(after)


def collect_and_publish_flow(main_window):
    """一键采集发布：提取 ID → 采集 → 组包 → 页面 fetch 发布。"""
    def after():
        if not main_window._need_cookie():
            return
        item_arg = main_window.item_input.text().strip()
        item_id = extract_item_id(item_arg)
        if not item_id:
            QMessageBox.warning(main_window, "提示", "请输入有效的商品 ID 或 URL")
            return
        main_window.detail_result.setText("正在采集并发布，请稍候...")
        main_window._log(f"一键采集发布 开始 item_id={item_id}")
        try:
            from fetch_item_detail import fetch_item_detail_with_fallback
            from publish_1688item import build_publish_data

            detail_result = fetch_item_detail_with_fallback(
                item_id, main_window.cookie_str, main_window=main_window, log_fn=main_window._log
            )
            if not detail_result.get("success"):
                err = detail_result.get("error", "未知")
                main_window._log(f"一键采集发布 采集失败: {err}")
                main_window.detail_result.setText(f"采集失败: {err}")
                return
            d = detail_result.get("data", {})
            main_window._log(f"一键采集发布 采集到 itemAddrDTO={d.get('itemAddrDTO')}")
            image_urls = d.get("imageUrls") or ([d.get("mainPic")] if d.get("mainPic") else [])
            if not image_urls:
                main_window._log("一键采集发布 采集到的图片为空")
                main_window.detail_result.setText("采集失败: 源商品无可用图片")
                return
            title = d.get("title") or "采集商品"
            desc = d.get("desc") or title
            try:
                price = float(d.get("price") or 1)
            except (TypeError, ValueError):
                price = 1.0
            try:
                orig = float(d.get("maxPrice") or d.get("price") or price)
            except (TypeError, ValueError):
                orig = None
            use_source_addr = main_window.use_source_addr_cb.isChecked()
            main_window._log(f"一键采集发布 使用上家地址勾选={use_source_addr}")
            addr_for_publish = d.get("itemAddrDTO") if use_source_addr else None
            main_window._log(f"一键采集发布 发布用 addr={addr_for_publish}")
            data_obj = build_publish_data(
                title=title,
                desc=desc,
                price_yuan=price,
                image_urls=image_urls,
                orig_price_yuan=orig,
                cat=d.get("itemCatDTO"),
                addr=addr_for_publish,
                idle_item_sku_list=d.get("rawIdleItemSkuForPublish"),
                item_properties=d.get("publishItemProperties"),
                item_sku_list=d.get("publishItemSkuList"),
                item_post_fee_dto=d.get("itemPostFeeDTO"),
            )
            main_window._log("一键采集发布 组包完成，由页面 fetch 发布（带完整 Cookie）...")
            from publish_1688item import build_publish_request, parse_publish_response
            url, body_str = build_publish_request(main_window.cookie_dict, data_obj)
            if not url or body_str is None:
                main_window._log("一键采集发布 缺少 _m_h5_tk，请先在 IM 页登录并点「获取 Cookie」")
                main_window.detail_result.setText("发布失败: Cookie 中缺少 _m_h5_tk")
                return
            fetch_publish_via_page_fetch(main_window, url, body_str, _on_publish_done)
        except Exception as e:
            main_window._log(f"一键采集发布 异常: {type(e).__name__}: {e}")
            main_window.detail_result.setText(f"错误: {str(e)}")

    def _on_publish_done(pub_result):
        if pub_result.get("success"):
            item_id_new = pub_result.get("item_id")
            jump_url = pub_result.get("jump_url") or ""
            main_window._log(f"一键采集发布 成功 item_id={item_id_new}")
            main_window.detail_result.setText(f"发布成功\n商品ID: {item_id_new}\n{jump_url}")
        else:
            err = pub_result.get("error", "未知")
            if err and "FAIL_SYS_ILLEGAL_ACCESS" in err and "非法请求" in err:
                err = "FAIL_SYS_ILLEGAL_ACCESS::非法请求非本店商品 请来回切换店铺标签从新获取cookie"
            main_window._log(f"一键采集发布 失败: {err}")
            main_window.detail_result.setText(f"发布失败: {err}")

    main_window._get_web_cookie_then(after)


def _detail_data_for_log(d):
    """把解析后的 data 转为可序列化 dict，避免非 JSON 类型导致 dump 失败。"""
    if not d or not isinstance(d, dict):
        return {}
    out = {}
    for k, v in d.items():
        if v is None or isinstance(v, (str, int, float, bool)):
            out[k] = v
        elif isinstance(v, (list, dict)):
            try:
                json.dumps(v, ensure_ascii=False)
                out[k] = v
            except (TypeError, ValueError):
                out[k] = str(v)[:200]
        else:
            out[k] = str(v)[:200]
    return out


def on_detail_result(main_window, result, item_id):
    """处理获取详情结果，写入主窗口 detail_result。"""
    main_window._log(f"获取详情 原始响应 success={result.get('success')} error={result.get('error')}")
    if result.get("success"):
        d = result.get("data", {})
        txt = f"商品ID: {d.get('itemId')}\n"
        txt += f"标题: {(d.get('title') or '')[:80]}...\n" if len(d.get('title') or '') > 80 else f"标题: {d.get('title')}\n"
        txt += f"价格: {d.get('price')}"
        if d.get("maxPrice"):
            txt += f" - {d.get('maxPrice')}"
        txt += f"\n卖家: {d.get('sellerNick')}\n"
        txt += f"浏览量: {d.get('browseCnt')} | 已售: {d.get('soldCnt')}\n"
        txt += f"URL: {d.get('url')}"
        main_window.detail_result.setText(txt)
        main_window._log("获取详情 成功")
        # 完整内容写入文件，避免日志区域显示不全；日志只打摘要+文件路径
        try:
            log_data = _detail_data_for_log(d)
            publish_props = d.get("publishItemProperties") or []
            publish_skus = d.get("publishItemSkuList") or []
            item_id_str = str(d.get("itemId") or item_id or "")
            out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "detail_dump")
            os.makedirs(out_dir, exist_ok=True)
            fn = "闲鱼详情_%s_%s.json" % (item_id_str, time.strftime("%Y%m%d_%H%M%S"))
            out_path = os.path.join(out_dir, fn)
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(log_data, f, ensure_ascii=False, indent=2)
            main_window._log("---------- 获取详情 发布用 SKU/价格 摘要 ----------")
            main_window._log("price: %s  maxPrice: %s" % (d.get("price"), d.get("maxPrice")))
            main_window._log("publishItemProperties 条数: %d  publishItemSkuList 条数: %d" % (len(publish_props), len(publish_skus)))
            main_window._log("完整内容已写入: %s" % out_path)
            main_window._log("可直接打开该 JSON 查看 publishItemProperties、publishItemSkuList 全文（供 1688 对照）")
            main_window._log("---------- 获取详情 结束 ----------")
        except Exception as e:
            main_window._log(f"获取详情 写入文件失败: {e}")
    else:
        err = result.get("error", "未知")
        main_window._log(f"获取详情 失败: {err}")
        main_window.detail_result.setText(f"获取失败: {err}")


def fetch_publish_via_page_fetch(main_window, url: str, body_str: str, callback, webview=None, slot_id=None):
    """发布：在页面内 POST fetch，带完整 Cookie，轮询取回结果后调用 callback(pub_result)。
    webview 指定时在该页面发请求；slot_id 指定时使用该键存结果，避免多路并发时互相覆盖（未指定则自动生成）。"""
    import uuid
    if slot_id is None:
        slot_id = str(uuid.uuid4())
    slot_esc = json.dumps(slot_id)
    v = webview if webview is not None else (main_window._current_webview() if hasattr(main_window, "_current_webview") and callable(main_window._current_webview) else None)
    if not v or not v.page():
        from publish_1688item import parse_publish_response
        callback(parse_publish_response("__ERROR__"))
        return
    url_esc = json.dumps(url)
    body_esc = json.dumps(body_str)
    # 每请求独立 slot，避免多路并发时后完成的覆盖先完成的导致「重复 new_id」误判
    script = (
        "(function(){"
        "  window.__xianyuPublishSlots = window.__xianyuPublishSlots || {};"
        "  var slot = " + slot_esc + ";"
        "  fetch(" + url_esc + ", {"
        "    method: 'POST',"
        "    body: " + body_esc + ","
        "    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },"
        "    credentials: 'include'"
        "  }).then(function(r){ return r.text(); })"
        "  .then(function(t){ window.__xianyuPublishSlots[slot] = t; })"
        "  .catch(function(){ window.__xianyuPublishSlots[slot] = '__ERROR__'; });"
        "})();"
    )
    v.page().runJavaScript(script, lambda _: None)
    poll_interval_ms = 200  # 轮询取结果间隔，越小结果回来得越快被检测到
    max_attempts = 60

    def poll(attempt=0):
        if attempt >= max_attempts:
            from publish_1688item import parse_publish_response
            callback(parse_publish_response("__ERROR__"))
            return
        def on_val(val):
            if val is None or (isinstance(val, str) and val == ""):
                QTimer.singleShot(poll_interval_ms, lambda: poll(attempt + 1))
                return
            from publish_1688item import parse_publish_response
            result = parse_publish_response(val)
            # runJavaScript 回调可能不在主线程，弹窗必须在主线程执行，否则点确定会卡住
            QTimer.singleShot(0, lambda r=result: callback(r))
        if v and v.page():
            v.page().runJavaScript(
                "(function(){ var slots = window.__xianyuPublishSlots; if (!slots) return null; "
                "var s = slots[" + slot_esc + "]; if (s !== undefined) delete slots[" + slot_esc + "]; return s; })()",
                on_val
            )
    QTimer.singleShot(poll_interval_ms, lambda: poll(0))
