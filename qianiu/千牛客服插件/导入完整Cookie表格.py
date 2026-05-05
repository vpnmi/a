"""
导入完整Cookie表格数据（包含QNWORKBENCH_SESSION）
这次应该能成功登录了！
"""

import json

# 从Chrome开发者工具复制的Cookie表格数据（Tab分隔）
cookie_table = """QNWORKBENCH_SESSION.sig	7iiKRkN7gIAL_0LgBF6RqyuTTfcUOwW3LDv5wHC534o	qn.taobao.com	/	2025-12-21T07:12:39.219Z	66	✓	✓			Medium
QNWORKBENCH_SESSION	eyJ0Yl9ua18iOiIlNUN1NUI5QSU1Q3U0RTQ5JTVDdTY1QjAlNUN1OEQ4QiU1Q3U1MkJGIiwidGJfc25fIjoiIiwidXNlciI6eyJ1bWlkVG9rZW4iOiJQMWdBek5zZVBWQk5tZG9jTFNmOTY3czJWMnJqdHdFejlzczlTVTRKUUJqT0dLaVZNYXBWRFdYWWpGd2ZRc0w2TjMwQWpHd1d1YWhicWluSndDdU9KUTJCIiwidXNlcmlkIjoiMjIxNTc1MDMxMzM3OSIsInByb21vdGVkdHlwZSI6IjU0MTA2NTk4NCIsImxvZ2luc3RhdHVzIjoidHJ1ZSIsIm5pY2siOiLlrprkuYnmlrDotovlir8iLCJ0YWlybGFzdHVwZGF0ZXRpbWUiOiIxNzY2MjE0NzU5Iiwic3RyaWQiOiIzMGE1ZDAzYjE4MDQ3YmEyZDQyYjg1Yjg4NmVlZjMyYiIsImFjY291bnRfbm8iOiIyMDg4NjQyMTEyMzAzNTUwMDE1NiIsInNlc3Npb24iOnsidGFpcmxhc3RVcGRhdGV0aW1lIjoiMTc2NjIxNDc1OSIsImxvZ2luSWQiOiLlrprkuYnmlrDotovlir8iLCJhY2NvdW50Umlza0dyYWRlIjoibm9ybWFsIiwic2lnbmF0dXJlIjoi5Yq_OWIiLCJsb2dpblR5cGUiOiI5Iiwic2tfdG9rZW4iOiI1ZDdkM2M5ZGNhY2EyODAxIiwicHJvbW90ZWRfdHlwZSI6IjU0MTA2NTk4NCIsInVtaWRUb2tlbiI6IlAxZ0F6TnNlUFZCTm1kb2NMU2Y5NjdzMlYycmp0d0V6OXNzOVNVNEpRQmpPR0tpVk1hcFZEV1hZakZ3ZlFzTDZOMzBBakd3V3VhaGJxaW5Kd0N1T0pRMkIiLCJ1YSI6Ik1vemlsbGEvNS4wIChXaW5kb3dzIE5UIDYuMTsgV09XNjQpIEFwcGxlV2ViS2l0LzUzNy4zNiAoS0h	qn.taobao.com	/	2025-12-21T07:12:39.219Z	2227	✓	✓			Medium
sgcookie	P100ja6VWfMTwsVGn2YVrEt5eSDKYk1dLLfwouG3iohuJ%2BMSwwmCLA9NGg1jA0P75kVWS6L98StgfY21%2Fkj9%2FcmCbyxWHX7mo9iyWOngN89rtshxUIFu85KSxgXIqYlg664PjBA8itap2X1pMjPJgScl8w%3D%3D	.taobao.com	/	2026-12-20T07:12:39.000Z	174	✓	✓	None		Medium
_tb_token_	713b333593d67	.taobao.com	/	2026-01-03T07:12:39.000Z	23		✓	None		Medium
_cc_	WqG3DMC9EA%3D%3D	.taobao.com	/	2026-12-20T07:12:39.000Z	20		✓	None		Medium
t	d9231cd4d5dbda7a767592492dfaf7f3	.taobao.com	/	2026-03-20T07:12:39.000Z	33		✓	None		Medium
cookie2	1dfaf66bcc1c1254c177f2fe03521f04	.taobao.com	/	2026-01-03T07:12:39.000Z	39	✓	✓	None		Medium
unb	2215750313379	.taobao.com	/	2026-01-03T07:12:39.000Z	16	✓	✓	None		Medium
_nk_	%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF	.taobao.com	/	2026-01-03T07:12:39.000Z	44		✓	None		Medium
uc1	cookie14=UoYY5RI1bBvGEg%3D%3D&cookie16=UIHiLt3xCS3yM2h4eKHS9lpEOw%3D%3D&pas=0&cookie15=WqG3DMC9VAQiUQ%3D%3D&cookie21=VFC%2FuZ9aiKcVcS5M9%2B3X&existShop=true	.taobao.com	/	2026-01-03T07:12:39.000Z	159		✓	None		Medium
uc3	nk2=1VWeaYK%2B8l%2B6hg%3D%3D&lg2=W5iHLLyFOGW7aA%3D%3D&id2=UUpgQy7YFH5fwgtw1w%3D%3D&vt3=F8dD2kekc1FMPo3OUwc%3D	.taobao.com	/	2026-01-19T07:12:39.000Z	112	✓	✓	None		Medium
uc4	nk4=0%4014ljQ7xOZFSK43ww4uSJQh2K55ph&id4=0%40U2gqzJgrDm29kbpdSmHWEZRm0sZe4a4X	.taobao.com	/	2026-01-19T07:12:39.000Z	80	✓	✓	None		Medium
lgc	%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF	.taobao.com	/	2026-01-19T07:12:39.000Z	43		✓	None		Medium
dnk	%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF	.taobao.com	/	2026-01-19T07:12:39.000Z	43		✓	None		Medium
tracknick	%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF	.taobao.com	/	2026-12-20T07:12:39.000Z	49		✓	None		Medium
cookie1	UNCFMz3z5%2BAobXXihqVv5aKVCBHWuYvX%2BfThdhS%2FSPo%3D	.taobao.com	/	2026-01-03T07:12:39.000Z	59	✓	✓	None		Medium
skt	5d7d3c9dcaca2801	.taobao.com	/	2026-01-03T07:12:39.000Z	19	✓	✓	None		Medium
csg	810dbd65	.taobao.com	/	2026-01-03T07:12:39.000Z	11		✓	None		Medium
_m_h5_tk	d0c642a2899be3fc0297261725edde3c_1766220866551	.taobao.com	/	2025-12-20T08:18:26.105Z	54		✓	None		Medium
_m_h5_tk_enc	80e0be17416da2de6a71e8b0038b5527	.taobao.com	/	2025-12-20T08:18:26.105Z	44		✓	None		Medium
cna	nSCyIZvc6gQCAXJc2tw73MSU	.taobao.com	/	2027-01-03T17:51:23.990Z	27		✓	None		Medium
isg	BHNzL1lyHlz9PdJlJ9wM5X5UGnedqAdqGJaKdyUQzxLJJJPGrXiXutE22lTKhF9i	.taobao.com	/	2026-06-18T07:12:14.000Z	67		✓	None		Medium
tfstk	gcz-bBVyTtXl9AQfBUjcKis8wCARSiVyh8P6-vDkA-eYt-mB-guov2ejnzDuZ4OLp-2tAJD3Z6eYn7n5a203kvegneqox4gLOWyUqDDhaDOzkRLHrTSzOe3n-OXGSNVya2uCIT1hJlDrTSMCi06yz3xsROXGoNVza2uQZkyU-KKj_xGSO0i5MEGET29BVJMjcfGMF2gQdsCxTxMIR2wQGshEhvgIRJMIe_H2NbLLq5WUdnVZHeTQkb6EC7Hxgjzxw0H17xLp4rh-2ANu5L-JAja0kcmDtGub_o2SMVQwFvq06yE_a1K-IuNZXlmDnn2TE-4xmuIeaxZYGlcbP1xqnoGL_qUVZnl4jXgbPldBRS38qcGbFLLQp820kmqRYQkbDSZicoWJ0YarOJoa-O8rFWNa7l0O7LM3m5ULvg-_SPpnkdDtt31AMH-EVjJ1lSsTaWNzljHGN0teYDcqMAfjDH-EjAlxIsupYHoYO	.taobao.com	/	2026-06-18T07:12:40.000Z	490		✓	None		Medium
existShop	MTc2NjIxNDc1OQ%3D%3D	.taobao.com	/	2026-01-03T07:12:39.000Z	29		✓	None		Medium
cancelledSubSites	empty	.taobao.com	/	2026-01-03T07:12:39.000Z	22		✓	None		Medium
cookie17	UUpgQy7YFH5fwgtw1w%3D%3D	.taobao.com	/	2026-01-03T07:12:39.000Z	32	✓	✓	None		Medium
tbcp	f=UUjZelvIm3yKMWVmyHkcuvsKYCY%3D	.taobao.com	/	2026-01-03T07:12:39.000Z	36		✓	None		Medium
_l_g_	Ug%3D%3D	.taobao.com	/	2026-01-03T07:12:39.000Z	13		✓	None		Medium
sg	%E5%8A%BF9b	.taobao.com	/	2026-01-03T07:12:39.000Z	13		✓	None		Medium
lc	V3pOY2vnJs7nI5PwwaBZ	.taobao.com	/	2026-01-19T07:12:39.000Z	22	✓	✓	None		Medium
xlly_s	1	.taobao.com	/	2025-12-22T01:50:58.000Z	7		✓	None		Medium
thw	cn	.taobao.com	/	2026-12-10T00:29:07.002Z	5					Medium
lid	%E5%AE%9A%E4%B9%89%E6%96%B0%E8%B6%8B%E5%8A%BF	.taobao.com	/	2026-12-20T07:12:39.000Z	48		✓	None		Medium"""

