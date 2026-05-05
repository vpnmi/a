"""
列出所有窗口 - 帮助找到真正的千牛工作台
"""

from pywinauto import Desktop
import time

def list_all_windows():
    """列出所有顶层窗口"""
    print("=" * 80)
    print("所有打开的窗口列表")
    print("=" * 80)
    print()
    
    desktop = Desktop(backend="uia")
    windows = desktop.windows()
    
    print(f"找到 {len(windows)} 个窗口:\n")
    
    qianniu_windows = []
    
    for i, win in enumerate(windows, 1):
        try:
            title = win.window_text()
            if not title:
                title = "(无标题)"
            
            # 检查是否包含"千牛"
            is_qianniu = "千牛" in title and "Antigravity" not in title
            
            marker = "  ★ 千牛工作台!" if is_qianniu else ""
            
            print(f"[{i:2d}] {title}{marker}")
            
            if is_qianniu:
                qianniu_windows.append((i, title, win))
                
        except:
            print(f"[{i:2d}] (无法读取)")
    
    print("\n" + "=" * 80)
    
    if qianniu_windows:
        print(f"\n找到 {len(qianniu_windows)} 个千牛相关窗口:")
        for idx, title, win in qianniu_windows:
            print(f"  [{idx}] {title}")
        
        # 尝试读取第一个千牛窗口的控件
        print(f"\n正在分析第一个千牛窗口的控件结构...")
        first_qianniu = qianniu_windows[0][2]
        
        try:
            # 查找TreeItem
            tree_items = first_qianniu.descendants(control_type="TreeItem", depth=20)
            print(f"  找到 {len(tree_items)} 个TreeItem控件")
            
            if len(tree_items) > 0:
                print(f"\n  前5个TreeItem:")
                for i, item in enumerate(tree_items[:5], 1):
                    try:
                        name = item.window_text()
                        print(f"    {i}. {name}")
                    except:
                        print(f"    {i}. (无法读取)")
            
            # 查找Edit控件
            edit_controls = first_qianniu.descendants(control_type="Edit", depth=20)
            print(f"\n  找到 {len(edit_controls)} 个Edit控件")
            
        except Exception as e:
            print(f"  分析失败: {e}")
    else:
        print("\n⚠️  未找到千牛工作台窗口！")
        print("\n请确保：")
        print("  1. 千牛工作台已打开")
        print("  2. 千牛没有最小化")
        print("  3. 已经登录千牛账号")

if __name__ == "__main__":
    print("\n正在扫描窗口...\n")
    time.sleep(1)
    list_all_windows()
    
    input("\n\n按回车退出...")
