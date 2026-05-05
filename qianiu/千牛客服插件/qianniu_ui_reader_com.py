"""
千牛UI读取器 - 终极版
使用pywinauto的uia模块 - 这是最可靠的方式！
"""

from pywinauto import Desktop
from pywinauto.controls.uiawrapper import UIAWrapper
import time
from typing import List, Dict

class QianniuUIReaderFinal:
    """使用pywinauto.uia的千牛UI读取器 - 终极版"""
    
    def __init__(self):
        self.desktop = Desktop(backend="uia")
        self.qianniu_window = None
        
    def find_qianniu_window(self):
        """查找千牛窗口"""
        print("[UIA] 正在查找千牛窗口...")
        
        try:
            # 获取所有窗口
            windows = self.desktop.windows()
            
            for win in windows:
                try:
                    title = win.window_text()
                    if title and ("千牛" in title or "qianniu" in title.lower()):
                        self.qianniu_window = win
                        print(f"[UIA] 找到千牛窗口: {title}")
                        return True
                except:
                    continue
            
            print("[UIA] 未找到千牛窗口")
            return False
            
        except Exception as e:
            print(f"[UIA] 查找失败: {e}")
            return False
    
    def find_all_tree_items(self):
        """查找所有TreeItem"""
        if not self.qianniu_window:
            return []
        
        print("[UIA] 正在查找TreeItem...")
        
        tree_items = []
        
        try:
            # 使用pywinauto查找所有TreeItem类型的控件
            # control_type="TreeItem" 对应TreeItemControl
            items = self.qianniu_window.descendants(control_type="TreeItem", depth=30)
            
            print(f"[UIA] 找到 {len(items)} 个TreeItem")
            
            for item in items:
                try:
                    name = item.window_text()
                    if name and len(name) > 0:
                        tree_items.append({
                            'control': item,
                            'name': name
                        })
                        print(f"  发现TreeItem: {name}")
                except:
                    continue
            
            return tree_items
            
        except Exception as e:
            print(f"[UIA] 查找TreeItem失败: {e}")
            import traceback
            traceback.print_exc()
            return []
    
    def get_customer_list(self) -> List[Dict]:
        """获取客户列表"""
        if not self.qianniu_window:
            if not self.find_qianniu_window():
                return []
        
        print("[UIA] 开始读取客户列表...")
        
        tree_items = self.find_all_tree_items()
        
        customers = []
        seen_names = set()
        
        for item in tree_items:
            try:
                name = item['name'].strip()
                
                # 去重
                if name in seen_names:
                    continue
                
                # 跳过系统节点
                if name in ['自定义', '分组', '全部', '我的好友']:
                    continue
                
                seen_names.add(name)
                
                customer = {
                    'nick': name,
                    'last_message': '',
                    'time': '',
                    'unread': False
                }
                
                customers.append(customer)
                
            except Exception as e:
                continue
        
        print(f"[UIA] 成功提取 {len(customers)} 个客户")
        return customers


# 测试代码
if __name__ == "__main__":
    print("=" * 60)
    print("千牛UI读取器 - 终极版 (pywinauto.uia)")
    print("=" * 60)
    print("\n请确保千牛已打开...\n")
    
    time.sleep(2)
    
    try:
        reader = QianniuUIReaderFinal()
        
        if reader.find_qianniu_window():
            print("\n开始读取客户列表...\n")
            
            customers = reader.get_customer_list()
            
            if customers:
                print(f"\n✓ 成功读取到 {len(customers)} 个客户：\n")
                
                for i, customer in enumerate(customers, 1):
                    print(f"[{i}] {customer['nick']}")
            else:
                print("未读取到客户")
        else:
            print("无法找到千牛窗口")
            
    except Exception as e:
        print(f"\n[错误] {e}")
        import traceback
        traceback.print_exc()
    
    input("\n按回车退出...")

