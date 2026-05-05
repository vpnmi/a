# -*- coding: utf-8 -*-
"""
比特浏览器 + Playwright 采集闲鱼商品详情
- 捕获 mtop.taobao.idle.pc.detail 响应
- 挤爆时关闭→换 IP/指纹→重新打开→重试
"""
import re
import json
import time
import asyncio
from typing import Optional, Callable

# 注入脚本：patch fetch/XHR 捕获详情 API
INJECT_SCRIPT = """
(function(){
  var API = 'mtop.taobao.idle.pc.detail';
  function isDetail(u){ return typeof u==='string' && u.indexOf(API)>=0; }
  var _f=window.fetch;
  window.fetch=function(input,init){
    var u=typeof input==='string'?input:(input&&input.url)||'';
    return _f.apply(this,arguments).then(function(r){
      if(!window.__detailCaptured__&&isDetail(u)){
        var c=r.clone();
        c.json().then(function(j){ window.__detailCaptured__=j; }).catch(function(){});
        return Promise.reject(new Error('blocked'));
      }
      return r;
    });
  };
  var _o=XMLHttpRequest.prototype.open,_s=XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open=function(m,u){ this._u=u; return _o.apply(this,arguments); };
  XMLHttpRequest.prototype.send=function(){
    var x=this,u=x._u||'';
    var _r=x.onreadystatechange;
    x.onreadystatechange=function(){
      if(x.readyState===4&&!window.__detailCaptured__&&isDetail(u)){
        try{ if(x.responseText) window.__detailCaptured__=JSON.parse(x.responseText); }catch(e){}
      }
      if(_r) _r.apply(this,arguments);
    };
    return _s.apply(this,arguments);
  };
})();
"""


def extract_item_id(val: str) -> str:
    val = (val or "").strip()
    m = re.search(r"id=(\d+)", val)
    if m:
        return m.group(1)
    if val.isdigit():
        return val
    return val


def is_jibao(raw: dict) -> bool:
    """判断是否为挤爆"""
    if not raw or not isinstance(raw, dict):
        return False
    ret = raw.get("ret", [])
    if not ret:
        return False
    s = str(ret[0])
    return "RGV587" in s or "被挤爆" in s or "挤爆" in s


DETAIL_API = "mtop.taobao.idle.pc.detail"


# h5api 域名：首次请求会返回 Set-Cookie(_m_h5_tk)，供后续 mtop 接口签名使用
H5API_HOST = "h5api.m.goofish.com"


# 登录弹窗 iframe 域名（阿里系登录可能用多个域名）
LOGIN_BLOCK_HOSTS = (
    "passport.goofish.com",
    "passport.taobao.com",
    "login.taobao.com",
    "login.g.alicdn.com",
)
# 图片 CDN
IMG_ALICDN = "img.alicdn.com"

# 脚本拦截 - 二分法测试说明：
# 1. 先只启用 1 个（如 mmstat.com）→ 采集成功则保留，失败则移除
# 2. 保留则再加 1 个 → 再测
# 3. 重复直到全部测完
# 修改 BLOCK_SCRIPT_ACTIVE 即可切换启用项
BLOCK_SCRIPT_CANDIDATES = [
    "mmstat.com",           # 1. 阿里日志
    "fourier.taobao.com",   # 2. 埋点
    "alilog",               # 3. 阿里日志 aplus
    "aplus_v2.js",          # 4. 阿里日志
    "tracker-plugin",       # 5. survey/pv/event/jserror/perf 等
    "beacon-aplus",         # 6. 信标
    "baxia",                # 7. 八侠统计
]
# 当前启用的拦截（测试通过，保留）统计/埋点脚本，从源头不加载
# tracker-plugin 为关键依赖，不可拦截
BLOCK_SCRIPT_ACTIVE = ("mmstat.com", "fourier.taobao.com", "alilog", "beacon-aplus", "aplus_v2.js", "baxia")


