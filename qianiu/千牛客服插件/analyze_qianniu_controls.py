"""
千牛控件树分析器
打印千牛工作台的完整控件结构
"""

from pywinauto import Desktop, Application
import time

def print_control_tree(control, depth=0, max_depth=15):
    """递归打印控件树"""
    if depth > max_depth:
        return
    
    try:
        indent = "  " * depth
        
        # 获取控件信息
        try:
            control_type = control.element_info.control_type
        except:
            control_type = "Unknown"
        
        try:
            name = control.window_text()
            if not name:
                name = "(无名称)"
        except:
            name = "(无法读取)"
        
        try:
            class_name = control.element_info.class_name
            if not class_name:
                class_name = ""
            else:
                class_name = f" [{class_name}]"
        except:
            class_name = ""
        
        # 打印当前控件
        print(f"{indent}[{depth}] {control_type}: {name}{class_name}")
        
        # 递归打印子控件
        try:
            children = control.children()
            for child in children:
                print_control_tree(child, depth + 1, max_depth)
        except:
            pass
            
    except Exception as e:
        pass

def analyze_qianniu():
    """分析千牛工作台的控件结构"""
    print("=" * 80)
    print("千牛控件树分析器")
    print("=" * 80)
    print("\n正在查找千牛窗口...\n")
    
    desktop = Desktop(backend="uia")
    windows = desktop.windows()
    
    # 查找千牛窗口
    qianniu_window = None
    for win in windows:
        try:
            title = win.window_text()
            if title and "千牛工作台" in title and "Antigravity" not in title:
                qianniu_window = win
                print(f"✓ 找到千牛窗口: {title}\n")
                break
        except:
            continue
    
    if not qianniu_window:
        print("✗ 未找到千牛工作台窗口")
        print("\n提示：请确保千牛已打开且未最小化")
        return
    
    print("=" * 80)
    print("控件树结构（深度限制15层）")
    print("=" * 80)
    print()
    
    # 打印控件树
    print_control_tree(qianniu_window, depth=0, max_depth=15)
    
    print("\n" + "=" * 80)
    print("分析完成！")
    print("=" * 80)
    
    # 统计各类型控件
    print("\n正在统计各类型控件数量...")
    
    control_types = {}
    
    def count_controls(control, depth=0):
        if depth > 20:
            return
        
        try:
            ctrl_type = control.element_info.control_type
            control_types[ctrl_type] = control_types.get(ctrl_type, 0) + 1
            
            for child in control.children():
                count_controls(child, depth + 1)
        except:
            pass
    
    count_controls(qianniu_window)
    
    print("\n控件类型统计:")
    for ctrl_type, count in sorted(control_types.items(), key=lambda x: x[1], reverse=True):
        print(f"  {ctrl_type}: {count} 个")
    
    print("\n提示：查看上面的控件树，找到客户列表的控件类型和名称")

if __name__ == "__main__":
    print("\n请确保千牛工作台已打开...\n")
    print("按回车开始分析...")
    input()
    
    analyze_qianniu()
    
    print("\n\n按回车退出...")
    input()
