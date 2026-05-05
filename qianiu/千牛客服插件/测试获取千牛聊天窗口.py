# -*- coding: utf-8 -*-
"""
测试获取千牛聊天窗口UI元素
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
                for child in children[:30]:  # 限制每层最多30个子元素
                    打印元素信息(child, 层级 + 1, 最大深度, 输出文件)
            except:
                pass
    except Exception as e:
        if not 输出文件:
            print(f"{缩进}[错误] {e}")

def 测试获取千牛聊天窗口():
    print("=" * 60)
    print("开始查找千牛聊天窗口...")
    print("=" * 60)
    
    desktop = Desktop(backend="uia")
    all_windows = desktop.windows()
    
    print("\n正在搜索所有千牛相关窗口...")
    千牛窗口列表 = []
    
    for idx, win in enumerate(all_windows):
        try:
            title = win.window_text()
            class_name = win.class_name()
            
            # 查找千牛相关窗口（排除工作台）
            if "千牛" in title or "定义新趋势" in title:
                窗口类型 = "未知"
                
                if "工作台" in title:
                    窗口类型 = "工作台"
                elif class_name == "WorkbenchView":
                    窗口类型 = "工作台主窗口"
                else:
                    窗口类型 = "聊天窗口(可能)"
                
                print(f"  [{idx}] {窗口类型}")
                print(f"      标题: {title}")
                print(f"      类名: {class_name}")
                print()
                
                if 窗口类型 != "工作台" and 窗口类型 != "工作台主窗口":
                    千牛窗口列表.append((win, title, class_name))
        except:
            pass
    
    if not 千牛窗口列表:
        print("未找到千牛聊天窗口!")
        print("\n提示: 请确保:")
        print("  1. 千牛已打开")
        print("  2. 已打开客服聊天窗口")
        print("  3. 聊天窗口没有最小化")
        return
    
    # 使用第一个非工作台窗口
    print(f"找到 {len(千牛窗口列表)} 个可能的聊天窗口")
    print(f"使用第一个窗口进行分析...")
    print("=" * 60)
    
    聊天窗口, 标题, 类名 = 千牛窗口列表[0]
    
    print(f"\n窗口标题: {标题}")
    print(f"窗口类名: {类名}")
    
    # 打印控件树(前4层)
    print("\n" + "=" * 60)
    print("聊天窗口控件树结构 (前4层):")
    print("=" * 60)
    打印元素信息(聊天窗口, 0, 4)
    
    # 保存完整控件树到文件
    输出文件名 = "千牛聊天窗口控件树.txt"
    print(f"\n正在保存完整控件树到: {输出文件名}")
    try:
        with open(输出文件名, "w", encoding="utf-8") as f:
            f.write("=" * 60 + "\n")
            f.write(f"千牛聊天窗口完整控件树\n")
            f.write(f"窗口标题: {标题}\n")
            f.write(f"窗口类名: {类名}\n")
            f.write("=" * 60 + "\n\n")
            打印元素信息(聊天窗口, 0, 15, f)
        print(f"保存成功! 文件: {输出文件名}")
    except Exception as e:
        print(f"保存失败: {e}")
    
    print("\n" + "=" * 60)
    print("测试完成!")
    print("=" * 60)

if __name__ == "__main__":
    测试获取千牛聊天窗口()
    input("\n按回车键退出...")
