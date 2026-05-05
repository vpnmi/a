"""
千牛聊天记录数据库管理
使用 SQLite 存储客户列表和对话记录
"""

import sqlite3
import os
from datetime import datetime
from typing import List, Dict, Optional

class QianniuDatabase:
    def __init__(self, db_path="qianniu_chat.db"):
        """初始化数据库连接"""
        self.db_path = db_path
        self.conn = None
        self.cursor = None
        self._connect()
        self._create_tables()
    
    def _connect(self):
        """连接数据库"""
        self.conn = sqlite3.connect(self.db_path)
        self.cursor = self.conn.cursor()
        print(f"[DB] 已连接到数据库: {self.db_path}")
    
    def _create_tables(self):
        """创建数据库表"""
        # 客户表
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_nick TEXT UNIQUE NOT NULL,
                first_contact_time INTEGER,
                last_contact_time INTEGER,
                message_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # 对话记录表
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_nick TEXT NOT NULL,
                sender_nick TEXT NOT NULL,
                receiver_nick TEXT NOT NULL,
                sender_type TEXT NOT NULL,
                content TEXT,
                send_time INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(customer_nick, sender_nick, receiver_nick, send_time)
            )
        """)
        
        # 创建索引
        self.cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_customer_nick 
            ON messages(customer_nick)
        """)
        
        self.cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_send_time 
            ON messages(send_time DESC)
        """)
        
        self.conn.commit()
        print("[DB] 数据表已创建/验证")
    
    def save_messages(self, messages: List[Dict]) -> Dict:
        """
        批量保存消息记录
        
        Args:
            messages: 消息列表，每条消息包含：
                - customer_nick: 客户昵称
                - sender_nick: 发送者昵称
                - receiver_nick: 接收者昵称
                - sender_type: 发送者类型 (staff/customer)
                - content: 消息内容
                - send_time: 发送时间（毫秒时间戳）
        
        Returns:
            {"success": True, "saved": 新增数量, "skipped": 跳过数量}
        """
        if not messages:
            return {"success": True, "saved": 0, "skipped": 0}
        
        saved_count = 0
        skipped_count = 0
        
        for msg in messages:
            try:
                # 提取客户昵称（从发送者或接收者中找出客户）
                sender_nick = msg.get('sender_nick', '')
                receiver_nick = msg.get('receiver_nick', '')
                sender_type = msg.get('sender', 'customer')
                
                # 确定客户昵称
                if sender_type == 'customer':
                    customer_nick = sender_nick
                else:
                    customer_nick = receiver_nick
                
                # 去掉前缀 cntaobao
                customer_nick = customer_nick.replace('cntaobao', '')
                sender_nick_clean = sender_nick.replace('cntaobao', '')
                receiver_nick_clean = receiver_nick.replace('cntaobao', '')
                
                # 插入消息记录
                self.cursor.execute("""
                    INSERT OR IGNORE INTO messages 
                    (customer_nick, sender_nick, receiver_nick, sender_type, content, send_time)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    customer_nick,
                    sender_nick_clean,
                    receiver_nick_clean,
                    sender_type,
                    msg.get('content', ''),
                    int(msg.get('timestamp', 0))
                ))
                
                if self.cursor.rowcount > 0:
                    saved_count += 1
                    
                    # 更新客户表
                    self._update_customer(
                        customer_nick,
                        int(msg.get('timestamp', 0))
                    )
                else:
                    skipped_count += 1
                    
            except Exception as e:
                print(f"[DB] 保存消息失败: {e}")
                skipped_count += 1
        
        self.conn.commit()
        
        print(f"[DB] 保存完成：新增 {saved_count} 条，跳过 {skipped_count} 条")
        
        return {
            "success": True,
            "saved": saved_count,
            "skipped": skipped_count
        }
    
    def _update_customer(self, customer_nick: str, send_time: int):
        """更新客户信息"""
        # 检查客户是否存在
        self.cursor.execute("""
            SELECT first_contact_time, last_contact_time 
            FROM customers 
            WHERE customer_nick = ?
        """, (customer_nick,))
        
        row = self.cursor.fetchone()
        
        if row:
            # 更新客户
            first_time, last_time = row
            new_first = min(first_time, send_time) if first_time else send_time
            new_last = max(last_time, send_time) if last_time else send_time
            
            self.cursor.execute("""
                UPDATE customers 
                SET last_contact_time = ?,
                    first_contact_time = ?,
                    message_count = message_count + 1,
                    updated_at = CURRENT_TIMESTAMP
                WHERE customer_nick = ?
            """, (new_last, new_first, customer_nick))
        else:
            # 新增客户
            self.cursor.execute("""
                INSERT INTO customers 
                (customer_nick, first_contact_time, last_contact_time, message_count)
                VALUES (?, ?, ?, 1)
            """, (customer_nick, send_time, send_time))
    
    def get_customer_messages(self, customer_nick: str, limit: int = 100) -> List[Dict]:
        """获取指定客户的聊天记录"""
        customer_nick = customer_nick.replace('cntaobao', '')
        
        self.cursor.execute("""
            SELECT id, sender_nick, receiver_nick, sender_type, content, send_time
            FROM messages
            WHERE customer_nick = ?
            ORDER BY send_time DESC
            LIMIT ?
        """, (customer_nick, limit))
        
        messages = []
        for row in self.cursor.fetchall():
            messages.append({
                "id": row[0],
                "sender_nick": row[1],
                "receiver_nick": row[2],
                "sender_type": row[3],
                "content": row[4],
                "send_time": row[5],
                "send_time_str": datetime.fromtimestamp(row[5] / 1000).strftime('%Y-%m-%d %H:%M:%S')
            })
        
        return messages
    
    def get_all_customers(self, limit: int = 100) -> List[Dict]:
        """获取所有客户列表"""
        self.cursor.execute("""
            SELECT customer_nick, first_contact_time, last_contact_time, message_count
            FROM customers
            ORDER BY last_contact_time DESC
            LIMIT ?
        """, (limit,))
        
        customers = []
        for row in self.cursor.fetchall():
            customers.append({
                "customer_nick": row[0],
                "first_contact_time": row[1],
                "first_contact_time_str": datetime.fromtimestamp(row[1] / 1000).strftime('%Y-%m-%d %H:%M:%S') if row[1] else '',
                "last_contact_time": row[2],
                "last_contact_time_str": datetime.fromtimestamp(row[2] / 1000).strftime('%Y-%m-%d %H:%M:%S') if row[2] else '',
                "message_count": row[3]
            })
        
        return customers
    
    def get_stats(self) -> Dict:
        """获取统计信息"""
        # 客户总数
        self.cursor.execute("SELECT COUNT(*) FROM customers")
        customer_count = self.cursor.fetchone()[0]
        
        # 消息总数
        self.cursor.execute("SELECT COUNT(*) FROM messages")
        message_count = self.cursor.fetchone()[0]
        
        # 今天的消息数
        today_start = int(datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
        self.cursor.execute("""
            SELECT COUNT(*) FROM messages 
            WHERE send_time >= ?
        """, (today_start,))
        today_message_count = self.cursor.fetchone()[0]
        
        return {
            "customer_count": customer_count,
            "message_count": message_count,
            "today_message_count": today_message_count
        }
    
    def close(self):
        """关闭数据库连接"""
        if self.conn:
            self.conn.close()
            print("[DB] 数据库连接已关闭")

# 测试
if __name__ == "__main__":
    db = QianniuDatabase("test_qianniu.db")
    
    # 测试数据
    test_messages = [
        {
            "sender_nick": "cntaobao定义新趋势",
            "receiver_nick": "cntaobaotb311101860",
            "sender": "staff",
            "content": "你好！",
            "timestamp": "1766183593705"
        },
        {
            "sender_nick": "cntaobaotb311101860",
            "receiver_nick": "cntaobao定义新趋势",
            "sender": "customer",
            "content": "在吗？",
            "timestamp": "1766183607627"
        }
    ]
    
    # 保存消息
    result = db.save_messages(test_messages)
    print(f"保存结果: {result}")
    
    # 获取客户列表
    customers = db.get_all_customers()
    print(f"\n客户列表: {customers}")
    
    # 获取统计
    stats = db.get_stats()
    print(f"\n统计信息: {stats}")
    
    db.close()
