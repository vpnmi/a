"""
测试按员工账号查询聊天记录
"""

import sys
sys.path.append('.')

from qianniu_engine_bit import QianniuEngineBit

def main():
    print("=" * 60)
    print("测试按员工账号查询聊天记录")
    print("=" * 60)
    
    # 1. 启动引擎
    engine = QianniuEngineBit(profile_seq=613)
    
    if not engine.start_browser():
        print("\n浏览器启动失败！")
        input("按回车退出...")
        return
    
    # 2. 输入查询条件
    print("\n请输入查询条件：")
    staff_account = input("员工账号（必填）: ")
    customer_nick = input("客户昵称（选填，直接回车跳过）: ")
    
    # 3. 查询
    print(f"\n正在查询员工 [{staff_account}] 的聊天记录...")
    result = engine.查询员工消息(staff_account, customer_nick if customer_nick else "")
    
    # 4. 显示结果
    print("\n" + "=" * 60)
    print("查询结果:")
    print("=" * 60)
    
    if result['status'] == 'success':
        messages = result['messages']
        print(f"\n共获取到 {len(messages)} 条消息\n")
        
        # ========== 保存到数据库 ==========
        from qianniu_database import QianniuDatabase
        
        db = QianniuDatabase("千牛聊天记录.db")
        save_result = db.save_messages(messages)
        
        print("=" * 60)
        print("数据库保存:")
        print("=" * 60)
        print(f"新增消息: {save_result['saved']} 条")
        print(f"跳过重复: {save_result['skipped']} 条")
        print()
        
        # 显示统计
        stats = db.get_stats()
        print(f"数据库统计:")
        print(f"  客户总数: {stats['customer_count']}")
        print(f"  消息总数: {stats['message_count']}")
        print(f"  今日消息: {stats['today_message_count']}")
        print()
        
        db.close()
        # ========== 数据库保存结束 ==========
        
        for i, msg in enumerate(messages, 1):
            sender_label = "👨‍💼 客服" if msg['sender'] == 'staff' else "👤 客户"
            sender_nick = msg.get('sender_nick', msg.get('nick', ''))
            receiver_nick = msg.get('receiver_nick', '')
            
            # 转换时间戳
            import datetime
            try:
                timestamp_ms = int(msg['timestamp'])
                dt = datetime.datetime.fromtimestamp(timestamp_ms / 1000)
                time_str = dt.strftime('%Y-%m-%d %H:%M:%S')
            except:
                time_str = str(msg['timestamp'])
            
            print(f"[{i}] {sender_label}")
            print(f"    发送者: {sender_nick}")
            print(f"    接收者: {receiver_nick}")
            print(f"    时间: {time_str}")
            print(f"    内容: {msg['content']}")
            print()
        
        # 统计
        staff_messages = [m for m in messages if m['sender'] == 'staff']
        customer_messages = [m for m in messages if m['sender'] == 'customer']
        
        print("=" * 60)
        print("统计信息:")
        print("=" * 60)
        print(f"客服发送: {len(staff_messages)} 条")
        print(f"客户发送: {len(customer_messages)} 条")
        
    else:
        print(f"查询失败: {result.get('msg', '未知错误')}")
    
    input("\n按回车退出...")
    engine.close()

if __name__ == "__main__":
    main()
