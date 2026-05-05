"""
千牛客户端UI自动化 - 直接读取客户列表
使用uiautomation直接从千牛客户端提取待回复客户
无需浏览器！更快更直接！
"""

import uiautomation as auto
import time
from datetime import datetime
from typing import List, Dict

class QianniuUIReader:
    """千牛UI读取器 - 直接从千牛客户端读取数据"""
    
    def __init__(self):
        self.qianniu_window = None
        
    def find_qianniu_window(self):
        """查找千牛主窗口"""
        try:
            print("[UI读取] 正在查找千牛窗口...")
            
            # 方法1：按窗口标题查找
            window_titles = [
                "千牛工作台",
                "千牛",
                "Qianniu"
            ]
            
            for title in window_titles:
                # 精确匹配
                window = auto.WindowControl(searchDepth=1, Name=title)
                if window.Exists(0, 0):
                    self.qianniu_window = window
                    print(f"[UI读取] 找到千牛窗口（精确匹配）: {title}")
                    return True
                
                # 模糊匹配（标题包含关键词）
                window = auto.WindowControl(searchDepth=1, RegexName=f".*{title}.*")
                if window.Exists(0, 0):
                    self.qianniu_window = window
                    print(f"[UI读取] 找到千牛窗口（模糊匹配）: {window.Name}")
                    return True
            
            # 方法2：遍历所有顶层窗口
            print("[UI读取] 尝试遍历所有窗口...")
            all_windows = auto.GetRootControl().GetChildren()
            for win in all_windows:
                win_name = win.Name if win.Name else ""
                if "千牛" in win_name or "qianniu" in win_name.lower():
                    self.qianniu_window = win
                    print(f"[UI读取] 找到千牛窗口（遍历）: {win_name}")
                    return True
            
            print("[UI读取] 未找到千牛窗口")
            print("[提示] 请确保：")
            print("  1. 千牛工作台已打开")
            print("  2. 千牛窗口没有最小化")
            return False
            
        except Exception as e:
            print(f"[UI读取] 查找窗口失败: {e}")
            return False
    
    def get_customer_list(self) -> List[Dict]:
        """
        从千牛客户端读取客户列表
        
        Returns:
            客户列表，每个客户包含：
            - nick: 客户昵称
            - last_message: 最后消息预览
            - time: 时间
            - unread: 是否未读
        """
        if not self.qianniu_window:
            if not self.find_qianniu_window():
                return []
        
        try:
            print("[UI读取] 正在读取客户列表...")
            
            customers = []
            
            # 新策略：直接查找所有TreeItem控件
            # TreeItem的Name就是客户昵称！
            
            print("[UI读取] 查找所有TreeItem控件...")
            
            # 方法1：使用FindAll查找所有TreeItem
            try:
                # 在窗口中查找所有TreeItem（深度搜索）
                tree_items = []
                
                def find_all_tree_items(control, depth=0):
                    """递归查找所有TreeItem"""
                    if depth > 25:
                        return
                    
                    try:
                        # 检查当前控件
                        if control.ControlTypeName == "TreeItemControl":
                            tree_items.append(control)
                        
                        # 递归子控件
                        for child in control.GetChildren():
                            find_all_tree_items(child, depth + 1)
                    except:
                        pass
                
                # 开始递归查找
                find_all_tree_items(self.qianniu_window)
                
                print(f"[UI读取] 找到 {len(tree_items)} 个TreeItem控件")
                
                # 提取客户信息
                for item in tree_items:
                    try:
                        # TreeItem的Name就是客户昵称
                        nick = item.Name
                        
                        if nick and len(nick) > 0 and nick.strip():
                            # 跳过明显不是客户昵称的（如"自定义"等系统节点）
                            if nick in ['自定义', '分组', '全部']:
                                continue
                            
                            customer_info = {
                                'nick': nick.strip(),
                                'last_message': '',
                                'time': '',
                                'unread': False
                            }
                            
                            # 尝试获取更多信息
                            try:
                                # 获取TreeItem的位置信息（可能包含未读标记）
                                rect = item.BoundingRectangle
                                
                                # 获取子控件（可能包含时间、消息预览）
                                children = item.GetChildren()
                                
                                for child in children:
                                    try:
                                        child_name = child.Name if child.Name else ""
                                        child_type = child.ControlTypeName
                                        
                                        # 时间检测
                                        if child_name and (':' in child_name or '昨天' in child_name or '今天' in child_name):
                                            customer_info['time'] = child_name.strip()
                                        
                                        # 消息预览
                                        elif child_name and len(child_name) > 0 and child_name != nick:
                                            if 'Text' in child_type and len(customer_info['last_message']) == 0:
                                                customer_info['last_message'] = child_name.strip()[:100]
                                        
                                        # 未读标记（数字或红点）
                                        if child_type == "TextControl" and child_name.strip().isdigit():
                                            customer_info['unread'] = True
                                    except:
                                        continue
                                        
                            except:
                                pass
                            
                            customers.append(customer_info)
                            
                    except Exception as e:
                        continue
                
                print(f"[UI读取] 成功提取 {len(customers)} 个客户")
                
                # 去重（根据昵称）
                seen_nicks = set()
                unique_customers = []
                for customer in customers:
                    if customer['nick'] not in seen_nicks:
                        seen_nicks.add(customer['nick'])
                        unique_customers.append(customer)
                
                print(f"[UI读取] 去重后剩余 {len(unique_customers)} 个客户")
                return unique_customers
                
            except Exception as e:
                print(f"[UI读取] 查找TreeItem失败: {e}")
                import traceback
                traceback.print_exc()
            
            return customers
            
        except Exception as e:
            print(f"[UI读取] 读取客户列表失败: {e}")
            import traceback
            traceback.print_exc()
            return []
    
    def _extract_customer_info(self, control, parent):
        """从控件提取客户信息"""
        try:
            info = {
                'nick': control.Name.strip(),
                'last_message': '',
                'time': '',
                'unread': False
            }
            
            # 尝试从兄弟控件或父控件获取更多信息
            # 1. 时间（通常在右侧）
            # 2. 消息预览（通常在下方）
            # 3. 未读标记（通常是红点或数字）
            
            siblings = parent.GetChildren() if parent else []
            for sibling in siblings:
                if sibling == control:
                    continue
                
                sibling_name = sibling.Name if sibling.Name else ""
                
                # 时间格式：HH:MM 或 昨天 今天等
                if ':' in sibling_name or '昨天' in sibling_name or '今天' in sibling_name:
                    info['time'] = sibling_name.strip()
                
                # 消息预览：通常较长的文本
                elif len(sibling_name) > 5 and len(sibling_name) < 100:
                    if not sibling_name.startswith('tb') and sibling_name != info['nick']:
                        info['last_message'] = sibling_name.strip()
            
            return info if info['nick'] else None
            
        except:
            return None
    
    def get_unread_customers(self) -> List[Dict]:
        """
        获取有未读消息的客户（待回复客户）
        这个方法更精确，只返回真正需要回复的客户
        """
        all_customers = self.get_customer_list()
        
        # TODO: 进一步过滤，只返回有未读标记的客户
        # 可以通过检测红点、数字标记等
        
        return all_customers


# 测试代码
if __name__ == "__main__":
    print("=" * 60)
    print("千牛UI读取器测试")
    print("=" * 60)
    print("\n请确保千牛客户端已打开...\n")
    
    reader = QianniuUIReader()
    
    if reader.find_qianniu_window():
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
            print("\n提示：可能需要调整控件查找逻辑")
            print("      请运行影刀或Inspect.exe查看千牛的UI结构")
    else:
        print("无法找到千牛窗口，请确保千牛已打开")
