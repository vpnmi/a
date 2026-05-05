"""
千牛自动发消息测试（整合版）
1. 唤起千牛聊天窗口
2. 自动发送中文消息
"""

import webbrowser
import time
import pyautogui
import pyperclip

def 唤起千牛聊天并发送消息(customer_nick, message):
    """
    唤起千牛聊天窗口并发送消息
    
    Args:
        customer_nick: 客户昵称（如 "tb311101860"）
        message: 要发送的消息内容
    """
    # 1. 构建客户 UID
    if not customer_nick.startswith('cntaobao'):
        customer_uid = f"cntaobao{customer_nick}"
    else:
        customer_uid = customer_nick
    
    # 2. 唤起千牛
    url = f"aliim:sendmsg?touid={customer_uid}&siteid=cntaobao&status=2"
    
    print(f"[1/3] 唤起千牛聊天窗口...")
    print(f"      客户: {customer_nick}")
    print(f"      URL: {url}")
    
    webbrowser.open(url)
    
    # 3. 等待千牛打开并激活聊天窗口
    print(f"[2/3] 等待千牛窗口打开...")
    time.sleep(3)  # 等待千牛启动和窗口切换
    
    # 4. 发送消息（使用剪贴板支持中文）
    print(f"[3/3] 发送消息: {message}")
    
    try:
        # 将消息复制到剪贴板
        pyperclip.copy(message)
        
        # 稍微等待确保输入框激活
        time.sleep(0.5)
        
        # 粘贴消息（Ctrl+V）
        pyautogui.hotkey('ctrl', 'v')
        
        # 等待粘贴完成
        time.sleep(0.3)
        
        # 按回车发送
        pyautogui.press('enter')
        
        print(f"[Success] 消息已发送！")
        return True
        
    except Exception as e:
        print(f"[Error] 发送失败: {e}")
        return False

def main():
    print("=" * 60)
    print("千牛自动发消息测试（整合版）")
    print("=" * 60)
    
    # 获取用户输入
    print("\n请输入测试参数：")
    customer_nick = input("客户昵称（如 tb311101860）: ")
    message = input("要发送的消息: ")
    
    if not customer_nick or not message:
        print("\n[Error] 客户昵称和消息不能为空！")
        input("\n按回车退出...")
        return
    
    # 倒计时
    print(f"\n准备在 3 秒后唤起千牛并发送消息...")
    for i in range(3, 0, -1):
        print(f"{i}...")
        time.sleep(1)
    
    # 执行发送
    success = 唤起千牛聊天并发送消息(customer_nick, message)
    
    print("\n" + "=" * 60)
    if success:
        print("测试完成！")
        print("=" * 60)
        print("\n✅ 如果千牛成功打开聊天窗口并发送了消息，")
        print("   说明自动发送功能正常！")
    else:
        print("测试失败！")
        print("=" * 60)
        print("\n❌ 请检查：")
        print("   1. 千牛是否正常启动")
        print("   2. 客户昵称是否正确")
        print("   3. 聊天窗口是否被激活")
    
    input("\n按回车退出...")

if __name__ == "__main__":
    main()
