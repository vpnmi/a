"""
千牛引擎 - Playwright 版本
使用 Playwright 内嵌浏览器，无需 BitBrowser
功能：登录淘宝，抓取千牛聊天记录
"""

from playwright.sync_api import sync_playwright
import json
import time
import os
import sys

# 千牛查询页面
QUERY_PAGE_URL = "https://market.m.taobao.com/app/qn/im-history-search/index.html"

class QianniuEnginePlaywright:
    def __init__(self, profile_dir="./chrome_profile_qianniu", session_file="qianniu_session.json"):
        """
        初始化千牛引擎
        
        Args:
            profile_dir: Chrome用户数据目录（保存Cookie）
            session_file: 登录状态保存文件
        """
        self.profile_dir = os.path.abspath(profile_dir)
        self.session_file = session_file
        self.playwright = None
        self.browser = None
        self.context = None
        self.page = None
        self.is_ready = False
    
    def start_browser(self):
        """启动浏览器"""
        print(f"[Playwright] 正在启动内嵌浏览器...")
        print(f"[Playwright] Cookie目录: {self.profile_dir}")
        
        try:
            # 1. 启动Playwright
            self.playwright = sync_playwright().start()
            
            # 2. 检查是否有导入的Cookie
            imported_cookie_file = "imported_cookies.json"
            storage_state_file = None
            
            if os.path.exists(imported_cookie_file):
                print(f"[Cookie] 检测到导入的Cookie文件: {imported_cookie_file}")
                storage_state_file = imported_cookie_file
            
            # 3. 尝试启动浏览器（优先使用系统Chrome，否则使用Playwright自带的Chromium）
            print("[Playwright] 正在启动浏览器...")
            
            # 构建启动参数
            launch_args = {
                'user_data_dir': self.profile_dir,
                'headless': False,
                'args': ['--start-maximized'],
                'chromium_sandbox': False,
            }
            
            # 如果有导入的Cookie，使用storage_state加载
            # 注意：storage_state和user_data_dir不能同时使用，所以要换方式
            if storage_state_file:
                # 不使用user_data_dir，改用storage_state
                print("[Cookie] 使用导入的Cookie启动浏览器...")
                launch_args = {
                   'headless': False,
                    'args': ['--start-maximized'],
                    'chromium_sandbox': False,
                }
            
            # 尝试使用系统Chrome
            try:
                print("[Playwright] 尝试使用系统Chrome浏览器...")
                
                if storage_state_file:
                    # 使用导入的Cookie - 普通浏览器模式
                    self.browser = self.playwright.chromium.launch(
                        headless=False,
                        channel="chrome",
                        args=['--start-maximized'],
                    )
                    # 创建普通context（不使用persistent，这样可以注入Cookie）
                    self.context = self.browser.new_context()
                else:
                    # 使用persistent_context（保存Cookie到profile_dir）
                    self.context = self.playwright.chromium.launch_persistent_context(
                        user_data_dir=self.profile_dir,
                        headless=False,
                        channel="chrome",
                        args=['--start-maximized'],
                        chromium_sandbox=False,
                    )
                
                print("[Success] 使用系统Chrome浏览器")
                if storage_state_file:
                    print("[Info] 准备注入导入的Cookie")
                    
            except Exception as e_chrome:
                # 系统没有Chrome，使用Playwright自带的Chromium
                print(f"[Info] 系统未安装Chrome，使用Playwright内置Chromium浏览器")
                print(f"[Debug] Chrome启动失败: {e_chrome}")
                
                # 首次使用需要安装Chromium
                print("[Playwright] 正在检查Chromium浏览器...")
                try:
                    # 尝试启动Chromium
                    if storage_state_file:
                        self.browser = self.playwright.chromium.launch(
                            headless=False,
                            args=['--start-maximized'],
                        )
                        self.context = self.browser.new_context()
                    else:
                        self.context = self.playwright.chromium.launch_persistent_context(
                            user_data_dir=self.profile_dir,
                            headless=False,
                            args=['--start-maximized'],
                            chromium_sandbox=False,
                        )
                    print("[Success] 使用Playwright内置Chromium浏览器")
                    if storage_state_file:
                        print("[Info] 准备注入导入的Cookie")
                except Exception as e_chromium:
                    print(f"[Error] Chromium启动失败: {e_chromium}")
                    print("\n请运行以下命令安装Playwright浏览器:")
                    print("  playwright install chromium")
                    raise
            
            # 设置超时时间
            self.context.set_default_timeout(30000)  # 30秒
            
            # 3. 创建新页面
            self.page = self.context.new_page()
            
            # 3.5. 如果有导入的Cookie，先访问域名再注入Cookie
            if storage_state_file and os.path.exists(storage_state_file):
                try:
                    print("[Cookie] 正在注入导入的Cookie...")
                    
                    # 先访问淘宝主页（建立域名上下文）
                    self.page.goto("https://www.taobao.com")
                    
                    # 读取Cookie文件
                    import json
                    with open(storage_state_file, 'r', encoding='utf-8') as f:
                        storage_state = json.load(f)
                    
                    # 提取cookies
                    if 'cookies' in storage_state:
                        cookies = storage_state['cookies']
                    else:
                        cookies = storage_state  # 直接是cookies数组
                    
                    # 注入cookies到context
                    self.context.add_cookies(cookies)
                    print(f"[Success] 成功注入 {len(cookies)} 个Cookie")
                    
                    # 等待一下让Cookie生效
                    time.sleep(1)
                    
                except Exception as e_cookie:
                    print(f"[Warning] Cookie注入失败: {e_cookie}")
                    print("将尝试正常访问页面...")
            
            # 4. 访问千牛查询页面
            print(f"[Playwright] 正在访问千牛查询页面...")
            self.page.goto(QUERY_PAGE_URL)
            
            # 5. 检查是否需要登录
            current_url = self.page.url
            print(f"[Playwright] 当前URL: {current_url}")
            
            if "login" in current_url.lower() or "session" in self.page.content().lower():
                # 检查页面内容是否包含"登录"或"session"
                page_text = self.page.content().lower()
                
                if "登录" in page_text or "session" in page_text or "过期" in page_text:
                    print("\n" + "=" * 60)
                    print("⚠️  检测到未登录或Cookie已过期！")
                    print("=" * 60)
                    print("\n可能的原因：")
                    print("1. 导入的Cookie已过期")
                    print("2. Cookie格式不正确")
                    print("3. 缺少关键Cookie")
                    print("\n请在打开的浏览器窗口中手动登录淘宝账号...")
                    print("登录完成后，请关闭登录页面或等待自动跳转")
                    input("\n登录完成后，按回车继续...")
                    
                    # 保存新的登录状态
                    print("[Playwright] 保存新的登录状态...")
                    self.context.storage_state(path=self.session_file)
                    
                    # 同时更新imported_cookies.json（保持同步）
                    try:
                        import shutil
                        shutil.copy(self.session_file, "imported_cookies.json")
                        print(f"[Success] 登录状态已保存并同步")
                    except:
                        pass
                    
                    print(f"[Success] 登录状态已保存到: {self.session_file}")
                    print("下次启动将自动登录！")
                    
                    # 重新访问查询页面
                    print("\n[Playwright] 重新访问千牛查询页面...")
                    self.page.goto(QUERY_PAGE_URL)
                    time.sleep(2)
                else:
                    print("[Success] 已登录状态！")
                    
                    # 登录成功也保存一次Cookie（重要！）
                    print("[Auto-Save] 自动保存当前登录状态...")
                    self.context.storage_state(path=self.session_file)
                    try:
                        import shutil
                        shutil.copy(self.session_file, "imported_cookies.json")
                    except:
                        pass
            else:
                print("[Success] 已登录状态！")
                
                # 登录成功保存Cookie
                print("[Auto-Save] 自动保存当前登录状态...")
                self.context.storage_state(path=self.session_file)
                try:
                    import shutil
                    shutil.copy(self.session_file, "imported_cookies.json")
                except:
                    pass
            
            # 6. 验证页面加载
            print(f"[Playwright] 页面已加载: {self.page.title()}")
            self.is_ready = True
            return True
            
        except Exception as e:
            print(f"[Error] 启动失败: {e}")
            import traceback
            traceback.print_exc()
            return False
    
    def 查询员工消息(self, staff_account, customer_nick=""):
        """
        查询指定员工的聊天记录
        
        Args:
            staff_account: 员工账号
            customer_nick: 客户昵称（可选）
        """
        if not self.page:
            if not self.start_browser():
                return {"status": "error", "msg": "浏览器启动失败"}
        
        print(f"[Query] 正在查询员工: {staff_account}")
        if customer_nick:
            print(f"[Query] 同时过滤客户: {customer_nick}")
        
        try:
            # 1. 设置网络响应监听器
            print("[CDP] 设置网络响应监听器...")
            captured_responses = []
            
            def handle_response(response):
                """处理网络响应"""
                url = response.url
                if 'message.list' in url or 'im.pass.message' in url:
                    print(f"[CDP] 捕获到聊天记录接口: {url[:80]}...")
                    captured_responses.append(response)
            
            # 绑定响应监听器
            self.page.on("response", handle_response)
            
            # 2. 找到输入框
            print("[Query] 查找输入框...")
            inputs = self.page.locator("input[placeholder='请输入']")
            input_count = inputs.count()
            
            if input_count < 2:
                return {"status": "error", "msg": f"页面输入框数量不足，找到 {input_count} 个"}
            
            print(f"[Query] 找到 {input_count} 个输入框")
            
            # 第一个输入框：客户昵称
            customer_input = inputs.nth(0)
            # 第二个输入框：员工账号
            staff_input = inputs.nth(1)
            
            # 3. 输入查询内容
            if customer_nick:
                print(f"[Query] 输入客户昵称: {customer_nick}")
                customer_input.fill(customer_nick)
            
            print(f"[Query] 输入员工账号: {staff_account}")
            staff_input.fill(staff_account)
            time.sleep(0.5)
            
            # 4. 点击查询按钮
            print("[Query] 点击查询按钮...")
            query_btn = self.page.locator("button:has-text('查询')")
            query_btn.click()
            
            print("[Query] 已点击查询，等待页面加载...")
            time.sleep(3)  # 等待客户列表加载
            
            # 5. 查找并点击客户列表
            print("[Query] 查找客户列表...")
            try:
                # 查找客户列表元素
                customer_list = self.page.locator(".message-list-left > div")
                customer_count = customer_list.count()
                
                print(f"[Query] 找到 {customer_count} 个客户")
                
                if customer_count > 0:
                    # 限制最多查询前20个客户
                    max_customers = min(20, customer_count)
                    print(f"[Query] 将查询前 {max_customers} 个客户的聊天记录...")
                    
                    for i in range(max_customers):
                        try:
                            # 重新获取列表（避免元素失效）
                            customer_items = self.page.locator(".message-list-left > div")
                            
                            if i < customer_items.count():
                                customer_item = customer_items.nth(i)
                                customer_text = customer_item.text_content().strip()
                                
                                print(f"[Query] 点击客户 [{i+1}/{max_customers}]: {customer_text}")
                                customer_item.click()
                                time.sleep(1.5)  # 等待右侧聊天记录加载
                        except Exception as e_click:
                            print(f"[Warning] 点击客户 {i+1} 失败: {e_click}")
                            continue
                else:
                    print("[Query] 未找到客户列表")
                    
            except Exception as e_list:
                print(f"[Warning] 查找客户列表失败: {e_list}")
            
            # 6. 等待所有响应
            print("[CDP] 等待API响应...")
            time.sleep(2)  # 再等待一会儿
            
            # 7. 解析捕获的响应
            all_messages = []
            
            if captured_responses:
                print(f"[Success] 捕获到 {len(captured_responses)} 个API响应")
                
                for i, response in enumerate(captured_responses, 1):
                    try:
                        print(f"[Parse] 解析响应 {i}/{len(captured_responses)}...")
                        
                        # 获取响应体
                        resp_text = response.text()
                        
                        if resp_text:
                            # 去掉 JSONP 包装
                            import re
                            jsonp_match = re.search(r'mtopjsonp\d+\((.*)\)$', resp_text.strip())
                            if jsonp_match:
                                json_str = jsonp_match.group(1)
                                print(f"[Parse] 成功提取 JSONP 内容")
                            else:
                                json_str = resp_text
                            
                            # 解析JSON
                            data = json.loads(json_str)
                            messages = self._parse_message_data(data)
                            
                            if messages:
                                print(f"[Success] 本次解析到 {len(messages)} 条消息")
                                all_messages.extend(messages)
                            else:
                                print(f"[Warning] 响应体解析成功但未找到消息")
                    except Exception as e_parse:
                        print(f"[Warning] 解析响应 {i} 失败: {e_parse}")
                
                print(f"[Success] 总共解析到 {len(all_messages)} 条消息")
                return {"status": "success", "messages": all_messages}
            else:
                print("[Warning] 未捕获到聊天记录 API 响应")
                return {"status": "success", "messages": []}
            
        except Exception as e:
            print(f"[Error] 查询失败: {e}")
            import traceback
            traceback.print_exc()
            return {"status": "error", "msg": str(e)}
        finally:
            # 移除响应监听器
            if self.page:
                self.page.remove_listener("response", handle_response)
    
    def _parse_message_data(self, data):
        """解析 API 返回的消息数据"""
        messages = []
        
        try:
            def find_messages(obj):
                if isinstance(obj, dict):
                    for key, value in obj.items():
                        if key in ['messages', 'msgList', 'userMessages', 'list']:
                            if isinstance(value, list):
                                return value
                        result = find_messages(value)
                        if result:
                            return result
                elif isinstance(obj, list):
                    for item in obj:
                        result = find_messages(item)
                        if result:
                            return result
                return None
            
            msg_list = find_messages(data)
            
            if msg_list:
                print(f"[Parse] 找到 {len(msg_list)} 条原始消息")
                for msg in msg_list:
                    if isinstance(msg, dict):
                        # content 字段是 JSON 字符串，需要解析
                        content_str = msg.get('content', '')
                        message_text = ''
                        
                        try:
                            if content_str:
                                content_obj = json.loads(content_str)
                                message_text = content_obj.get('text', '')
                        except:
                            message_text = content_str
                        
                        # 从 extMap 获取发送者和接收者信息
                        ext_map = msg.get('extMap', {})
                        sender_nick = ext_map.get('sender_nick', '')
                        receiver_nick = ext_map.get('receiver_nick', '')
                        
                        # 判断是客服还是客户
                        is_staff = '定义新趋势' in sender_nick
                        
                        messages.append({
                            "content": message_text,
                            "timestamp": msg.get('sendTime', ''),
                            "sender": "staff" if is_staff else "customer",
                            "sender_nick": sender_nick,
                            "receiver_nick": receiver_nick,
                            "nick": sender_nick  # 兼容旧字段
                        })
        
        except Exception as e:
            print(f"[Warning] 解析消息失败: {e}")
            import traceback
            traceback.print_exc()
        
        return messages
    
    def close(self):
        """关闭浏览器"""
        print("[Playwright] 正在关闭浏览器...")
        if self.context:
            self.context.close()
        if self.playwright:
            self.playwright.stop()
        print("[Success] 浏览器已关闭")


# 测试
if __name__ == "__main__":
    print("=" * 60)
    print("千牛引擎 - Playwright 版本测试")
    print("=" * 60)
    
    engine = QianniuEnginePlaywright()
    
    # 测试启动
    if engine.start_browser():
        print("\n浏览器启动成功！")
        print("你可以在打开的浏览器中查看页面")
        
        input("\n按回车关闭浏览器...")
        engine.close()
    else:
        print("\n浏览器启动失败！")
