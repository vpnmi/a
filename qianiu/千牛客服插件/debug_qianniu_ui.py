"""
千牛UI结构调试器
详细打印千牛窗口的完整控件树，找出TreeItem到底在哪！
"""

import uiautomation as auto
import time

def print_control_tree(control, depth=0, max_depth=30):
    """
    递归打印控件树
    """
    if depth > max_depth:
        return
    
    try:
        indent = "  " * depth
        
        # 获取控件信息
        control_type = control.ControlTypeName
        name = control.Name if control.Name else "(无名称)"
        auto_id = ""
        
        try:
            auto_id = control.AutomationId
            if auto_id:
                auto_id = f" [AutoId: {auto_id}]"
        except:
            pass
        
        # 打印当前控件
        print(f"{indent}[{depth}] {control_type}: {name}{auto_id}")
        
        # 如果是TreeItem，特别标记
        if "Tree" in control_type:
            print(f"{indent}    *** 发现Tree相关控件！类型: {control_type} ***")
        
        # 递归子控件
        try:
            children = control.GetChildren()
            for child in children:
                print_control_tree(child, depth + 1, max_depth)
        except:
            pass
            
    except Exception as e:
        print(f"{indent}[Error] {e}")

def find_qianniu_window():
    """查找千牛窗口"""
    print("=" * 80)
    print("千牛UI结构调试器")
    print("=" * 80)
    print("\n[1] 正在查找千牛窗口...")
    
    # 方法1：按标题查找
    window_titles = ["千牛工作台", "千牛", "Qianniu"]
    
    for title in window_titles:
        window = auto.WindowControl(searchDepth=1, RegexName=f".*{title}.*")
        if window.Exists(0, 0):
            print(f"[OK] 找到千牛窗口: {window.Name}\n")
            return window
    
    # 方法2：遍历所有窗口
    print("[2] 遍历所有顶层窗口...")
    all_windows = auto.GetRootControl().GetChildren()
    
    for i, win in enumerate(all_windows):
        win_name = win.Name if win.Name else ""
        if "千牛" in win_name or "qianniu" in win_name.lower():
            print(f"[OK] 找到千牛窗口: {win_name}\n")
            return win
    
    print("[FAIL] 未找到千牛窗口")
    return None

def analyze_qianniu_structure():
    """分析千牛窗口结构"""
    window = find_qianniu_window()
    
    if not window:
        print("\n请确保千牛工作台已打开且未最小化！")
        return
    
    print("=" * 80)
    print("开始打印窗口结构（这可能需要几秒钟...）")
    print("=" * 80)
    print()
    
    # 打印完整控件树（限制深度20层）
    print_control_tree(window, depth=0, max_depth=20)
    
    print("\n" + "=" * 80)
    print("结构打印完成！")
    print("=" * 80)
    
    # 尝试直接查找TreeItem
    print("\n[特殊测试] 尝试直接查找TreeItemControl...")
    
    count = 0
    def count_tree_items(control, depth=0):
        nonlocal count
        if depth > 25:
            return
        
        try:
            if control.ControlTypeName == "TreeItemControl":
                count += 1
                print(f"  发现TreeItem #{count}: {control.Name}")
            
            for child in control.GetChildren():
                count_tree_items(child, depth + 1)
        except:
            pass
    
    count_tree_items(window)
    print(f"\n总共找到 {count} 个TreeItemControl")
    
    # 尝试查找Tree控件
    print("\n[特殊测试] 尝试查找TreeControl...")
    
    tree_count = 0
    def find_trees(control, depth=0):
        nonlocal tree_count
        if depth > 25:
            return
        
        try:
            if control.ControlTypeName == "TreeControl":
                tree_count += 1
                print(f"  发现Tree #{tree_count}")
                print(f"    Name: {control.Name if control.Name else '(无)'}")
                print(f"    位置: {control.BoundingRectangle}")
                
                # 打印Tree的直接子项
                children = control.GetChildren()
                print(f"    子项数量: {len(children)}")
                for i, child in enumerate(children[:5]):  # 只显示前5个
                    print(f"      [{i}] {child.ControlTypeName}: {child.Name}")
            
            for child in control.GetChildren():
                find_trees(child, depth + 1)
        except:
            pass
    
    find_trees(window)
    print(f"\n总共找到 {tree_count} 个TreeControl")

if __name__ == "__main__":
    print("\n提示：这个脚本会打印大量信息，请耐心等待...\n")
    time.sleep(2)
    
    analyze_qianniu_structure()
    
    print("\n\n分析完成！请查看上面的输出，找到TreeItem和Tree控件的具体位置。")
    input("\n按回车键退出...")
