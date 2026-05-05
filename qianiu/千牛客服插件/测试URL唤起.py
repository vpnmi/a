"""
千牛 URL Scheme 测试
通过 aliim:// 协议唤起千牛聊天窗口
"""

import webbrowser
import time

def 唤起千牛聊天(customer_uid):
    """
    通过 URL Scheme 唤起千牛并打开指定客户的聊天窗口
    
    参数:
        customer_uid: 客户 UID，格式如 "cntaobaotb311101860"
    """
    # 构建 URL Scheme
    url = f"aliim:sendmsg?touid={customer_uid}&siteid=cntaobao&status=发送的消息"
    
    print(f"[Open] 正在唤起千牛聊天窗口...")
    print(f"[URL] {url}")
    
    # 打开链接（会自动唤起千牛）
    webbrowser.open(url)
    
    print("[Success] 已发送唤起请求！")
    print("千牛应该会自动打开并跳转到该客户的聊天窗口。")

def main():
    print("=" * 60)
    print("千牛 URL Scheme 测试")
    print("=" * 60)
    
    # 测试客户 UID（从您提供的链接中提取）
    test_uid = "cntaobaotb311101860"
    
    print(f"\n[Test] 将唤起客户: {test_uid}")
    print("\n准备在 3 秒后唤起千牛...")
    
    for i in range(3, 0, -1):
        print(f"{i}...")
        time.sleep(1)
    
    # 唤起千牛
    唤起千牛聊天(test_uid)
    
    print("\n" + "=" * 60)
    print("测试完成！")
    print("=" * 60)
    print("\n如果千牛成功打开并跳转到该客户聊天窗口，")
    print("说明 URL Scheme 方案可行！")
    print("\n接下来我们可以：")
    print("1. 从网页端获取客户 UID 列表")
    print("2. 用 URL Scheme 唤起千牛")
    print("3. 用 pyautogui 模拟键盘发送消息")
    
    input("\n按回车退出...")

if __name__ == "__main__":
    main()
