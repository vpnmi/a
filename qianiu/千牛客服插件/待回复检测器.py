"""
千牛智能客服 - 待回复检测模块
判断哪些客户需要AI客服回复
"""

import sys
sys.path.append('.')

from qianniu_database import QianniuDatabase
from typing import List, Dict

class 待回复检测器:
    def __init__(self, db_path="千牛聊天记录.db"):
        """初始化检测器"""
        self.db = QianniuDatabase(db_path)
    
    def 获取待回复客户列表(self, hours=24) -> List[Dict]:
        """
        获取需要AI客服回复的客户列表
        
        Args:
            hours: 查询最近N小时内的消息（默认24小时）
        
        Returns:
            待回复客户列表，每个客户包含：
            - customer_nick: 客户昵称
            - last_message: 最后一条消息内容
            - last_message_time: 最后消息时间
            - sender_type: 最后消息发送者类型（staff/customer）
            - need_reply: 是否需要回复（True/False）
        """
        import time
        from datetime import datetime, timedelta
        
        # 计算时间范围（毫秒时间戳）
        time_threshold = int((datetime.now() - timedelta(hours=hours)).timestamp() * 1000)
        
        # 获取所有客户
        customers = self.db.get_all_customers(limit=100)
        
        待回复列表 = []
        
        for customer in customers:
            # 只处理最近有消息的客户
            if customer['last_contact_time'] < time_threshold:
                continue
            
            # 获取该客户的最新消息
            messages = self.db.get_customer_messages(customer['customer_nick'], limit=10)
            
            if not messages:
                continue
            
            # 最后一条消息（按时间排序，最后一条是最新的）
            last_msg = messages[0]  # get_customer_messages 已经按时间倒序
            
            # 判断是否需要回复：最后一条消息是客户发的
            need_reply = (last_msg['sender_type'] == 'customer')
            
            if need_reply:
                待回复列表.append({
                    'customer_nick': customer['customer_nick'],
                    'last_message': last_msg['content'],
                    'last_message_time': last_msg['send_time'],
                    'last_message_time_str': last_msg['send_time_str'],
                    'sender_type': last_msg['sender_type'],
                    'need_reply': True,
                    'message_count': len(messages),  # 最近消息数量
                    'history_messages': messages[:5]  # 最近5条消息作为上下文
                })
        
        # 按最后消息时间排序（最新的在前）
        待回复列表.sort(key=lambda x: x['last_message_time'], reverse=True)
        
        return 待回复列表
    
    def 获取客户上下文(self, customer_nick: str, limit: int = 10) -> str:
        """
        获取客户的聊天上下文（用于AI理解）
        
        Args:
            customer_nick: 客户昵称
            limit: 最多获取多少条历史消息
        
        Returns:
            格式化的对话历史文本
        """
        messages = self.db.get_customer_messages(customer_nick, limit=limit)
        
        if not messages:
            return "暂无历史消息"
        
        # 将消息按时间正序排列（从早到晚）
        messages.reverse()
        
        # 格式化为对话文本
        context_lines = []
        for msg in messages:
            sender_label = "客服" if msg['sender_type'] == 'staff' else "客户"
            context_lines.append(f"[{msg['send_time_str']}] {sender_label}: {msg['content']}")
        
        return "\n".join(context_lines)
    
    def 检测待回复(self, hours=24):
        """兼容旧接口 - 返回格式化的待回复客户列表"""
        待回复列表 = self.获取待回复客户列表(hours)
        
        # 转换为UI需要的格式
        result = []
        for item in 待回复列表:
            result.append({
                '客户昵称': item['customer_nick'],
                '最后消息': item['last_message'],
                '时间': item['last_message_time_str'],
                '需要回复': item['need_reply']
            })
        return result
    
    def close(self):
        """关闭数据库连接"""
        self.db.close()

# 测试
if __name__ == "__main__":
    检测器 = 待回复检测器()
    
    print("=" * 60)
    print("待回复客户检测")
    print("=" * 60)
    
    待回复列表 = 检测器.获取待回复客户列表(hours=24)
    
    print(f"\n找到 {len(待回复列表)} 个待回复客户：\n")
    
    for i, customer in enumerate(待回复列表, 1):
        print(f"[{i}] {customer['customer_nick']}")
        print(f"    最后消息: {customer['last_message'][:50]}...")
        print(f"    时间: {customer['last_message_time_str']}")
        print(f"    需要回复: {'是' if customer['need_reply'] else '否'}")
        print()
        
        # 显示对话上下文
        if i == 1:  # 只显示第一个客户的上下文示例
            print(f"    【对话上下文】")
            context = 检测器.获取客户上下文(customer['customer_nick'], limit=5)
            print(f"    {context.replace(chr(10), chr(10) + '    ')}")
            print()
    
    检测器.close()
