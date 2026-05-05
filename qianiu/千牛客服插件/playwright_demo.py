"""
Playwright 简单演示
对比Selenium，看看有多简洁
"""

from playwright.sync_api import sync_playwright
import time

def playwright_demo():
    """Playwright基础演示"""
    print("=" * 60)
    print("Playwright 演示 - 自动化千牛查询")
    print("=" * 60)
    
    with sync_playwright() as p:
        # 1. 启动浏览器（使用系统Chrome）
        print("\n[Step 1] 启动浏览器...")
        browser = p.chromium.launch_persistent_context(
            user_data_dir="./chrome_profile_playwright",  # Cookie存储目录
            headless=False,  # 可视化模式（可以看到浏览器操作）
            channel="chrome",  # 使用系统安装的Chrome
            args=[
                '--start-maximized',  # 最大化窗口
            ]
        )
        
        page = browser.new_page()
        
        # 2. 访问千牛查询页面
        print("[Step 2] 访问千牛查询页面...")
        page.goto("https://market.m.taobao.com/app/qn/im-history-search/index.html")
        
        # 检查是否需要登录
        if "login" in page.url:
            print("\n⚠️  检测到未登录！")
            print("请在打开的浏览器窗口中手动登录...")
            input("登录完成后，按回车继续...")
            
            # 保存登录状态（下次自动登录）
            browser.storage_state(path="qianniu_session_playwright.json")
            print("✅ 登录状态已保存！下次无需登录")
            
            # 重新访问查询页面
            page.goto("https://market.m.taobao.com/app/qn/im-history-search/index.html")
        
        print("[Step 3] 页面加载完成！")
        print(f"当前页面标题: {page.title()}")
        
        # 3. 设置网络监听（拦截聊天记录API）
        print("\n[Step 4] 设置网络监听...")
        captured_responses = []
        
        def handle_response(response):
            """处理网络响应"""
            if "message.list" in response.url or "im.pass.message" in response.url:
                print(f"  ✅ 捕获到API: {response.url[:80]}...")
                captured_responses.append(response)
        
        page.on("response", handle_response)
        
        # 4. 执行查询
        print("\n[Step 5] 执行查询...")
        try:
            # 找到输入框（Playwright会自动等待）
            inputs = page.locator("input[placeholder='请输入']")
            count = inputs.count()
            print(f"  找到 {count} 个输入框")
            
            if count >= 2:
                # 第二个输入框是员工账号
                staff_input = inputs.nth(1)
                staff_input.fill("定义新趋势")  # 自动清空+输入
                print("  ✅ 已输入员工账号")
                
                # 点击查询按钮
                query_btn = page.locator("button:has-text('查询')")
                query_btn.click()
                print("  ✅ 已点击查询按钮")
                
                # 等待响应（Playwright会自动等待）
                print("\n[Step 6] 等待API响应...")
                page.wait_for_timeout(3000)  # 等待3秒
                
                # 7. 查看结果
                print(f"\n[Success] 捕获到 {len(captured_responses)} 个API响应")
                
                if captured_responses:
                    print("\n开始解析数据...")
                    all_messages = []
                    
                    for i, resp in enumerate(captured_responses, 1):
                        try:
                            data = resp.json()  # 直接获取JSON！
                            print(f"  响应 {i}: 数据大小 {len(str(data))} 字符")
                            
                            # 这里可以解析消息（使用原有的_parse_message_data）
                            # messages = self._parse_message_data(data)
                            # all_messages.extend(messages)
                            
                        except Exception as e:
                            print(f"  响应 {i}: 解析失败 - {e}")
                    
                    print(f"\n✅ 演示完成！")
                else:
                    print("\n⚠️  未捕获到API响应，可能需要调整选择器")
            else:
                print(f"  ❌ 输入框数量不足（找到{count}个，需要2个）")
        
        except Exception as e:
            print(f"  ❌ 查询失败: {e}")
        
        # 8. 保持浏览器打开，供查看
        print("\n" + "=" * 60)
        print("浏览器将保持打开状态")
        input("按回车关闭浏览器...")
        
        browser.close()
        print("✅ 浏览器已关闭")


def selenium_vs_playwright():
    """对比Selenium和Playwright的代码量"""
    
    print("\n" + "=" * 60)
    print("代码量对比")
    print("=" * 60)
    
    selenium_code = """
# Selenium + BitBrowser 代码量
api = BitBrowserAPI()
seq_to_id = api.get_seq_id_mapping([613])
browser_id = seq_to_id[613]
result = api.open_browser(browser_id)
http_url = result['data']['http']
debugger_address = http_url.replace('http://', '')
chrome_options = Options()
chrome_options.add_experimental_option("debuggerAddress", debugger_address)
chrome_options.set_capability('goog:loggingPrefs', {'performance': 'ALL'})
service = Service(executable_path=driver_path)
driver = webdriver.Chrome(service=service, options=chrome_options)
driver.get(QUERY_PAGE_URL)
time.sleep(3)
... (共约100行)
    """
    
    playwright_code = """
# Playwright 代码量
with sync_playwright() as p:
    browser = p.chromium.launch_persistent_context(
        user_data_dir="./chrome_profile",
        headless=False
    )
    page = browser.new_page()
    page.goto(QUERY_PAGE_URL)
... (共约30行)
    """
    
    print("\n🔴 Selenium + BitBrowser:")
    print(f"   核心代码: ~100行")
    print(f"   等待时间: 手动 time.sleep()")
    print(f"   网络拦截: CDP + 性能日志解析")
    print(f"   Cookie管理: 依赖BitBrowser")
    
    print("\n🟢 Playwright:")
    print(f"   核心代码: ~30行 (减少70%)")
    print(f"   等待时间: 自动智能等待")
    print(f"   网络拦截: page.on('response')")
    print(f"   Cookie管理: 自动保存/加载")
    
    print("\n💡 结论: Playwright代码量减少70%，更稳定、更快速！")


if __name__ == "__main__":
    print("""
╔══════════════════════════════════════════════════════════╗
║          Playwright 演示程序                             ║
║                                                          ║
║  功能: 演示如何用Playwright自动化千牛查询                  ║
║  对比: 比Selenium更简洁、更强大                           ║
╚══════════════════════════════════════════════════════════╝
    """)
    
    print("\n请选择:")
    print("1. 运行Playwright演示（需要先安装: pip install playwright）")
    print("2. 查看代码量对比")
    print("3. 退出")
    
    choice = input("\n请输入选项 (1/2/3): ").strip()
    
    if choice == "1":
        try:
            playwright_demo()
        except ImportError:
            print("\n❌ 错误: 未安装Playwright")
            print("\n请先运行:")
            print("  pip install playwright")
            print("  playwright install chromium")
    elif choice == "2":
        selenium_vs_playwright()
    else:
        print("\n再见！")
