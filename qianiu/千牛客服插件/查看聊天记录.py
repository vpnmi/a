"""
查看千牛聊天记录数据库
"""

import sys
sys.path.append('.')

from qianniu_database import QianniuDatabase
import datetime

def main():
    db = QianniuDatabase("千牛聊天记录.db")
    
    while True:
        print("\n" + "=" * 60)
        print("千牛聊天记录数据库管理")
        print("=" * 60)
        
        # 显示统计
        stats = db.get_stats()
        print(f"\n📊 数据库统计:")
        print(f"   客户总数: {stats['customer_count']}")
        print(f"   消息总数: {stats['message_count']}")
        print(f"   今日消息: {stats['today_message_count']}")
        
        print("\n请选择操作:")
        print("  1. 查看客户列表")
        print("  2. 查看指定客户的聊天记录")
        print("  3. 退出")
        
        choice = input("\n请输入选项: ")
        
        if choice == "1":
            # 查看客户列表
            print("\n" + "=" * 60)
            print("客户列表（按最后联系时间排序）")
            print("=" * 60)
            
            customers = db.get_all_customers(limit=50)
            
            if customers:
                for i, customer in enumerate(customers, 1):
                    print(f"\n[{i}] {customer['customer_nick']}")
                    print(f"    首次联系: {customer['first_contact_time_str']}")
                    print(f"    最后联系: {customer['last_contact_time_str']}")
                    print(f"    消息数量: {customer['message_count']} 条")
            else:
                print("\n暂无客户数据")
        
        elif choice == "2":
            # 查看聊天记录
            customer_nick = input("\n请输入客户昵称: ")
            
            print("\n" + "=" * 60)
            print(f"客户 [{customer_nick}] 的聊天记录")
            print("=" * 60)
            
            messages = db.get_customer_messages(customer_nick, limit=100)
            
            if messages:
                # 按时间正序排列（从早到晚）
                messages.reverse()
                
                for i, msg in enumerate(messages, 1):
                    sender_label = "👨‍💼 客服" if msg['sender_type'] == 'staff' else "👤 客户"
                    
                    print(f"\n[{i}] {sender_label}")
                    print(f"    发送者: {msg['sender_nick']}")
                    print(f"    接收者: {msg['receiver_nick']}")
                    print(f"    时间: {msg['send_time_str']}")
                    print(f"    内容: {msg['content']}")
            else:
                print("\n暂无聊天记录")
        
        elif choice == "3":
            print("\n再见！")
            break
        
        else:
            print("\n无效选项，请重新选择")
    
    db.close()

if __name__ == "__main__":
    main()