def parse_cookie_table(table_text):
    """解析Cookie表格数据"""
    cookies = []
    lines = table_text.strip().split('\n')
    
    for line in lines:
        parts = line.split('\t')
        if len(parts) >= 3:
            name = parts[0].strip()
            value = parts[1].strip()
            domain = parts[2].strip()
            path = parts[3].strip() if len(parts) > 3 else "/"
            
            if name and value:
                # 确保domain有点前缀
                if not domain.startswith('.') and domain != 'qn.taobao.com':
                    domain = '.' + domain
                
                cookie = {
                    "name": name,
                    "value": value,
                    "domain": domain,
                    "path": path,
                    "expires": -1,
                    "httpOnly": False,
                    "secure": True if 'qn.taobao.com' in domain else False,
                    "sameSite": "None" if 'secure' in line.lower() else "Lax"
                }
                cookies.append(cookie)
    
    return cookies

# 解析Cookie
print("=" * 60)
print("导入完整Cookie（包含QNWORKBENCH_SESSION）")
print("=" * 60)

cookies = parse_cookie_table(cookie_table)
print(f"\n成功解析 {len(cookies)} 个Cookie")

# 显示关键Cookie
print("\n关键Cookie:")
key_names = ['QNWORKBENCH_SESSION', 'cookie2', '_tb_token_', 'sgcookie', 'unb']
for cookie in cookies:
    if cookie['name'] in key_names:
        value_preview = cookie['value'][:50] + "..." if len(cookie['value']) > 50 else cookie['value']
        print(f"  [OK] {cookie['name']}: {value_preview}")