def _should_block_script(url: str) -> bool:
    """脚本 URL 是否可拦截（仅检查 BLOCK_SCRIPT_ACTIVE 中的模式）"""
    u = (url or "").lower()
    for p in BLOCK_SCRIPT_ACTIVE:
        if p in u:
            return True
    return False


async def _should_block_request(route) -> bool:
    """拦截非必要请求：放行主文档、脚本、h5api 全部 XHR（含 token 预热 + 详情 API），仅拦截登录 iframe"""
    req = route.request
    url = (req.url or "").lower()
    rtype = req.resource_type

    # 拦截登录弹窗 iframe（从源头阻止，不依赖隐藏）
    for h in LOGIN_BLOCK_HOSTS:
        if h in url:
            return True
    # 拦截图片 CDN：img.alicdn.com 及所有 alicdn 图片请求
    if IMG_ALICDN in url:
        return True
    if rtype == "image" and "alicdn" in url:
        return True

    if rtype == "document":
        return False
    if rtype == "script":
        if _should_block_script(url):
            return True  # 拦截统计/埋点等无关脚本
        return False
    if rtype == "xhr" or rtype == "fetch":
        if H5API_HOST in url:
            return False  # 放行：首次请求拿 token，详情 API 拿数据
        return True
    return True  # 图片、样式、字体等一律拦截


async def _collect_one(ws_endpoint: str, item_id: str, log_fn: Callable = None) -> Optional[dict]:
    """单次采集：只加载主文档+脚本+详情API，拦截其余请求以加速"""
    def log(msg):
        if log_fn:
            log_fn(msg)
    
    from playwright.async_api import async_playwright
    
    browser = None
    async with async_playwright() as p:
        try:
            browser = await p.chromium.connect_over_cdp(ws_endpoint)
            ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
            pages = ctx.pages
            page = pages[0] if pages else await ctx.new_page()
            
            await page.add_init_script(INJECT_SCRIPT)
            
            async def route_handler(route):
                if await _should_block_request(route):
                    await route.abort()
                else:
                    await route.continue_()
            await page.route("**/*", route_handler)
            # 小视口减少内存与渲染开销
            await page.set_viewport_size({"width": 800, "height": 600})
            
            url = f"https://www.goofish.com/item?id={item_id}"
            log(f"导航到 {url}（仅加载主文档+脚本+详情API）")
            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(1.2)
            
            poll_interval = 0.3
            deadline = time.time() + 15
            while time.time() < deadline:
                try:
                    val = await page.evaluate("window.__detailCaptured__ ? JSON.stringify(window.__detailCaptured__) : null")
                    if val and isinstance(val, str) and val != "null":
                        obj = json.loads(val)
                        if isinstance(obj, dict):
                            return obj
                except Exception:
                    pass
                await asyncio.sleep(poll_interval)
            
            log(f"超时未捕获到详情 API item_id={item_id}")
            return None
        finally:
            # 不调用 browser.close()，由 bit_api.close_browser 统一关闭比特浏览器窗口
            pass


async def _collect_one_page(page, item_id: str, log_fn: Callable = None) -> Optional[dict]:
    """在单个 page 上采集一个 item（供并发采集复用）"""
    def log(msg):
        if log_fn:
            log_fn(msg)

    await page.add_init_script(INJECT_SCRIPT)

    async def route_handler(route):
        if await _should_block_request(route):
            await route.abort()
        else:
            await route.continue_()

    await page.route("**/*", route_handler)
    await page.set_viewport_size({"width": 800, "height": 600})

    url = f"https://www.goofish.com/item?id={item_id}"
    await page.goto(url, wait_until="domcontentloaded", timeout=20000)
    await asyncio.sleep(1.2)

    poll_interval = 0.3
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            val = await page.evaluate("window.__detailCaptured__ ? JSON.stringify(window.__detailCaptured__) : null")
            if val and isinstance(val, str) and val != "null":
                return json.loads(val)
        except Exception:
            pass
        await asyncio.sleep(poll_interval)

    log(f"超时未捕获到详情 API item_id={item_id}")
    return None


