"""
千牛自动发消息测试
测试如何点击客户并发送消息
"""

import uiautomation as auto
import win32gui
import win32api
import win32con
import time
import pyautogui

def 查找千牛窗口():
    """查找千牛主窗口"""
    print("[Search] 正在查找千牛窗口...")
    
    root = auto.GetRootControl()
    for win in root.GetChildren():
        if not win.Name: continue
        
        if "伴侣" in win.Name or "助手" in win.Name:
            continue
            
        rect = win.BoundingRectangle
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        
        if h < 200 or w < 200:
            continue
        
        if "千牛" in win.Name or "工作台" in win.Name or "定义" in win.Name:
             print(f"[OK] 找到窗口: [{win.Name}]")
             return win.NativeWindowHandle, rect
    
    return None, None

def 点击客户(hwnd, customer_index):
    """
    点击客户列表中的第 N 个客户
    customer_index: 客户在列表中的位置（从 0 开始）
    """
    # 获取窗口位置
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    
    # 客户列表区域
    # X: 左侧导航栏后 (60px) + 列表中间 (60 + 140 = 200)
    # Y: 顶部标题栏 (200px) + 每个客户高度 (60px) * index
    
    click_x = left + 200  # 客户列表中间位置
    click_y = top + 250 + (customer_index * 60)  # 第一个客户在 250px，每个客户间隔 60px
    
    print(f"[Click] 点击坐标: ({click_x}, {click_y})")
    
    # 激活千牛窗口
    win32gui.SetForegroundWindow(hwnd)
    time.sleep(0.3)
    
    # 模拟鼠标点击
    pyautogui.click(click_x, click_y)
    
    print("[Wait] 等待聊天窗口打开...")
    time.sleep(1)

def 发送消息(message):
    """
    在当前聊天窗口发送消息
    """
    print(f"[Send] 准备发送消息: {message}")
    
    # 模拟键盘输入
    pyautogui.typewrite(message, interval=0.05)
    
    # 等待输入完成
    time.sleep(0.3)
    
    # 模拟回车发送
    pyautogui.press('enter')
    
    print("[Success] 消息已发送！")

def main():
    print("=" * 60)
    print("千牛自动发消息测试")
    print("=" * 60)
    
    # 1. 查找千牛窗口
    hwnd, rect = 查找千牛窗口()
    if not hwnd:
        print("[Error] 未找到千牛窗口")
        input("\n按回车退出...")
        return
    
    # 2. 测试：点击第一个客户
    print("\n[Test] 将在 3 秒后点击第一个客户...")
    time.sleep(3)
    
    点击客户(hwnd, 0)  # 点击第一个客户（index=0）
    
    # 3. 测试：发送消息
    print("\n[Test] 将在 2 秒后发送测试消息...")
    time.sleep(2)
    
    发送消息("你好，这是自动发送的测试消息！")
    
    print("\n" + "=" * 60)
    print("测试完成！")
    print("=" * 60)
    print("\n如果消息成功发送，说明基本功能正常。")
    print("接下来可以集成 OCR 识别和 AI 回复。")
    
    input("\n按回车退出...")

if __name__ == "__main__":
    main()
