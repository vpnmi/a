"""
千牛UI读取器 - 改进版
先激活窗口，等待加载，再查找TreeItem
"""

import uiautomation as auto
import time
from typing import List, Dict

class QianniuUIReaderV2:
    """千牛UI读取器 - 改进版"""
    
    def __init__(self):
        self.qianniu_window = None
        
    def find_and_activate_qianniu(self):
        """查找并激活千牛窗口"""
        try:
            print("[UI读取] 正在查找千牛窗口...")
            
            # 方法1：按标题查找
            window_titles = ["千牛工作台", "千牛", "Qianniu"]
            
            for title in window_titles:
                window = auto.WindowControl(searchDepth=1, RegexName=f".*{title}.*")
                if window.Exists(0, 0):
                    self.qianniu_window = window
                    print(f"[UI读取] 找到千牛窗口: {window.Name}")
                    
                    # 激活窗口
                    print("[UI读取] 激活窗口...")
                    window.SetFocus()
                    time.sleep(0.5)
                    
                    # 确保窗口在前台
                    try:
                        window.SetTopmost(True)
                        time.sleep(0.2)
                        window.SetTopmost(False)
                    except:
                        pass
                    
                    print("[UI读取] 窗口已激活")
                    return True
            
            # 方法2：遍历所有窗口
            print("[UI读取] 遍历所有窗口...")
            all_windows = auto.GetRootControl().GetChildren()
            
            for win in all_windows:
                win_name = win.Name if win.Name else ""
                if "千牛" in win_name or "qianniu" in win_name.lower():
                    self.qianniu_window = win
                    print(f"[UI读取] 找到千牛窗口: {win_name}")
                    
                    # 激活窗口
                    win.SetFocus()
                    time.sleep(0.5)
                    
                    print("[UI读取] 窗口已激活")
                    return True
            
            print("[UI读取] 未找到千牛窗口")
            return False
            
        except Exception as e:
            print(f"[UI读取] 查找窗口失败: {e}")
            return False
    
    def get_customer_list(self) -> List[Dict]:
        """
        从千牛客户端读取客户列表
        """
        if not self.qianniu_window:
            if not self.find_and_activate_qianniu():
                return []
        
        try:
            print("[UI读取] 等待UI加载...")
            time.sleep(1)  # 等待UI完全加载
            
            print("[UI读取] 开始查找TreeItem...")
            
            customers = []
            tree_items_found = []
            
            # 递归查找所有TreeItem
            def find_tree_items_recursive(control, depth=0, max_depth=30):
                """递归查找TreeItem"""
                if depth > max_depth:
                    return
                
                try:
                    control_type = control.ControlTypeName
                    
                    # 找到TreeItem
                    if control_type == "TreeItemControl":
                        name = control.Name
                        if name and len(name) > 0:
                            tree_items_found.append({
                                'control': control,
                                'name': name,
                                'depth': depth
                            })
                            print(f"  发现TreeItem: {name} (深度{depth})")
                    
                    # 递归子控件
                    children = control.GetChildren()
                    for child in children:
                        find_tree_items_recursive(child, depth + 1, max_depth)
                        
                except:
                    pass
            
            print("[UI读取] 递归查找TreeItem...")
            find_tree_items_recursive(self.qianniu_window)
            
            print(f"[UI读取] 找到 {len(tree_items_found)} 个TreeItem")
            
            # 提取客户信息
            seen_names = set()
            
            for item_info in tree_items_found:
                try:
                    name = item_info['name'].strip()
                    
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
                    
                    # 尝试获取更多信息
                    try:
                        control = item_info['control']
                        children = control.GetChildren()
                        
                        for child in children:
                            try:
                                child_name = child.Name if child.Name else ""
                                child_type = child.ControlTypeName
                                
                                # 时间
                                if ':' in child_name or '昨天' in child_name or '今天' in child_name:
                                    customer['time'] = child_name.strip()
                                
                                # 消息预览
                                elif len(child_name) > 0 and child_name != name:
                                    if 'Text' in child_type and len(customer['last_message']) == 0:
                                        customer['last_message'] = child_name.strip()[:100]
                            except:
                                continue
                    except:
                        pass
                    
                    customers.append(customer)
                    
                except Exception as e:
                    continue
            
            print(f"[UI读取] 成功提取 {len(customers)} 个客户")
            return customers
            
        except Exception as e:
            print(f"[UI读取] 读取失败: {e}")
            import traceback
            traceback.print_exc()
            return []


# 测试代码
if __name__ == "__main__":
    print("=" * 60)
    print("千牛UI读取器V2测试")
    print("=" * 60)
    print("\n请确保千牛客户端已打开...\n")
    
    reader = QianniuUIReaderV2()
    
    if reader.find_and_activate_qianniu():
        print("\n开始读取客户列表...\n")
        
        customers = reader.get_customer_list()
        
        if customers:
            print(f"\n成功读取到 {len(customers)} 个客户：\n")
            
            for i, customer in enumerate(customers, 1):
                print(f"[{i}] {customer['nick']}")
                if customer['last_message']:
                    print(f"    消息: {customer['last_message']}")
                if customer['time']:
                    print(f"    时间: {customer['time']}")
                print()
        else:
            print("未读取到客户数据")
    else:
        print("无法找到千牛窗口")
    
    input("\n按回车退出...")