async def _collect_many_concurrent(ws_endpoint: str, item_ids: list, log_fn: Callable = None) -> list:
    """
    同一窗口多页并发采集。每个 item 一个 tab，并行导航与轮询。
    返回 [(item_id, raw), ...]，raw 为 None 表示超时失败。
    """
    def log(msg):
        if log_fn:
            log_fn(msg)

    from playwright.async_api import async_playwright

    if not item_ids:
        return []

    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(ws_endpoint)
        ctx = browser.contexts[0] if browser.contexts else await browser.new_context()

        async def collect_page(item_id: str):
            page = await ctx.new_page()
            try:
                raw = await _collect_one_page(page, item_id, log_fn)
                return (item_id, raw)
            except Exception as e:
                log(f"采集异常 item_id={item_id}: {e}")
                return (item_id, None)
            finally:
                await page.close()

        results = await asyncio.gather(*[collect_page(iid) for iid in item_ids])
        return list(results)


def collect_with_bit(item_id_or_url: str, browser_id: str = None, max_retry: int = 3,
                     proxy_list: list = None, log_fn: Callable = None, keep_browser_open: bool = False,
                     reuse_created: bool = True, headless: bool = False, off_screen: bool = False) -> dict:
    """
    使用比特浏览器采集商品详情
    
    Args:
        item_id_or_url: 商品 ID 或 URL
        browser_id: 已存在的窗口 ID，不传则优先复用上次创建的窗口
        max_retry: 挤爆时最大重试次数
        reuse_created: 是否复用上次创建的窗口（browser_id 为空时生效）
        headless: 无头模式（闲鱼可能检测，采集可能失败）
        off_screen: 负坐标隐藏（窗口移到屏幕外，保持有头不触发闲鱼检测）
        proxy_list: 代理列表（循环使用），不传则从 proxy_manager 读取
        log_fn: 日志回调
    
    Returns:
        {'ok': bool, 'raw': dict, 'error': str}
    """
    from . import bit_api
    from . import proxy_manager
    
    def log(msg):
        if log_fn:
            log_fn(msg)
    
    item_id = extract_item_id(item_id_or_url)
    if not item_id:
        return {"ok": False, "raw": None, "error": "无法解析商品 ID"}
    
    if proxy_list is None:
        proxy_list = proxy_manager.read_proxies()
    
    proxies = proxy_list.copy() if proxy_list else []
    proxy_idx = [0]
    
    def get_next_proxy():
        if not proxies:
            return None
        p = proxies[proxy_idx[0] % len(proxies)]
        proxy_idx[0] += 1
        return p
    
    browser_id_to_use = browser_id
    created = False
    
    if not browser_id_to_use and reuse_created:
        from . import browser_id_store
        cached = browser_id_store.load()
        if cached:
            detail = bit_api.get_browser_detail(cached)
            if detail:
                browser_id_to_use = cached
                log(f"复用已创建窗口 {browser_id_to_use}")
    
    if not browser_id_to_use:
        proxy = get_next_proxy()
        name = f"闲鱼采集_{int(time.time())}"
        browser_id_to_use = bit_api.create_browser(
            name=name, proxy=proxy,
            random_fingerprint=True, clear_cache_files_before_launch=True,
        )
        if not browser_id_to_use:
            return {"ok": False, "raw": None, "error": "创建比特浏览器窗口失败"}
        created = True
        log(f"已创建窗口 {browser_id_to_use}")
        try:
            from . import browser_id_store
            browser_id_store.save(browser_id_to_use)
        except Exception:
            pass
    
    retry = 0
    while retry <= max_retry:
        # 使用 BitBrowser 内建「启动时随机指纹」，每次打开自动随机，无需手动更新
        log(f"正在打开浏览器... (尝试 {retry + 1}/{max_retry + 1})")
        res = bit_api.open_browser(browser_id_to_use, clear_urls=True, headless=headless, off_screen=off_screen)
        if not res.get("success"):
            msg = str(res.get("raw", {}).get("msg", res.get("raw", "")))
            if "关闭中" in msg or "请稍后" in msg:
                log("浏览器关闭中，等待 8 秒后重试...")
                time.sleep(8)
                retry += 1
                continue
            return {"ok": False, "raw": None, "error": f"打开浏览器失败: {res.get('raw', {})}"}
        
        ws = res.get("data", {}).get("ws")
        if not ws:
            bit_api.close_browser(browser_id_to_use)
            return {"ok": False, "raw": None, "error": "打开浏览器未返回 ws 端点"}
        
        try:
            raw = asyncio.run(_collect_one(ws, item_id, log_fn))
        except Exception as e:
            log(f"采集异常: {e}")
            bit_api.close_browser(browser_id_to_use)
            raw = None
        
        if raw is None:
            bit_api.close_browser(browser_id_to_use)  # 重试前必须关闭
            retry += 1
        elif not keep_browser_open:
            bit_api.close_browser(browser_id_to_use)
        else:
            log("采集完成，浏览器保持打开，请手动关闭")
        
        if raw is None:
            if retry <= max_retry:
                log("等待 5 秒后重试...")
                time.sleep(5)
            continue
        
        if is_jibao(raw):
            bit_api.close_browser(browser_id_to_use)  # 挤爆重试前必须关闭
            log("检测到挤爆，准备换 IP 并重试...")
            proxy = get_next_proxy()
            if proxy:
                bit_api.update_browser([browser_id_to_use], proxy=proxy)
                log(f"已更新代理: {proxy.get('host','')}:{proxy.get('port','')}")
            else:
                log("无可用代理，下次打开将由 BitBrowser 自动随机指纹")
            retry += 1
            if retry <= max_retry:
                log("等待 5 秒后重试...")
                time.sleep(5)
            continue
        
        ret = raw.get("ret", [])
        ok = ret and "SUCCESS" in str(ret[0])
        return {"ok": ok, "raw": raw, "error": None if ok else (ret[0] if ret else str(raw))}
    
    return {"ok": False, "raw": None, "error": f"重试 {max_retry + 1} 次后仍失败（挤爆或超时）"}


