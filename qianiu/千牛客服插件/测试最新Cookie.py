"""
测试导入最新Cookie
"""

import json

# 最新的Cookie字符串
cookie_string = """unb=2215750313379; lgc=%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF; cancelledSubSites=empty; cookie17=UUpgQy7YFH5fwgtw1w%3D%3D; dnk=%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF; tracknick=%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF; _l_g_=Ug%3D%3D; sg=%E5%8A%BF9b; _nk_=%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF; cookie1=UNCFMz3z5%2BAobXXihqVv5aKVCBHWuYvX%2BfThdhS%2FSPo%3D; tbcp=f=UUjZelvIm3yKMWVmyHkcuvsKYCY%3D; lid=%E5%AE%9A%E4%B9%89%E6%96%B0%E8%B6%8B%E5%8A%BF; cna=nSCyIZvc6gQCAXJc2tw73MSU; thw=cn; lc=V3pOO8yEDqYhayy43OKr; xlly_s=1; cookie2=1dfaf66bcc1c1254c177f2fe03521f04; _tb_token_=e3361e056117e; uc1=cookie15=UIHiLt3xD8xYTw%3D%3D&existShop=true&pas=0&cookie14=UoYY5RFzhhSHqQ%3D%3D&cookie21=V32FPkk%2Fgi8IDE%2FSq3xx&cookie16=W5iHLLyFPlMGbLDwA%2BdvAGZqLg%3D%3D; sn=; uc3=nk2=1VWeaYK%2B8l%2B6hg%3D%3D&lg2=VFC%2FuZ9ayeYq2g%3D%3D&vt3=F8dD2kerI7%2F0HP5q3%2BI%3D&id2=UUpgQy7YFH5fwgtw1w%3D%3D; csg=34c12a54; t=5e2f4352c97db3c0733fc4f30cb16939; skt=c7cdd664ef34660a; existShop=MTc2NjE3OTUzMg%3D%3D; uc4=nk4=0%4014ljQ7xOZFSK43ww4uSJQVqssQes&id4=0%40U2gqzJgrDm29kbpdSmHWEZRm0WG3vNcv; publishItemObj=; _cc_=WqG3DMC9EA%3D%3D; sgcookie=P1002VU22jiVtD3LvbJSqLANJmknylI8Z9D0MAgKbqL30U9eifdEOuPqMM5gUOMJL%2BIGDdfugPKiUn4hFacB9JjZdWfDwKvALCFgG7s5KVnTwttsqteoArPDbO%2BmViOwiig%2Bhf1DiMFSvyTTpT6vMKLWzg%3D%3D; mtop_partitioned_detect=1; _m_h5_tk=d0c642a2899be3fc0297261725edde3c_1766220866551; _m_h5_tk_enc=80e0be17416da2de6a71e8b0038b5527; isg=BOvrs0pxBnQgH1rNfwQE_bYsYg_VAP-CoL4C311o1yqB_Ate5dDK0oneUjySXFd6; tfstk=gFtj52_mSSVjZdkx6SkzNPhMvWbj1YoFBR69KdE4BiIAXF1WpxfqSqA6PCdlus3DuQs69B_abdKNBhOlZs5ZndRz6QpN0ADDQ1w1wdzV7h9gfOp9sxfZn47DnGjtTX-sYKv0k3dEkv5TezplI5HPk07FO2ItTXozz8QmgGp2SEf5yzBhwtBOkrH7y91RHOQv6_QRp9PAXGdtF_B1IoEOBopRy9CR6GI96LH5I_BAXGd9eY6iLyV5Qq69hvy2CRUSSJvFNlE9VThG9KMQvtxRhZ1pHnNUTT6fl6pAZjiwEXQJINtgIl1vHeAGpIFxZ18eUnQ5f2PG1FJv0nsgIz955n8G5nDLt6TvFhs2GXaG9EJR2sYx_rCvmpSWWaMxDLsfGBxvGDGJ9wt2SNtmpWfBkLt10nMaotYJig6kbbqA1UL90ZjgMbfw8L-APMIz8k5IwMz_Fwq1F6kSFP4gf2w8q6MqpHQAEtnEFYN7SZBlePDSF7mfkTXokYM78fC.."""

def convert_cookie_string(cookie_str):
    """转换Cookie字符串为Playwright格式"""
    cookies = []
    
    # 分割Cookie字符串
    cookie_pairs = cookie_str.strip().split('; ')
    
    for pair in cookie_pairs:
        if '=' in pair:
            name, value = pair.split('=', 1)
            name = name.strip()
            value = value.strip()
            
            if name and value:
                cookie = {
                    "name": name,
                    "value": value,
                    "domain": ".taobao.com",
                    "path": "/",
                    "expires": -1,
                    "httpOnly": False,
                    "secure": False,
                    "sameSite": "Lax"
                }
                cookies.append(cookie)
    
    # Playwright storage_state格式
    storage_state = {
        "cookies": cookies,
        "origins": []
    }
    
    return storage_state

# 转换Cookie
print("正在转换Cookie...")
storage_state = convert_cookie_string(cookie_string)

print(f"成功解析 {len(storage_state['cookies'])} 个Cookie")

# 保存
output_file = "imported_cookies.json"
with open(output_file, 'w', encoding='utf-8') as f:
    json.dump(storage_state, f, ensure_ascii=False, indent=2)

print(f"已保存到: {output_file}")
print("\n关键Cookie:")
key_cookies = ['cookie2', '_tb_token_', 'unb', 't', 'sgcookie', '_m_h5_tk']
for cookie in storage_state['cookies']:
    if cookie['name'] in key_cookies:
        print(f"  {cookie['name']}: {cookie['value'][:30]}...")

print("\n正在测试登录...")

# 测试登录
from playwright.sync_api import sync_playwright
import time

with sync_playwright() as p:
    try:
        browser = p.chromium.launch(
            headless=False,
            channel="chrome"
        )
    except:
        browser = p.chromium.launch(headless=False)
    
    context = browser.new_context()
    page = context.new_page()
    
    # 先访问淘宝主页
    print("访问淘宝主页...")
    page.goto("https://www.taobao.com")
    time.sleep(1)
    
    # 注入Cookie
    print("注入Cookie...")
    context.add_cookies(storage_state['cookies'])
    time.sleep(1)
    
    # 访问千牛查询页面
    print("访问千牛查询页面...")
    page.goto("https://market.m.taobao.com/app/qn/im-history-search/index.html#/")
    time.sleep(3)
    
    # 检查登录状态
    current_url = page.url
    page_content = page.content()
    
    print(f"\n当前URL: {current_url}")
    
    if "login" in current_url.lower():
        print("结果: 需要登录")
    elif "session" in page_content.lower() or "过期" in page_content:
        print("结果: Session过期或Cookie无效")
    else:
        print("结果: 可能已登录！检查页面...")
        
        # 检查是否有查询表单
        try:
            if page.locator("text=员工账号").is_visible(timeout=2000):
                print("SUCCESS: 已成功登录！可以看到查询界面")
        except:
            print("页面检测超时，请手动查看浏览器")
    
    input("\n按回车关闭浏览器...")
    browser.close()
