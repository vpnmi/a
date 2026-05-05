"""
千牛AI客服自动化系统 - 主程序
整合所有功能：查询、检测、回复
"""

import sys
sys.path.append('.')

# from qianniu_engine_bit import QianniuEngineBit  # 旧版：使用BitBrowser
from qianniu_engine_playwright import QianniuEnginePlaywright  # 新版：使用Playwright内嵌浏览器
from qianniu_database import QianniuDatabase
from 待回复检测器 import 待回复检测器
import webbrowser
import time
import pyperclip
import pyautogui

class AI客服自动化:
    def __init__(self, staff_account="定义新趋势"):
        """
        初始化AI客服系统
        
        Args:
            staff_account: 员工账号
        """
        self.staff_account = staff_account
        self.engine = None
        self.db = QianniuDatabase("千牛聊天记录.db")
        self.detector = 待回复检测器("千牛聊天记录.db")
    
    def 步骤1_查询聊天记录(self):
        """查询并保存所有聊天记录"""
        print("\n" + "=" * 60)
        print("【步骤1】查询员工聊天记录")
        print("=" * 60)
        
        # 启动浏览器引擎（使用Playwright）
        self.engine = QianniuEnginePlaywright()
        
        # 查询聊天记录
        result = self.engine.查询员工消息(self.staff_account)
        
        if result['status'] != 'success':
            print(f"[Error] 查询失败: {result.get('msg', '未知错误')}")
            return False
        
        messages = result['messages']
        print(f"\n[Success] 查询到 {len(messages)} 条消息")
        
        # 保存到数据库
        save_result = self.db.save_messages(messages)
        print(f"[DB] 新增 {save_result['saved']} 条，跳过 {save_result['skipped']} 条")
        
        return True
    
    def 步骤2_检测待回复客户(self):
        """检测需要回复的客户"""
        print("\n" + "=" * 60)
        print("【步骤2】检测待回复客户")
        print("=" * 60)
        
        待回复列表 = self.detector.获取待回复客户列表(hours=24)
        
        print(f"\n[Result] 找到 {len(待回复列表)} 个待回复客户")
        
        if not 待回复列表:
            print("\n所有客户都已回复，无需处理！")
            return []
        
        # 显示待回复客户
        for i, customer in enumerate(待回复列表, 1):
            print(f"\n[{i}] {customer['customer_nick']}")
            print(f"    最后消息: {customer['last_message'][:50]}")
            print(f"    时间: {customer['last_message_time_str']}")
        
        return 待回复列表
    
    def 步骤3_生成AI回复(self, customer_info):
        """
        生成AI回复（暂时使用简单模板）
        
        TODO: 集成阿里云通义千问API
        """
        print(f"\n[AI] 正在为客户 [{customer_info['customer_nick']}] 生成回复...")
        
        # 获取对话上下文
        context = self.detector.获取客户上下文(customer_info['customer_nick'], limit=5)
        
        print(f"\n【对话上下文】")
        print(context)
        
        # 暂时使用简单模板回复
        # TODO: 调用阿里云通义千问API生成智能回复
        last_message = customer_info['last_message']
        
        # 简单规则回复
        if "在吗" in last_message or "?" in last_message or "？" in last_message:
            reply = "在的，有什么可以帮助您？"
        elif "价格" in last_message or "多少钱" in last_message:
            reply = "您好，请稍等，我马上为您查询价格信息。"
        elif "发货" in last_message or "物流" in last_message:
            reply = "您好，关于物流问题，我们会尽快为您处理。"
        else:
            reply = "您好，我是AI客服助手，收到您的消息了，稍后会有人工客服为您服务。"
        
        print(f"\n[AI] 生成回复: {reply}")
        
        return reply
    
    def 步骤4_发送回复(self, customer_nick, message):
        """发送回复给客户"""
        print(f"\n[Send] 正在发送消息给 [{customer_nick}]...")
        
        # 构建UID
        if not customer_nick.startswith('cntaobao'):
            customer_uid = f"cntaobao{customer_nick}"
        else:
            customer_uid = customer_nick
        
        # 唤起千牛
        url = f"aliim:sendmsg?touid={customer_uid}&siteid=cntaobao&status=2"
        webbrowser.open(url)
        
        # 等待窗口打开
        time.sleep(3)
        
        # 发送消息
        try:
            pyperclip.copy(message)
            time.sleep(0.5)
            pyautogui.hotkey('ctrl', 'v')
            time.sleep(0.3)
            pyautogui.press('enter')
            
            print(f"[Success] 消息已发送！")
            return True
        except Exception as e:
            print(f"[Error] 发送失败: {e}")
            return False
    
    def 运行自动化流程(self):
        """运行完整的自动化流程"""
        print("\n" + "=" * 60)
        print("千牛AI客服自动化系统")
        print("=" * 60)
        print(f"员工账号: {self.staff_account}")
        print(f"浏览器引擎: Playwright (内嵌浏览器)")
        
        try:
            # 步骤1：查询聊天记录
            if not self.步骤1_查询聊天记录():
                return
            
            # 步骤2：检测待回复客户
            待回复列表 = self.步骤2_检测待回复客户()
            
            if not 待回复列表:
                print("\n" + "=" * 60)
                print("流程完成：无需处理的客户")
                print("=" * 60)
                return
            
            # 步骤3 & 4：逐个处理待回复客户
            print("\n" + "=" * 60)
            print("【步骤3-4】AI生成回复并发送")
            print("=" * 60)
            
            for i, customer in enumerate(待回复列表, 1):
                print(f"\n>>> 处理客户 [{i}/{len(待回复列表)}] <<<")
                
                # 生成AI回复
                reply = self.步骤3_生成AI回复(customer)
                
                # 询问是否发送
                print(f"\n即将发送以下消息：")
                print(f"客户: {customer['customer_nick']}")
                print(f"回复: {reply}")
                
                confirm = input("\n确认发送？(y/n): ")
                
                if confirm.lower() == 'y':
                    # 发送回复
                    self.步骤4_发送回复(customer['customer_nick'], reply)
                    
                    # 等待下一个客户
                    if i < len(待回复列表):
                        time.sleep(2)
                else:
                    print("[Skip] 跳过发送")
            
            print("\n" + "=" * 60)
            print("流程完成")
            print("=" * 60)
            
        finally:
            # 清理资源
            if self.engine:
                self.engine.close()
            self.db.close()
            self.detector.close()

def main():
    ai客服 = AI客服自动化(
        staff_account="定义新趋势"
    )
    
    ai客服.运行自动化流程()
    
    input("\n按回车退出...")

if __name__ == "__main__":
    main()