def collect(item_id_or_url: str, browser_id: str = None, max_retry: int = 3, log_fn=None,
            keep_browser_open: bool = False, reuse_created: bool = True, headless: bool = False,
            off_screen: bool = False) -> dict:
    """
    采集入口（从 proxies.txt 读取代理）
    """
    from . import proxy_manager
    return collect_with_bit(item_id_or_url, browser_id=browser_id, max_retry=max_retry,
                            proxy_list=proxy_manager.read_proxies(), log_fn=log_fn,
                            keep_browser_open=keep_browser_open, reuse_created=reuse_created,
                            headless=headless, off_screen=off_screen)


def collect_batch(item_ids: list, max_retry: int = 3, proxy_list: list = None,
                  log_fn: Callable = None, on_item_captured: Callable = None,
                  browser_id: str = None, reuse_created: bool = True, headless: bool = False,
                  off_screen: bool = False, concurrency: int = 1) -> list:
    """
    批量采集：共用同一浏览器窗口，全部完成或挤爆时才关闭。
    on_item_captured: 可选回调 (item_id, result) -> None，每采集一条立即调用，便于即时入库并打日志。
    browser_id: 指定已有窗口，不传则优先复用上次创建的窗口
    reuse_created: 是否复用上次创建的窗口（browser_id 为空时生效）
    headless: 无头模式（闲鱼可能检测）
    off_screen: 负坐标隐藏（窗口移到屏幕外，不触发闲鱼检测）
    concurrency: 并发页数（1=串行，2+=同一窗口多 tab 并行采集）
    返回 [(item_id, result), ...]，result 为 {'ok': bool, 'raw': dict, 'error': str}
    """
    from . import bit_api
    from . import proxy_manager

    def log(msg):
        if log_fn:
            log_fn(msg)

    if proxy_list is None:
        proxy_list = proxy_manager.read_proxies()
    proxies = proxy_list.copy() if proxy_list else []
    proxy_idx = [0]

    def get_next_proxy():
        if not proxies:
            return None
        p = proxies[proxy_idx[0] % len(proxies)]
        proxy_idx[0] += 1
        return p

    browser_id_to_use = browser_id
    results = []
    i = 0

    if not browser_id_to_use and reuse_created:
        from . import browser_id_store
        cached = browser_id_store.load()
        if cached:
            detail = bit_api.get_browser_detail(cached)
            if detail:
                browser_id_to_use = cached
                log(f"复用已创建窗口 {browser_id_to_use}，开始批量采集")

    concurrency = max(1, min(concurrency or 1, 6))  # 1~6 页并发
    browser_open = False
    ws = None

    while i < len(item_ids):
        # 取本批待采集的 item_id（可并发多个）
        batch_ids = []
        j = i
        while j < len(item_ids) and len(batch_ids) < concurrency:
            item_id = str(item_ids[j]).strip()
            if item_id and item_id.isdigit():
                batch_ids.append(item_id)
            j += 1
        if not batch_ids:
            i = j
            continue

        original_batch_size = len(batch_ids)  # 本批从主列表取出的数量，用于最后 i 递增

        if not browser_id_to_use:
            proxy = get_next_proxy()
            name = f"闲鱼采集_{int(time.time())}"
            browser_id_to_use = bit_api.create_browser(
                name=name, proxy=proxy,
                random_fingerprint=True, clear_cache_files_before_launch=True,
            )
            if not browser_id_to_use:
                log("创建比特浏览器窗口失败")
                err_result = {"ok": False, "raw": None, "error": "创建窗口失败"}
                for bid in batch_ids:
                    results.append((bid, err_result))
                    if on_item_captured:
                        try:
                            on_item_captured(bid, err_result)
                        except Exception as e:
                            log(f"入库回调异常 item_id={bid}: {e}")
                i += len(batch_ids)
                continue
            log(f"已创建窗口 {browser_id_to_use}，开始批量采集")
            try:
                from . import browser_id_store
                browser_id_store.save(browser_id_to_use)
            except Exception:
                pass

        retry = 0
        batch_done = False
        while not batch_done and retry <= max_retry:
            # 仅在未打开时打开浏览器（首次或挤爆重试后），成功批次间复用不关闭
            if not browser_open:
                log(f"正在打开浏览器... (尝试 {retry + 1}/{max_retry + 1})" + (f" 并发 {len(batch_ids)} 页" if concurrency > 1 else ""))
                res = bit_api.open_browser(browser_id_to_use, clear_urls=True, headless=headless, off_screen=off_screen)
                if not res.get("success"):
                    msg = str(res.get("raw", {}).get("msg", res.get("raw", "")))
                    if "关闭中" in msg or "请稍后" in msg:
                        log("浏览器关闭中，等待 8 秒后重试...")
                        time.sleep(8)
                        retry += 1
                        continue
                    log(f"打开浏览器失败: {res.get('raw', {})}")
                    for bid in batch_ids:
                        err_res = {"ok": False, "raw": None, "error": "打开浏览器失败"}
                        results.append((bid, err_res))
                        if on_item_captured:
                            try:
                                on_item_captured(bid, err_res)
                            except Exception:
                                pass
                    batch_done = True
                    break

                ws = res.get("data", {}).get("ws")
                if not ws:
                    bit_api.close_browser(browser_id_to_use)
                    for bid in batch_ids:
                        err_res = {"ok": False, "raw": None, "error": "未返回 ws 端点"}
                        results.append((bid, err_res))
                        if on_item_captured:
                            try:
                                on_item_captured(bid, err_res)
                            except Exception:
                                pass
                    batch_done = True
                    break
                browser_open = True

            try:
                if concurrency > 1 and len(batch_ids) > 1:
                    batch_results = asyncio.run(_collect_many_concurrent(ws, batch_ids, log_fn))
                else:
                    raw = asyncio.run(_collect_one(ws, batch_ids[0], log_fn))
                    batch_results = [(batch_ids[0], raw)]
            except Exception as e:
                log(f"采集异常: {e}")
                bit_api.close_browser(browser_id_to_use)
                browser_open = False
                for bid in batch_ids:
                    err_res = {"ok": False, "raw": None, "error": str(e)}
                    results.append((bid, err_res))
                    if on_item_captured:
                        try:
                            on_item_captured(bid, err_res)
                        except Exception:
                            pass
                batch_done = True
                break

            batch_has_jibao = any(r and is_jibao(r) for _, r in batch_results)
            if batch_has_jibao:
                # 先入库已成功的，只重试失败（挤爆或超时）的
                success_ids = []
                for item_id, raw in batch_results:
                    if raw and not is_jibao(raw):
                        ok = bool(raw.get("ret")) and "SUCCESS" in str(raw.get("ret", [""])[0])
                        bite_result = {"ok": ok, "raw": raw, "error": None if ok else str(raw.get("ret", [""])[0])}
                        results.append((item_id, bite_result))
                        if on_item_captured:
                            try:
                                on_item_captured(item_id, bite_result)
                            except Exception as e:
                                log(f"入库回调异常 item_id={item_id}: {e}")
                        success_ids.append(item_id)
                failed_ids = [bid for bid, r in batch_results if bid not in success_ids]
                if not failed_ids:
                    batch_done = True
                    break
                batch_ids = failed_ids
                log(f"检测到挤爆，已入库 {len(success_ids)} 条，待重试 {len(failed_ids)} 条...")
                bit_api.close_browser(browser_id_to_use)
                browser_open = False
                proxy = get_next_proxy()
                if proxy:
                    bit_api.update_browser([browser_id_to_use], proxy=proxy)
                    log(f"已更新代理: {proxy.get('host','')}:{proxy.get('port','')}")
                else:
                    log("无可用代理，下次打开将由 BitBrowser 自动随机指纹")
                retry += 1
                if retry <= max_retry:
                    time.sleep(5)
                continue

            # 成功批次不关闭，复用给下一批；仅挤爆或全部完成时关闭
            for item_id, raw in batch_results:
                if raw is None:
                    bite_result = {"ok": False, "raw": None, "error": "超时或失败"}
                    log(f"采集超时 item_id={item_id}")
                else:
                    ok = bool(raw.get("ret")) and "SUCCESS" in str(raw.get("ret", [""])[0])
                    bite_result = {"ok": ok, "raw": raw, "error": None if ok else str(raw.get("ret", [""])[0])}
                    if ok:
                        log(f"采集成功 item_id={item_id}")
                    else:
                        log(f"采集失败 item_id={item_id}: {raw.get('ret', [''])[0]}")
                results.append((item_id, bite_result))
                if on_item_captured:
                    try:
                        on_item_captured(item_id, bite_result)
                    except Exception as e:
                        log(f"入库回调异常 item_id={item_id}: {e}")
            batch_done = True

        if not batch_done:
            for bid in batch_ids:
                err_res = {"ok": False, "raw": None, "error": f"重试 {max_retry + 1} 次后仍失败"}
                results.append((bid, err_res))
                if on_item_captured:
                    try:
                        on_item_captured(bid, err_res)
                    except Exception:
                        pass
        i += original_batch_size

    if browser_id_to_use:
        bit_api.close_browser(browser_id_to_use)
        log("批量采集完成，已关闭浏览器窗口")

    return results
