# -*- coding: utf-8 -*-
"""
列出所有千牛窗口，找到聊天窗口
"""
import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from pywinauto import Desktop

def 列出所有千牛窗口():
    print("=" * 60)
    print("正在搜索所有千牛窗口...")
    print("=" * 60)
    
    desktop = Desktop(backend="uia")
    all_windows = desktop.windows()
    
    千牛窗口列表 = []
    
    print(f"\n共找到 {len(all_windows)} 个窗口，筛选千牛相关窗口:\n")
    
    for idx, win in enumerate(all_windows):
        try:
            title = win.window_text()
            class_name = win.class_name()
            
            # 查找所有标题或类名包含关键字的窗口
            if any(keyword in title.lower() for keyword in ["千牛", "定义新趋势", "qianniu"]) or \
               any(keyword in class_name.lower() for keyword in ["workbench", "qianniu", "chat"]):
                
                print(f"[{len(千牛窗口列表)}] 窗口")
                print(f"    标题: {title}")
                print(f"    类名: {class_name}")
                print(f"    可见: {win.is_visible()}")
                print()
                
                千牛窗口列表.append((idx, win, title, class_name))
        except:
            pass
    
    print(f"\n找到 {len(千牛窗口列表)} 个千牛相关窗口")
    print("=" * 60)
    
    if not 千牛窗口列表:
        print("没有找到千牛窗口!")
        return
    
    # 让用户选择窗口
    print("\n请输入要分析的窗口编号 (0-%d)，直接回车选择第一个:" % (len(千牛窗口列表)-1))
    选择 = input("> ").strip()
    
    if 选择 == "":
        选择索引 = 0
    else:
        try:
            选择索引 = int(选择)
            if 选择索引 < 0 or 选择索引 >= len(千牛窗口列表):
                print("无效的选择!")
                return
        except:
            print("无效的输入!")
            return
    
    idx, win, title, class_name = 千牛窗口列表[选择索引]
    
    print(f"\n正在分析窗口 [{选择索引}]:")
    print(f"  标题: {title}")
    print(f"  类名: {class_name}")
    print("=" * 60)
    
    # 打印控件树
    def 打印元素(elem, 层级=0, 最大深度=4):
        缩进 = "  " * 层级
        try:
            名称 = elem.window_text() or "(无文本)"
            类名 = elem.class_name()
            控件类型 = elem.element_info.control_type
            
            print(f"{缩进}[{控件类型}] {类名} - '{名称[:50]}...' " if len(名称) > 50 else f"{缩进}[{控件类型}] {类名} - '{名称}'")
            
            if 层级 < 最大深度:
                try:
                    children = elem.children()
                    for child in children[:25]:
                        打印元素(child, 层级 + 1, 最大深度)
                except:
                    pass
        except:
            pass
    
    print("\n控件树 (前4层):\n")
    打印元素(win, 0, 4)
    
    print("\n" + "=" * 60)
    print("分析完成!")

if __name__ == "__main__":
    列出所有千牛窗口()
