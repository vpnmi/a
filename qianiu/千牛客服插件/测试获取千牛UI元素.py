# -*- coding: utf-8 -*-
"""
测试获取千牛桌面端UI元素
"""
import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from pywinauto import Desktop

def 打印元素信息(elem, 层级=0, 最大深度=3, 输出文件=None):
    """递归打印UI元素信息"""
    缩进 = "  " * 层级
    try:
        名称 = elem.window_text() or "(无文本)"
        类名 = elem.class_name()
        控件类型 = elem.element_info.control_type
        
        行 = f"{缩进}[{控件类型}] {类名} - '{名称}'"
        
        if 输出文件:
            输出文件.write(行 + "\n")
        else:
            print(行)
        
        # 递归打印子元素
        if 层级 < 最大深度:
            try:
                children = elem.children()
                for child in children[:20]:  # 限制每层最多20个子元素
                    打印元素信息(child, 层级 + 1, 最大深度, 输出文件)
            except:
                pass
    except Exception as e:
        if not 输出文件:
            print(f"{缩进}[错误] {e}")

def 测试获取千牛UI():
    print("=" * 60)
    print("开始测试获取千牛UI元素...")
    print("=" * 60)
    
    # 查找千牛工作台窗口
    print("\n正在查找千牛工作台窗口...")
    desktop = Desktop(backend="uia")
    all_windows = desktop.windows()
    
    千牛窗口 = None
    for win in all_windows:
        try:
            title = win.window_text()
            if "千牛" in title and "工作台" in title:
                print(f"找到千牛主窗口: {title}")
                千牛窗口 = win
                break
        except:
            pass
    
    if not 千牛窗口:
        print("未找到千牛工作台窗口，请确保千牛已打开!")
        return
    
    # 显示窗口基本信息
    print(f"\n窗口标题: {千牛窗口.window_text()}")
    print(f"窗口类名: {千牛窗口.class_name()}")
    
    # 打印控件树(前3层)
    print("\n" + "=" * 60)
    print("控件树结构 (前3层):")
    print("=" * 60)
    打印元素信息(千牛窗口, 0, 3)
    
    # 保存完整控件树到文件
    输出文件名 = "千牛控件树结构.txt"
    print(f"\n正在保存完整控件树到: {输出文件名}")
    try:
        with open(输出文件名, "w", encoding="utf-8") as f:
            f.write("=" * 60 + "\n")
            f.write(f"千牛工作台完整控件树\n")
            f.write(f"窗口标题: {千牛窗口.window_text()}\n")
            f.write(f"窗口类名: {千牛窗口.class_name()}\n")
            f.write("=" * 60 + "\n\n")
            打印元素信息(千牛窗口, 0, 10, f)
        print(f"保存成功! 文件: {输出文件名}")
    except Exception as e:
        print(f"保存失败: {e}")
    
    print("\n" + "=" * 60)
    print("测试完成!")
    print("=" * 60)

if __name__ == "__main__":
    测试获取千牛UI()
    input("\n按回车键退出...")
