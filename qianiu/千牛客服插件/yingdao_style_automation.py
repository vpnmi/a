"""
基于视频分析的影刀RPA复刻
根据提取的视频帧，理解并实现影刀的操作逻辑
"""

from pywinauto import Desktop
from pywinauto.keyboard import send_keys
from pywinauto import mouse
import time

class YingdaoStyleAutomation:
    """
    影刀风格的千牛自动化
    基于视频分析的完整实现
    """
    
    def __init__(self):
        self.desktop = Desktop(backend="uia")
        self.qianniu_window = None
        print("[影刀复刻] 初始化完成")
    
    def connect_qianniu(self):
        """步骤1：连接千牛窗口"""
        print("\n[步骤1] 连接千牛窗口...")
        
        windows = self.desktop.windows()
        for win in windows:
            try:
                title = win.window_text()
                if "千牛" in title:
                    self.qianniu_window = win
                    print(f"  ✓ 已连接: {title}")
                    
                    # 激活并置顶
                    win.set_focus()
                    time.sleep(0.5)
                    return True
            except:
                continue
        
        print("  ✗ 未找到千牛窗口")
        return False
    
    def get_all_customers(self):
        """步骤2：获取所有待回复客户列表"""
        print("\n[步骤2] 获取客户列表...")
        
        try:
            # 查找所有TreeItem（客户列表项）
            customers = self.qianniu_window.descendants(
                control_type="TreeItem",
                depth=30
            )
            
            customer_list = []
            for customer in customers:
                try:
                    name = customer.window_text()
                    if name and len(name) > 0:
                        # 过滤掉系统节点
                        if name not in ['自定义', '分组', '全部']:
                            customer_list.append({
                                'name': name,
                                'element': customer
                            })
                except:
                    continue
            
            print(f"  ✓ 找到 {len(customer_list)} 个客户")
            return customer_list
            
        except Exception as e:
            print(f"  ✗ 获取失败: {e}")
            return []
    
    def click_customer(self, customer_element, customer_name):
        """步骤3：点击选择客户"""
        print(f"\n[步骤3] 点击客户: {customer_name}")
        
        try:
            # 获取元素位置
            rect = customer_element.rectangle()
            
            # 计算点击位置（中心点）
            click_x = rect.mid_point().x
            click_y = rect.mid_point().y
            
            # 执行点击
            mouse.click(coords=(click_x, click_y))
            time.sleep(1)
            
            print(f"  ✓ 已点击位置: ({click_x}, {click_y})")
            return True
            
        except Exception as e:
            print(f"  ✗ 点击失败: {e}")
            return False
    
    def find_input_box(self):
        """步骤4：定位消息输入框"""
        print("\n[步骤4] 定位输入框...")
        
        try:
            # 方法1：查找Edit控件
            edit_controls = self.qianniu_window.descendants(
                control_type="Edit",
                depth=30
            )
            
            # 找到最大的Edit控件（通常是消息输入框）
            largest_edit = None
            max_area = 0
            
            for edit in edit_controls:
                try:
                    rect = edit.rectangle()
                    area = rect.width() * rect.height()
                    
                    if area > max_area and rect.width() > 200:
                        max_area = area
                        largest_edit = edit
                except:
                    continue
            
            if largest_edit:
                print(f"  ✓ 找到输入框")
                return largest_edit
            
            print("  ! 未找到输入框，将使用直接输入")
            return None
            
        except Exception as e:
            print(f"  ✗ 查找失败: {e}")
            return None
    
    def send_message(self, message, input_box=None):
        """步骤5：发送消息"""
        print(f"\n[步骤5] 发送消息: {message}")
        
        try:
            if input_box:
                # 方法1：通过输入框元素
                input_box.click_input()
                time.sleep(0.3)
                
                # 清空
                send_keys("^a")
                time.sleep(0.1)
                
                # 输入
                input_box.type_keys(message, with_spaces=True)
                time.sleep(0.5)
            else:
                # 方法2：直接键盘输入
                send_keys(message)
                time.sleep(0.5)
            
            # 发送（回车）
            send_keys("{ENTER}")
            time.sleep(0.5)
            
            print(f"  ✓ 消息已发送")
            return True
            
        except Exception as e:
            print(f"  ✗ 发送失败: {e}")
            return False
    
    def auto_reply_workflow(self, reply_message="您好！我是AI客服，有什么可以帮您？"):
        """完整自动回复工作流"""
        print("\n" + "=" * 60)
        print("[ 影刀风格自动化工作流 ]")
        print("=" * 60)
        
        # 步骤1：连接千牛
        if not self.connect_qianniu():
            return False
        
        # 步骤2：获取客户列表
        customers = self.get_all_customers()
        if not customers:
            print("\n未找到待回复客户")
            return False
        
        # 显示客户列表
        print(f"\n待回复客户列表:")
        for i, customer in enumerate(customers, 1):
            print(f"  {i}. {customer['name']}")
        
        # 步骤3-5：逐个回复
        success_count = 0
        for i, customer in enumerate(customers, 1):
            print(f"\n{'='*60}")
            print(f"处理客户 {i}/{len(customers)}: {customer['name']}")
            print(f"{'='*60}")
            
            # 点击客户
            if not self.click_customer(customer['element'], customer['name']):
                continue
            
            # 查找输入框
            input_box = self.find_input_box()
            
            # 发送消息
            if self.send_message(reply_message, input_box):
                success_count += 1
                print(f"  ✓ 第{i}个客户处理完成")
            
            # 间隔
            time.sleep(2)
        
        print(f"\n{'='*60}")
        print(f"[ 工作流完成 ]")
        print(f"成功回复: {success_count}/{len(customers)}")
        print(f"{'='*60}")
        
        return True


# 测试入口
if __name__ == "__main__":
    print("=" * 60)
    print("影刀风格千牛自动化 - 基于视频分析")
    print("=" * 60)
    print("\n请确保千牛已打开并已登录...")
    print("\n按回车开始自动化...")
    input()
    
    automation = YingdaoStyleAutomation()
    
    # 自定义回复消息
    reply_msg = "您好！我是AI智能客服，请问有什么可以帮您？"
    
    automation.auto_reply_workflow(reply_message=reply_msg)
    
    print("\n按回车退出...")
    input()
