"""
千牛自动化 - 影刀RPA风格
使用pywinauto模拟鼠标点击和键盘输入，完全模拟人工操作
"""

import pywinauto
from pywinauto import Desktop, Application
from pywinauto.keyboard import send_keys
import time

class QianniuRPAAutomation:
    """影刀风格的千牛RPA自动化"""
    
    def __init__(self):
        self.desktop = Desktop(backend="uia")
        self.qianniu_app = None
        self.qianniu_window = None
        
    def connect_to_qianniu(self):
        """连接到千牛应用"""
        print("[RPA] 正在连接千牛...")
        
        try:
            # 查找千牛窗口
            windows = self.desktop.windows()
            
            for win in windows:
                try:
                    title = win.window_text()
                    if title and "千牛" in title:
                        self.qianniu_window = win
                        print(f"[RPA] ✓ 已连接到: {title}")
                        
                        # 激活窗口
                        win.set_focus()
                        time.sleep(0.5)
                        
                        return True
                except:
                    continue
            
            print("[RPA] ✗ 未找到千牛窗口")
            return False
            
        except Exception as e:
            print(f"[RPA] 连接失败: {e}")
            return False
    
    def find_customer_by_name(self, customer_name):
        """通过名称查找客户（影刀方式）"""
        print(f"[RPA] 正在查找客户: {customer_name}")
        
        try:
            # 方法1：查找TreeItem元素
            customers = self.qianniu_window.descendants(control_type="TreeItem", depth=30)
            
            for customer in customers:
                try:
                    name = customer.window_text()
                    if name and customer_name in name:
                        print(f"[RPA] ✓ 找到客户: {name}")
                        return customer
                except:
                    continue
            
            print(f"[RPA] ✗ 未找到客户: {customer_name}")
            return None
            
        except Exception as e:
            print(f"[RPA] 查找失败: {e}")
            return None
    
    def click_customer(self, customer_element):
        """点击客户（模拟鼠标点击）"""
        print("[RPA] 点击客户...")
        
        try:
            # 方法1：使用pywinauto的click
            customer_element.click_input()
            time.sleep(1)
            
            print("[RPA] ✓ 已点击客户")
            return True
            
        except Exception as e:
            print(f"[RPA] 点击失败: {e}")
            
            # 方法2：使用鼠标移动+点击
            try:
                rect = customer_element.rectangle()
                from pywinauto import mouse
                mouse.click(coords=(rect.mid_point().x, rect.mid_point().y))
                time.sleep(1)
                print("[RPA] ✓ 已通过坐标点击")
                return True
            except:
                return False
    
    def find_message_input(self):
        """查找消息输入框"""
        print("[RPA] 正在查找消息输入框...")
        
        try:
            # 查找Edit控件（输入框）
            edit_controls = self.qianniu_window.descendants(control_type="Edit", depth=30)
            
            for edit in edit_controls:
                try:
                    # 尝试判断是否是消息输入框
                    # 通常消息输入框会比较大
                    rect = edit.rectangle()
                    width = rect.width()
                    height = rect.height()
                    
                    if width > 200 and height > 50:
                        print(f"[RPA] ✓ 找到输入框 (大小: {width}x{height})")
                        return edit
                except:
                    continue
            
            print("[RPA] ✗ 未找到输入框")
            return None
            
        except Exception as e:
            print(f"[RPA] 查找失败: {e}")
            return None
    
    def send_message(self, message):
        """发送消息（影刀方式）"""
        print(f"[RPA] 正在发送消息: {message}")
        
        try:
            # 方法1：查找输入框并输入
            input_box = self.find_message_input()
            
            if input_box:
                # 点击输入框获得焦点
                input_box.click_input()
                time.sleep(0.3)
                
                # 清空现有内容
                send_keys("^a")  # Ctrl+A
                time.sleep(0.1)
                send_keys("{BACKSPACE}")
                time.sleep(0.3)
                
                # 输入消息
                input_box.type_keys(message, with_spaces=True)
                time.sleep(0.5)
                
                # 发送（Enter键）
                send_keys("{ENTER}")
                time.sleep(0.5)
                
                print("[RPA] ✓ 消息已发送")
                return True
            else:
                # 方法2：直接模拟键盘输入（假设焦点在输入框）
                print("[RPA] 尝试直接输入...")
                send_keys(message)
                time.sleep(0.5)
                send_keys("{ENTER}")
                print("[RPA] ✓ 已通过键盘发送")
                return True
                
        except Exception as e:
            print(f"[RPA] 发送失败: {e}")
            import traceback
            traceback.print_exc()
            return False
    
    def auto_reply_customer(self, customer_name, reply_message):
        """自动回复客户（完整流程）"""
        print("\n" + "=" * 60)
        print(f"[RPA自动化] 开始处理客户: {customer_name}")
        print("=" * 60)
        
        # 1. 连接千牛
        if not self.qianniu_window:
            if not self.connect_to_qianniu():
                return False
        
        # 2. 查找客户
        customer = self.find_customer_by_name(customer_name)
        if not customer:
            return False
        
        # 3. 点击客户
        if not self.click_customer(customer):
            return False
        
        # 4. 发送消息
        if not self.send_message(reply_message):
            return False
        
        print("\n[RPA自动化] ✓ 完成！")
        return True


# 测试代码
if __name__ == "__main__":
    print("=" * 60)
    print("千牛RPA自动化 - 影刀风格")
    print("=" * 60)
    print("\n请确保千牛已打开并已登录...\n")
    
    time.sleep(2)
    
    rpa = QianniuRPAAutomation()
    
    # 示例：自动回复客户
    customer_name = "定义新趋势"  # 替换为实际客户昵称
    reply_message = "您好！我是AI客服，有什么可以帮您？"
    
    print(f"\n准备自动回复客户: {customer_name}")
    print(f"回复内容: {reply_message}")
    print("\n按回车开始执行...")
    input()
    
    success = rpa.auto_reply_customer(customer_name, reply_message)
    
    if success:
        print("\n✓ 自动化任务完成！")
    else:
        print("\n✗ 自动化任务失败")
    
    input("\n按回车退出...")
