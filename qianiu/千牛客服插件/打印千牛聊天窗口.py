# -*- coding: utf-8 -*-
"""
详细打印千牛聊天窗口控件树
"""
import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from pywinauto import Desktop

def 打印元素详细信息(elem, 层级=0, 最大深度=10, 输出文件=None):
    """递归打印UI元素信息"""
    缩进 = "  " * 层级
    try:
        名称 = elem.window_text() or "(无文本)"
        类名 = elem.class_name()
        控件类型 = elem.element_info.control_type
        
        行 = f"{缩进}[{控件类型}] {类名} - '{名称}'"
        
        if 输出文件:
            输出文件.write(行 + "\n")
        print(行)
        
        # 递归打印子元素
        if 层级 < 最大深度:
            try:
                children = elem.children()
                for child in children:
                    打印元素详细信息(child, 层级 + 1, 最大深度, 输出文件)
            except:
                pass
    except Exception as e:
        错误行 = f"{缩进}[错误] {e}"
        if 输出文件:
            输出文件.write(错误行 + "\n")
        print(错误行)

def 获取千牛聊天窗口():
    print("=" * 60)
    print("正在查找千牛聊天窗口...")
    print("=" * 60)
    
    desktop = Desktop(backend="uia")
    all_windows = desktop.windows()
    
    # 查找聊天窗口
    聊天窗口 = None
    for win in all_windows:
        try:
            title = win.window_text()
            class_name = win.class_name()
            
            if class_name == "ChatView" and "接待中心" in title:
                聊天窗口 = win
                print(f"\n找到千牛聊天窗口:")
                print(f"  标题: {title}")
                print(f"  类名: {class_name}")
                break
        except:
            pass
    
    if not 聊天窗口:
        print("\n未找到千牛聊天窗口!")
        print("请确保:")
        print("  1. 千牛已打开")
        print("  2. 点击了'接待中心'或'客服'按钮")
        print("  3. 聊天窗口可见且未最小化")
        return
    
    # 打印到屏幕和文件
    输出文件名 = "千牛聊天窗口完整控件树.txt"
    
    print("\n" + "=" * 60)
    print("千牛聊天窗口完整控件树:")
    print("=" * 60)
    print()
    
    with open(输出文件名, "w", encoding="utf-8") as f:
        f.write("=" * 60 + "\n")
        f.write("千牛聊天窗口完整控件树\n")
        f.write(f"窗口标题: {聊天窗口.window_text()}\n")
        f.write(f"窗口类名: {聊天窗口.class_name()}\n")
        f.write("=" * 60 + "\n\n")
        
        打印元素详细信息(聊天窗口, 0, 10, f)
    
    print("\n" + "=" * 60)
    print(f"完整控件树已保存到: {输出文件名}")
    print("=" * 60)

if __name__ == "__main__":
    获取千牛聊天窗口()
    input("\n按回车键退出...")