# 保存为storage_state格式
storage_state = {
    "cookies": cookies,
    "origins": []
}

# 保存到文件
with open("imported_cookies.json", 'w', encoding='utf-8') as f:
    json.dump(storage_state, f, ensure_ascii=False, indent=2)

print(f"\n[OK] 已保存到: imported_cookies.json")

# 立即测试
print("\n" + "=" * 60)
print("开始测试登录...")
print("=" * 60)

from playwright.sync_api import sync_playwright
import time

with sync_playwright() as p:
    # 启动浏览器
    try:
        browser = p.chromium.launch(headless=False, channel="chrome")
    except:
        browser = p.chromium.launch(headless=False)
    
    context = browser.new_context()
    page = context.new_page()
    
    # 先访问千牛域名（重要！）
    print("\n[1/3] 访问千牛工作台域名...")
    page.goto("https://qn.taobao.com")
    time.sleep(1)
    
    # 注入Cookie
    print("[2/3] 注入完整Cookie...")
    context.add_cookies(cookies)
    print(f"    已注入 {len(cookies)} 个Cookie")
    time.sleep(1)
    
    # 访问千牛查询页面
    print("[3/3] 访问千牛聊天记录查询页面...")
    page.goto("https://market.m.taobao.com/app/qn/im-history-search/index.html#/")
    time.sleep(3)
    
    # 检查登录状态
    print("\n" + "=" * 60)
    print("检查登录状态...")
    print("=" * 60)
    
    current_url = page.url
    print(f"当前URL: {current_url}")
    
    # 检查页面内容
    page_content = page.content()
    
    if "login" in current_url.lower():
        print("\n[FAIL] 结果: 仍需要登录")
    elif "session" in page_content.lower() or "过期" in page_content or "障碍" in page_content:
        print("\n[WARN] 结果: Session过期或服务异常")
        print("    可能原因：Cookie已过期或被淘宝检测")
    else:
        # 检查是否有查询界面元素
        try:
            if page.locator("text=员工账号").is_visible(timeout=3000):
                print("\n[SUCCESS] 成功！已登录！可以看到查询界面！")
            elif page.locator("text=查询").is_visible(timeout=3000):
                print("\n[SUCCESS] 成功！已登录！")
        except:
            print("\n[INFO] 页面加载完成，请手动查看浏览器确认登录状态")
    
    input("\n按回车关闭浏览器...")
    browser.close()

print("\n" + "=" * 60)
print("测试完成！")
print("=" * 60)
