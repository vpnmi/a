"""
千牛引擎 - BitBrowser 版本
使用 bitbrowser_api.py 封装打开已登录的浏览器窗口
"""

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
import json
import time
import sys
import os

# 添加项目根目录到路径
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bitbrowser_api import BitBrowserAPI

# 千牛查询页面
QUERY_PAGE_URL = "https://market.m.taobao.com/app/qn/im-history-search/index.html"

class QianniuEngineBit:
    def __init__(self, profile_seq=613):
        """
        初始化千牛引擎
        
        Args:
            profile_seq: BitBrowser 浏览器序号（不是ID）
        """
        self.profile_seq = profile_seq
        self.driver = None
        self.is_ready = False
        self.bit_api = BitBrowserAPI()
    
    def start_browser(self):
        """启动 BitBrowser 窗口"""
        print(f"[BitBrowser] 正在打开序号 {self.profile_seq} 的浏览器...")
        
        try:
            # 1. 通过序号获取浏览器ID
            seq_to_id = self.bit_api.get_seq_id_mapping(seqs=[self.profile_seq])
            
            if self.profile_seq not in seq_to_id:
                print(f"[Error] 未找到序号 {self.profile_seq} 对应的浏览器")
                return False
            
            browser_id = seq_to_id[self.profile_seq]
            print(f"[BitBrowser] 找到浏览器 ID: {browser_id[:20]}...")
            
            # 2. 打开浏览器
            open_result = self.bit_api.open_browser(browser_id)
            
            if not open_result or not open_result.get('success'):
                error_msg = open_result.get('msg') if open_result else '未知错误'
                print(f"[Error] 打开浏览器失败: {error_msg}")
                return False
            
            # 3. 获取连接信息
            data = open_result.get('data', {})
            http_url = data.get('http', '')  # 调试端口
            driver_path = data.get('driver', '')  # ChromeDriver 路径
            
            if not http_url:
                print(f"[Error] 未获取到调试端口")
                return False
            
            print(f"[BitBrowser] 浏览器已打开，调试端口: {http_url}")
            print(f"[BitBrowser] ChromeDriver 路径: {driver_path}")
            
            # 4. 连接到 BitBrowser 的 Chrome
            print(f"[Debug] 准备连接到 Chrome...")
            
            from selenium.webdriver.chrome.service import Service
            
            chrome_options = Options()
            debugger_address = http_url.replace('http://', '')
            print(f"[Debug] 调试地址: {debugger_address}")
            chrome_options.add_experimental_option("debuggerAddress", debugger_address)
            chrome_options.set_capability('goog:loggingPrefs', {'performance': 'ALL'})
            
            # 使用 BitBrowser 提供的 ChromeDriver（版本匹配）
            service = Service(executable_path=driver_path)
            
            print(f"[Debug] 正在创建 WebDriver...")
            self.driver = webdriver.Chrome(service=service, options=chrome_options)
            print(f"[Debug] WebDriver 创建成功！")
            
            # 5. 访问千牛查询页面
            print(f"[BitBrowser] 正在访问千牛查询页面...")
            self.driver.get(QUERY_PAGE_URL)
            time.sleep(3)
            
            print(f"[BitBrowser] 页面已加载: {self.driver.title}")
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
            customer_nick: 客户昵称（可选，如果指定则同时过滤客户）
        """
        if not self.driver:
            if not self.start_browser():
                return {"status": "error", "msg": "浏览器启动失败"}
        
        print(f"[Query] 正在查询员工: {staff_account}")
        if customer_nick:
            print(f"[Query] 同时过滤客户: {customer_nick}")
        
        try:
            # 1. 启用 CDP Network 监听
            print("[CDP] 启用网络监听...")
            self.driver.execute_cdp_cmd('Network.enable', {})
            
            # 2. 找到输入框（通常有2个：客户昵称 和 员工账号）
            inputs = self.driver.find_elements(By.CSS_SELECTOR, "input[placeholder='请输入']")
            if len(inputs) < 2:
                return {"status": "error", "msg": f"页面输入框数量不足，找到 {len(inputs)} 个"}
            
            # 第一个输入框：客户昵称
            customer_input = inputs[0]
            # 第二个输入框：员工账号
            staff_input = inputs[1]
            
            # 3. 输入查询内容
            if customer_nick:
                customer_input.clear()
                customer_input.send_keys(customer_nick)
            
            staff_input.clear()
            staff_input.send_keys(staff_account)
            time.sleep(0.5)
            
            # 4. 点击查询按钮
            query_btn = self.driver.find_element(By.XPATH, "//button[contains(., '查询')]")
            query_btn.click()
            
            print("[Query] 已点击查询，等待页面加载...")
            time.sleep(3)  # 等待客户列表加载
            
            # 6. 查找左侧客户列表
            print("[Query] 查找客户列表...")
            try:
                # 使用正确的选择器：.message-list-left > div
                customer_list_elements = self.driver.find_elements(By.CSS_SELECTOR, ".message-list-left > div")
                
                print(f"[Query] 找到 {len(customer_list_elements)} 个客户")
                
                # 如果找到客户列表，逐个点击查询
                if customer_list_elements and len(customer_list_elements) > 0:
                    # 限制最多查询前20个客户
                    max_customers = min(20, len(customer_list_elements))
                    print(f"[Query] 将查询前 {max_customers} 个客户的聊天记录...")
                    
                    for i in range(max_customers):
                        try:
                            # 重新获取列表（避免元素失效）
                            customer_items = self.driver.find_elements(By.CSS_SELECTOR, ".message-list-left > div")
                            
                            if i < len(customer_items):
                                customer_item = customer_items[i]
                                customer_text = customer_item.text.strip()
                                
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
            
            # 7. 启用 CDP Network 监听
            print("[CDP] 启用网络监听...")
            self.driver.execute_cdp_cmd('Network.enable', {})
            max_wait = 10
            start_time = time.time()
            all_messages = []  # 收集所有消息
            captured_request_ids = set()  # 记录已处理的请求ID
            
            while time.time() - start_time < max_wait:
                logs = self.driver.get_log('performance')
                
                for entry in logs:
                    try:
                        log_message = json.loads(entry['message'])['message']
                        method = log_message.get('method', '')
                        
                        if method == 'Network.responseReceived':
                            params = log_message.get('params', {})
                            response = params.get('response', {})
                            url = response.get('url', '')
                            
                            if 'message.list' in url or 'im.pass.message' in url:
                                request_id = params.get('requestId')
                                
                                # 避免重复处理同一个请求
                                if request_id in captured_request_ids:
                                    continue
                                
                                captured_request_ids.add(request_id)
                                print(f"[CDP] 捕获到聊天记录接口: {url[:100]}...")
                                
                                try:
                                    time.sleep(0.5)
                                    body_result = self.driver.execute_cdp_cmd(
                                        'Network.getResponseBody',
                                        {'requestId': request_id}
                                    )
                                    
                                    resp_body = body_result.get('body', '')
                                    if resp_body:
                                        print(f"[CDP] 成功获取响应体，长度: {len(resp_body)}")
                                        
                                        try:
                                            # 去掉 JSONP 包装
                                            import re
                                            jsonp_match = re.search(r'mtopjsonp\d+\((.*)\)$', resp_body.strip())
                                            if jsonp_match:
                                                json_str = jsonp_match.group(1)
                                                print(f"[CDP] 成功提取 JSONP 内容")
                                            else:
                                                json_str = resp_body
                                            
                                            data = json.loads(json_str)
                                            messages = self._parse_message_data(data)
                                            
                                            if messages:
                                                print(f"[Success] 本次解析到 {len(messages)} 条消息")
                                                all_messages.extend(messages)  # 累加消息
                                            else:
                                                print(f"[Warning] 响应体解析成功但未找到消息")
                                        except json.JSONDecodeError as e_json:
                                            print(f"[Warning] JSON 解析失败: {e_json}")
                                        except Exception as e_parse:
                                            print(f"[Warning] 解析失败: {e_parse}")
                                
                                except Exception as e_body:
                                    print(f"[Warning] 获取响应体失败: {e_body}")
                    
                    except Exception as e_log:
                        pass
                
                time.sleep(0.2)
            
            self.driver.execute_cdp_cmd('Network.disable', {})
            
            if all_messages:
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
    
    # ========== 暂时注释：查询客户消息功能 ==========
    # def 查询客户消息(self, customer_nick):
    #     """查询指定客户的聊天记录"""
    #     if not self.driver:
    #         if not self.start_browser():
    #             return {"status": "error", "msg": "浏览器启动失败"}
    #     
    #     print(f"[Query] 正在查询客户: {customer_nick}")
    #     
    #     try:
    #         # 1. 启用 CDP Network 监听（在查询前）
    #         print("[CDP] 启用网络监听...")
    #         self.driver.execute_cdp_cmd('Network.enable', {})
    #         
    #         # 2. 找到客户昵称输入框
    #         inputs = self.driver.find_elements(By.CSS_SELECTOR, "input[placeholder='请输入']")
    #         if not inputs:
    #             return {"status": "error", "msg": "未找到输入框"}
    #         
    #         customer_input = inputs[0]
    #         
    #         # 3. 输入客户昵称
    #         customer_input.clear()
    #         customer_input.send_keys(customer_nick)
    #         time.sleep(0.5)
    #         
    #         # 4. 点击查询按钮
    #         query_btn = self.driver.find_element(By.XPATH, "//button[contains(., '查询')]")
    #         query_btn.click()
    #         
    #         print("[Query] 已点击查询，等待 API 响应...")
    #         
    #         # 5. 等待并捕获 API 响应（实时监听）
    #         max_wait = 10  # 最多等待 10 秒
    #         start_time = time.time()
    #         messages = []
    #         
    #         while time.time() - start_time < max_wait:
    #             # 获取性能日志
    #             logs = self.driver.get_log('performance')
    #             
    #             for entry in logs:
    #                 try:
    #                     log_message = json.loads(entry['message'])['message']
    #                     method = log_message.get('method', '')
    #                     
    #                     # 监听响应接收事件
    #                     if method == 'Network.responseReceived':
    #                         params = log_message.get('params', {})
    #                         response = params.get('response', {})
    #                         url = response.get('url', '')
    #                         
    #                         # 检查是否是聊天记录接口
    #                         if 'message.list' in url or 'im.pass.message' in url:
    #                             request_id = params.get('requestId')
    #                             print(f"[CDP] 捕获到聊天记录接口: {url[:100]}...")
    #                             
    #                             # 立即获取响应体（趁还没过期）
    #                             try:
    #                                 time.sleep(0.5)  # 稍微等待响应体完全接收
    #                                 body_result = self.driver.execute_cdp_cmd(
    #                                     'Network.getResponseBody',
    #                                     {'requestId': request_id}
    #                                 )
    #                                 
    #                                 resp_body = body_result.get('body', '')
    #                                 if resp_body:
    #                                     print(f"[CDP] 成功获取响应体，长度: {len(resp_body)}")
    #                                     print(f"[Debug] 响应体前 200 字符: {resp_body[:200]}")
    #                                     
    #                                     try:
    #                                         # 去掉 JSONP 包装：mtopjsonpN({...})
    #                                         import re
    #                                         jsonp_match = re.search(r'mtopjsonp\d+\((.*)\)$', resp_body.strip())
    #                                         if jsonp_match:
    #                                             json_str = jsonp_match.group(1)
    #                                             print(f"[CDP] 成功提取 JSONP 内容")
    #                                         else:
    #                                             json_str = resp_body
    #                                         
    #                                         data = json.loads(json_str)
    #                                         messages = self._parse_message_data(data)
    #                                         
    #                                         if messages:
    #                                             print(f"[Success] 解析到 {len(messages)} 条消息")
    #                                             # 禁用网络监听
    #                                             self.driver.execute_cdp_cmd('Network.disable', {})
    #                                             return {"status": "success", "messages": messages}
    #                                         else:
    #                                             print(f"[Warning] 响应体解析成功但未找到消息")
    #                                             print(f"[Debug] 数据结构: {list(data.keys()) if isinstance(data, dict) else type(data)}")
    #                                     except json.JSONDecodeError as e_json:
    #                                         print(f"[Warning] JSON 解析失败: {e_json}")
    #                                     except Exception as e_parse:
    #                                         print(f"[Warning] 解析失败: {e_parse}")
    #                             
    #                             except Exception as e_body:
    #                                 print(f"[Warning] 获取响应体失败: {e_body}")
    #                 
    #                 except Exception as e_log:
    #                     pass
    #             
    #             time.sleep(0.2)  # 短暂等待，避免CPU占用过高
    #         
    #         # 禁用网络监听
    #         self.driver.execute_cdp_cmd('Network.disable', {})
    #         
    #         print("[Warning] 未捕获到聊天记录 API 响应")
    #         return {"status": "success", "messages": []}
    #         
    #     except Exception as e:
    #         print(f"[Error] 查询失败: {e}")
    #         import traceback
    #         traceback.print_exc()
    #         return {"status": "error", "msg": str(e)}
    # ========== 注释结束 ==========
    
    
    def _parse_message_data(self, data):
        """解析 API 返回的消息数据"""
        messages = []
        
        try:
            def find_messages(obj):
                if isinstance(obj, dict):
                    for key, value in obj.items():
                        # 添加 userMessages 到查找列表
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
                            "sender_nick": sender_nick,  # 发送者昵称
                            "receiver_nick": receiver_nick,  # 接收者昵称
                            "nick": sender_nick  # 兼容旧字段
                        })
        
        except Exception as e:
            print(f"[Warning] 解析消息失败: {e}")
            import traceback
            traceback.print_exc()
        
        return messages
    
    def close(self):
        """关闭浏览器"""
        if self.driver:
            self.driver.quit()

# 测试
if __name__ == "__main__":
    engine = QianniuEngineBit()
    engine.start_browser()
    
    input("按回车退出...")
    engine.close()
