"""
首次登录助手 - 手动登录后自动保存Cookie
运行这个脚本，在浏览器中手动登录一次，之后就能自动登录了
"""

from playwright.sync_api import sync_playwright
import os
import time

def first_login():
    """首次登录 - 手动登录后保存状态"""
    
    print("=" * 60)
    print("千牛首次登录助手")
    print("=" * 60)
    print("\n这个脚本会打开浏览器，请您手动登录千牛工作台")
    print("登录完成后，程序会自动保存登录状态")
    print("以后就不需要再次登录了！\n")
    
    input("按回车开始...")
    
    with sync_playwright() as p:
        # 启动浏览器
        print("\n[1/4] 正在启动Chrome浏览器...")
        
        try:
            browser = p.chromium.launch(
                headless=False,
                channel="chrome",  # 使用系统Chrome
                args=['--start-maximized']
            )
        except:
            print("系统未安装Chrome，使用Chromium...")
            browser = p.chromium.launch(
                headless=False,
                args=['--start-maximized']
            )
        
        # 创建context
        context = browser.new_context()
        page = context.new_page()
        
        # 访问千牛查询页面
        print("[2/4] 正在访问千牛查询页面...")
        page.goto("https://market.m.taobao.com/app/qn/im-history-search/index.html#/")
        
        print("\n" + "=" * 60)
        print("请在浏览器中完成以下操作：")
        print("=" * 60)
        print("1. 使用淘宝账号登录")
        print("2. 完成安全验证（如果有）")
        print("3. 等待页面完全加载")
        print("4. 确保能看到千牛聊天记录查询页面")
        print("=" * 60)
        
        input("\n登录完成后，按回车继续...")
        
        # 保存登录状态
        print("\n[3/4] 正在保存登录状态...")
        
        # 保存storage_state（包含Cookie、localStorage等）
        context.storage_state(path="qianniu_login_state.json")
        print("✓ 登录状态已保存到: qianniu_login_state.json")
        
        # 也保存一份到imported_cookies.json（兼容现有代码）
        import json
        with open("qianniu_login_state.json", 'r', encoding='utf-8') as f:
            state = json.load(f)
        
        with open("imported_cookies.json", 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        
        print("✓ Cookie已同步到: imported_cookies.json")
        
        print("\n[4/4] 验证登录状态...")
        # 刷新页面测试
        page.reload()
        time.sleep(2)
        
        current_url = page.url
        if "login" not in current_url.lower():
            print("\n" + "=" * 60)
            print("✓ 登录成功！")
            print("=" * 60)
            print("\n下次运行程序时，将自动使用保存的登录状态")
            print("无需再次登录！")
        else:
            print("\n⚠️ 登录可能失败，请重试")
        
        input("\n按回车关闭浏览器...")
        browser.close()

if __name__ == "__main__":
    first_login()
