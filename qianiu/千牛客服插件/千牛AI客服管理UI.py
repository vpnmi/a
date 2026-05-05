"""
千牛AI客服管理界面
基于侧边栏改造，实现完整的AI客服管理功能
"""

import tkinter as tk
from tkinter import ttk, scrolledtext
import win32gui
import threading
import time
from datetime import datetime

# 导入千牛引擎和数据库
from qianniu_engine_playwright import QianniuEnginePlaywright
from qianniu_database import QianniuDatabase
from 待回复检测器 import 待回复检测器
from qianniu_event_listener import QianniuEventListener  # 事件监听器

# 配置
SIDEBAR_WIDTH = 350
BG_COLOR = "#f5f5f5"
HEADER_COLOR = "#FF6600"
CARD_BG = "#ffffff"
BUTTON_COLOR = "#FF6600"
TEXT_COLOR = "#333333"

class AICustomerServiceUI:
    def __init__(self):
        print(">>> 初始化AI客服管理界面...")
        
        # 主窗口
        self.root = tk.Tk()
        self.root.title("千牛AI客服管理")
        self.root.overrideredirect(True)  # 无边框
        self.root.configure(bg=BG_COLOR)
        # 默认在底层，不遮挡其他窗口
        # self.root.attributes('-topmost', True)
        
        # 数据
        self.pending_customers = []  # 待回复客户列表
        self.system_status = "未启动"
        self.last_query_time = "从未"
        
        # 千牛引擎和数据库
        self.engine = None  # Playwright引擎
        self.db = QianniuDatabase("千牛聊天记录.db")
        self.detector = 待回复检测器("千牛聊天记录.db")
        
        # 事件监听器（监听千牛弹窗消息）
        self.event_listener = QianniuEventListener(on_message_callback=self.on_qianniu_message)
        
        # 监控线程
        self.monitoring_thread = None
        self.is_monitoring = False
        
        # 创建UI
        self.create_ui()
        
        # 启动窗口吸附线程
        self.running = True
        self.follow_thread = threading.Thread(target=self.follow_qianniu_window)
        self.follow_thread.daemon = True
        self.follow_thread.start()
        
        print(">>> 界面初始化完成")
        
        # 启动后自动加载待回复客户列表
        self.root.after(1000, self.load_pending_customers_on_start)
    
    def create_ui(self):
        """创建完整UI界面"""
        
        # ========== 标题栏 ==========
        header = tk.Frame(self.root, bg=HEADER_COLOR, height=50)
        header.pack(fill="x", side="top")
        header.pack_propagate(False)
        
        tk.Label(
            header, 
            text="千牛AI客服管理", 
            bg=HEADER_COLOR, 
            fg="white", 
            font=("微软雅黑", 14, "bold")
        ).pack(side="left", padx=15, pady=12)
        
        # 最小化按钮
        tk.Button(
            header,
            text="─",
            bg=HEADER_COLOR,
            fg="white",
            font=("Arial", 12, "bold"),
            bd=0,
            width=3,
            command=self.minimize_window
        ).pack(side="right", padx=2)
        
        # 关闭按钮
        tk.Button(
            header,
            text="✕",
            bg=HEADER_COLOR,
            fg="white",
            font=("Arial", 12, "bold"),
            bd=0,
            width=3,
            command=self.quit_app
        ).pack(side="right")
        
        # ========== 系统状态区 ==========
        status_frame = tk.Frame(self.root, bg=BG_COLOR)
        status_frame.pack(fill="x", padx=10, pady=10)
        
        # 状态卡片
        status_card = tk.Frame(status_frame, bg=CARD_BG, relief="flat", bd=1)
        status_card.pack(fill="x", pady=5)
        
        # 运行状态
        status_row = tk.Frame(status_card, bg=CARD_BG)
        status_row.pack(fill="x", padx=10, pady=5)
        
        tk.Label(
            status_row,
            text="运行状态：",
            bg=CARD_BG,
            fg=TEXT_COLOR,
            font=("微软雅黑", 9)
        ).pack(side="left")
        
        self.status_indicator = tk.Label(
            status_row,
            text="● 未启动",
            bg=CARD_BG,
            fg="gray",
            font=("微软雅黑", 9, "bold")
        )
        self.status_indicator.pack(side="left")
        
        # 最后查询
        query_row = tk.Frame(status_card, bg=CARD_BG)
        query_row.pack(fill="x", padx=10, pady=5)
        
        tk.Label(
            query_row,
            text="最后查询：",
            bg=CARD_BG,
            fg=TEXT_COLOR,
            font=("微软雅黑", 9)
        ).pack(side="left")
        
        self.last_query_label = tk.Label(
            query_row,
            text="从未",
            bg=CARD_BG,
            fg="gray",
            font=("微软雅黑", 9)
        )
        self.last_query_label.pack(side="left")
        
        # ========== 待回复客户列表 ==========
        list_header = tk.Frame(self.root, bg=BG_COLOR)
        list_header.pack(fill="x", padx=10)
        
        tk.Label(
            list_header,
            text="待回复客户",
            bg=BG_COLOR,
            fg=TEXT_COLOR,
            font=("微软雅黑", 11, "bold")
        ).pack(side="left")
        
        self.customer_count_label = tk.Label(
            list_header,
            text="(0)",
            bg=BG_COLOR,
            fg=BUTTON_COLOR,
            font=("微软雅黑", 11, "bold")
        )
        self.customer_count_label.pack(side="left", padx=5)
        
        # 刷新按钮
        tk.Button(
            list_header,
            text="🔄",
            bg=BG_COLOR,
            fg=TEXT_COLOR,
            font=("Arial", 10),
            bd=0,
            cursor="hand2",
            command=self.refresh_customer_list
        ).pack(side="right")
        
        # 客户列表容器（可滚动）
        list_container = tk.Frame(self.root, bg=BG_COLOR)
        list_container.pack(fill="both", expand=True, padx=10, pady=5)
        
        # 创建Canvas和Scrollbar
        canvas = tk.Canvas(list_container, bg=BG_COLOR, highlightthickness=0)
        scrollbar = tk.Scrollbar(list_container, orient="vertical", command=canvas.yview)
        self.scrollable_frame = tk.Frame(canvas, bg=BG_COLOR)
        
        self.scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        # 默认显示空状态
        self.empty_label = tk.Label(
            self.scrollable_frame,
            text="暂无待回复客户\n点击下方按钮刷新",
            bg=BG_COLOR,
            fg="gray",
            font=("微软雅黑", 10),
            pady=30
        )
        self.empty_label.pack()
        
        # ========== 控制按钮区 ==========
        control_frame = tk.Frame(self.root, bg=BG_COLOR)
        control_frame.pack(fill="x", padx=10, pady=10)
        
        # 开始/暂停按钮
        self.start_stop_btn = tk.Button(
            control_frame,
            text="▶ 开始监听",
            bg=BUTTON_COLOR,
            fg="white",
            font=("微软雅黑", 10, "bold"),
            relief="flat",
            cursor="hand2",
            padx=20,
            pady=8,
            command=self.toggle_monitoring
        )
        self.start_stop_btn.pack(fill="x", pady=3)
        
        # 手动查询按钮
        tk.Button(
            control_frame,
            text="🔄 手动查询",
            bg="white",
            fg=TEXT_COLOR,
            font=("微软雅黑", 9),
            relief="flat",
            cursor="hand2",
            bd=1,
            padx=20,
            pady=6,
            command=self.manual_query
        ).pack(fill="x", pady=3)
        
        # 设置按钮
        tk.Button(
            control_frame,
            text="⚙️ 设置",
            bg="white",
            fg=TEXT_COLOR,
            font=("微软雅黑", 9),
            relief="flat",
            cursor="hand2",
            bd=1,
            padx=20,
            pady=6,
            command=self.open_settings
        ).pack(fill="x", pady=3)
        
        # Cookie导入按钮
        tk.Button(
            control_frame,
            text="🍪 Cookie导入",
            bg="#4CAF50",
            fg="white",
            font=("微软雅黑", 9),
            relief="flat",
            cursor="hand2",
            padx=20,
            pady=6,
            command=self.import_cookies
        ).pack(fill="x", pady=3)
    
    def create_customer_card(self, customer_data):
        """创建客户卡片"""
        card = tk.Frame(self.scrollable_frame, bg=CARD_BG, relief="solid", bd=1)
        card.pack(fill="x", pady=5)
        
        # 客户信息
        info_frame = tk.Frame(card, bg=CARD_BG)
        info_frame.pack(fill="x", padx=10, pady=8)
        
        # 客户昵称
        tk.Label(
            info_frame,
            text=customer_data.get('nick', '未知客户'),
            bg=CARD_BG,
            fg=TEXT_COLOR,
            font=("微软雅黑", 10, "bold")
        ).pack(anchor="w")
        
        # 最后消息
        msg_text = customer_data.get('last_message', '')[:30]
        if len(customer_data.get('last_message', '')) > 30:
            msg_text += "..."
        
        tk.Label(
            info_frame,
            text=f"💬 {msg_text}",
            bg=CARD_BG,
            fg="gray",
            font=("微软雅黑", 9),
            wraplength=300,
            justify="left"
        ).pack(anchor="w", pady=3)
        
        # 时间
        tk.Label(
            info_frame,
            text=f"🕐 {customer_data.get('time', '未知时间')}",
            bg=CARD_BG,
            fg="gray",
            font=("微软雅黑", 8)
        ).pack(anchor="w")
        
        # 操作按钮
        btn_frame = tk.Frame(card, bg=CARD_BG)
        btn_frame.pack(fill="x", padx=10, pady=5)
        
        tk.Button(
            btn_frame,
            text="查看AI回复",
            bg=BUTTON_COLOR,
            fg="white",
            font=("微软雅黑", 9),
            relief="flat",
            cursor="hand2",
            padx=15,
            pady=4,
            command=lambda: self.show_ai_reply(customer_data)
        ).pack(side="left", padx=2)
        
        tk.Button(
            btn_frame,
            text="忽略",
            bg="white",
            fg="gray",
            font=("微软雅黑", 9),
            relief="flat",
            cursor="hand2",
            bd=1,
            padx=15,
            pady=4,
            command=lambda: self.ignore_customer(customer_data)
        ).pack(side="left", padx=2)
    
    def show_ai_reply(self, customer_data):
        """显示AI回复窗口"""
        # 创建新窗口
        reply_window = tk.Toplevel(self.root)
        reply_window.title("AI回复建议")
        reply_window.geometry("400x500")
        reply_window.configure(bg=BG_COLOR)
        reply_window.attributes('-topmost', True)  # 置顶
        
        # 标题
        tk.Label(
            reply_window,
            text=f"客户：{customer_data.get('nick', '未知')}",
            bg=BG_COLOR,
            fg=TEXT_COLOR,
            font=("微软雅黑", 12, "bold")
        ).pack(pady=10)
        
        # 客户消息
        msg_frame = tk.Frame(reply_window, bg=CARD_BG, relief="solid", bd=1)
        msg_frame.pack(fill="x", padx=20, pady=5)
        
        tk.Label(
            msg_frame,
            text="客户消息：",
            bg=CARD_BG,
            fg="gray",
            font=("微软雅黑", 9)
        ).pack(anchor="w", padx=10, pady=5)
        
        tk.Label(
            msg_frame,
            text=customer_data.get('last_message', ''),
            bg=CARD_BG,
            fg=TEXT_COLOR,
            font=("微软雅黑", 10),
            wraplength=350,
            justify="left"
        ).pack(anchor="w", padx=10, pady=5)
        
        # AI回复（可编辑）
        tk.Label(
            reply_window,
            text="AI建议回复：",
            bg=BG_COLOR,
            fg=TEXT_COLOR,
            font=("微软雅黑", 10, "bold")
        ).pack(anchor="w", padx=20, pady=10)
        
        # 这里模拟AI回复，实际要调用AI生成器
        ai_reply_text = scrolledtext.ScrolledText(
            reply_window,
            wrap=tk.WORD,
            width=45,
            height=8,
            font=("微软雅黑", 10),
            bg=CARD_BG,
            fg=TEXT_COLOR
        )
        ai_reply_text.pack(padx=20, pady=5)
        ai_reply_text.insert("1.0", "您好！我是AI客服，很高兴为您服务。\n关于您的问题，我需要了解更多详情，请问您具体需要什么帮助？")
        
        # 操作按钮
        btn_frame = tk.Frame(reply_window, bg=BG_COLOR)
        btn_frame.pack(pady=20)
        
        tk.Button(
            btn_frame,
            text="✓ 发送",
            bg=BUTTON_COLOR,
            fg="white",
            font=("微软雅黑", 10, "bold"),
            relief="flat",
            cursor="hand2",
            padx=30,
            pady=8,
            command=lambda: self.send_reply(customer_data, ai_reply_text.get("1.0", "end-1c"), reply_window)
        ).pack(side="left", padx=5)
        
        tk.Button(
            btn_frame,
            text="✗ 取消",
            bg="white",
            fg="gray",
            font=("微软雅黑", 10),
            relief="flat",
            cursor="hand2",
            bd=1,
            padx=30,
            pady=8,
            command=reply_window.destroy
        ).pack(side="left", padx=5)
    
    def send_reply(self, customer_data, reply_text, window):
        """发送回复"""
        print(f"[发送回复] 客户：{customer_data.get('nick')}")
        print(f"[发送回复] 内容：{reply_text}")
        
        # 这里调用实际的发送函数
        # send_message(customer_data['nick'], reply_text)
        
        window.destroy()
        self.refresh_customer_list()
    
    def ignore_customer(self, customer_data):
        """忽略客户"""
        print(f"[忽略] 客户：{customer_data.get('nick')}")
        self.refresh_customer_list()
    
    def refresh_customer_list(self):
        """刷新客户列表"""
        print("[刷新] 客户列表")
        
        # 清空现有列表
        for widget in self.scrollable_frame.winfo_children():
            widget.destroy()
        
        # 这里应该调用实际的查询函数获取待回复客户
        # pending_customers = get_pending_customers()
        
        # 模拟数据（实际应从数据库读取）
        self.pending_customers = [
            {"nick": "tb311101860", "last_message": "在吗？", "time": "10:23"},
            {"nick": "tb542556611", "last_message": "多少钱？", "time": "10:18"},
            {"nick": "买家ABC", "last_message": "什么时候发货？", "time": "09:45"},
        ]
        
        # 更新计数
        self.customer_count_label.config(text=f"({len(self.pending_customers)})")
        
        if self.pending_customers:
            # 显示客户卡片
            for customer in self.pending_customers:
                self.create_customer_card(customer)
        else:
            # 显示空状态
            tk.Label(
                self.scrollable_frame,
                text="✓ 太棒了！所有客户都已回复",
                bg=BG_COLOR,
                fg="green",
                font=("微软雅黑", 10),
                pady=30
            ).pack()
        
        # 更新最后查询时间
        self.last_query_label.config(text=datetime.now().strftime("%H:%M:%S"))
    
    def toggle_monitoring(self):
        """切换监听状态"""
        if self.system_status == "未启动":
            # 启动监控
            self.system_status = "运行中"
            self.status_indicator.config(text="● 运行中", fg="green")
            self.start_stop_btn.config(text="⏸ 暂停监听")
            print("[系统] 开始监听")
            
            # 启动事件监听器（监听千牛弹窗）
            self.event_listener.start()
            print("[事件驱动] 已启动千牛弹窗监听")
            
            # 在后台启动浏览器（用于查询）
            self.is_monitoring = True
            self.monitoring_thread = threading.Thread(target=self.start_browser_background)
            self.monitoring_thread.daemon = True
            self.monitoring_thread.start()
            
        else:
            # 停止监控
            self.system_status = "未启动"
            self.status_indicator.config(text="● 已暂停", fg="orange")
            self.start_stop_btn.config(text="▶ 开始监听")
            print("[系统] 暂停监听")
            
            # 停止事件监听器
            self.event_listener.stop()
            
            # 停止监控
            self.is_monitoring = False
            
            # 关闭浏览器
            if self.engine:
                try:
                    self.engine.close()
                    print("[浏览器] 已关闭")
                except:
                    pass
                self.engine = None
    
    def start_browser_background(self):
        """后台启动浏览器（供事件触发时使用）"""
        try:
            print("[后台] 正在启动Playwright浏览器...")
            self.engine = QianniuEnginePlaywright()
            self.engine.start_browser()
            print("[后台] 浏览器启动成功，等待事件触发查询...")
            
            # 浏览器启动后，保持运行，等待事件触发
            while self.is_monitoring:
                time.sleep(1)
                
        except Exception as e:
            print(f"[后台] 浏览器启动失败: {e}")
            import traceback
            traceback.print_exc()
            
            self.root.after(0, lambda: self.status_indicator.config(text="● 启动失败", fg="red"))
            self.root.after(0, lambda: self.start_stop_btn.config(text="▶ 开始监听"))
            self.system_status = "未启动"
            self.is_monitoring = False
    
    def on_qianniu_message(self, notification_info):
        """
        千牛新消息回调（事件触发）
        
        Args:
            notification_info: 通知信息
                - customer: 客户昵称
                - message: 消息预览
                - time: 时间
        """
        print(f"\n[事件触发] 检测到新消息！")
        print(f"  客户: {notification_info.get('customer')}")
        print(f"  消息: {notification_info.get('message')}")
        
        # 触发查询（在新线程中执行，避免阻塞事件监听）
        def do_query():
            try:
                if not self.engine:
                    print("[事件触发] 浏览器未启动，跳过查询")
                    return
                
                print("[事件触发] 开始查询千牛消息...")
                
                result = self.engine.查询员工消息("定义新趋势")
                
                if result and result.get('success'):
                    # 保存到数据库
                    for msg in result.get('messages', []):
                        self.db.保存聊天记录(
                            msg.get('nick'),
                            msg.get('message'),
                            msg.get('time'),
                            msg.get('direction')
                        )
                    
                    print(f"[事件触发] 查询成功，获取 {len(result.get('messages', []))} 条消息")
                    
                    # 刷新UI
                    self.root.after(0, self.refresh_customer_list_from_db)
                else:
                    print("[事件触发] 查询失败")
                    
            except Exception as e:
                print(f"[事件触发] 查询出错: {e}")
        
        # 在新线程中执行查询
        threading.Thread(target=do_query, daemon=True).start()
    
    def start_monitoring_loop(self):
        """监控循环 - 在后台线程中运行"""
        try:
            # 1. 启动浏览器
            print("[监控] 正在启动Playwright浏览器...")
            self.engine = QianniuEnginePlaywright()
            self.engine.start_browser()
            print("[监控] 浏览器启动成功！")
            
            # 2. 监控循环
            while self.is_monitoring:
                try:
                    print("[监控] 开始查询千牛消息...")
                    
                    # 查询消息
                    result = self.engine.查询员工消息("定义新趋势")  # TODO: 从配置读取员工账号
                    
                    if result and result.get('success'):
                        # 保存到数据库
                        for msg in result.get('messages', []):
                            self.db.保存聊天记录(
                                msg.get('nick'),
                                msg.get('message'),
                                msg.get('time'),
                                msg.get('direction')
                            )
                        
                        print(f"[监控] 查询成功，获取 {len(result.get('messages', []))} 条消息")
                        
                        # 刷新UI显示待回复客户
                        self.root.after(0, self.refresh_customer_list_from_db)
                    else:
                        print("[监控] 查询失败")
                    
                    # 等待30秒再次查询
                    for i in range(30):
                        if not self.is_monitoring:
                            break
                        time.sleep(1)
                        
                except Exception as e:
                    print(f"[监控] 查询出错: {e}")
                    time.sleep(10)  # 出错后等待10秒
            
        except Exception as e:
            print(f"[监控] 启动失败: {e}")
            import traceback
            traceback.print_exc()
            
            # 更新UI状态
            self.root.after(0, lambda: self.status_indicator.config(text="● 启动失败", fg="red"))
            self.root.after(0, lambda: self.start_stop_btn.config(text="▶ 开始监听"))
            self.system_status = "未启动"
            self.is_monitoring = False
    
    def refresh_customer_list_from_db(self):
        """从数据库刷新待回复客户列表"""
        try:
            # 调用检测器获取待回复客户
            pending_list = self.detector.检测待回复()
            
            # 清空现有列表
            for widget in self.scrollable_frame.winfo_children():
                widget.destroy()
            
            # 转换为UI需要的格式
            self.pending_customers = []
            for item in pending_list:
                customer = {
                    "nick": item.get('客户昵称', ''),
                    "last_message": item.get('最后消息', '')[:50],
                    "time": item.get('时间', '')
                }
                self.pending_customers.append(customer)
            
            # 更新计数
            self.customer_count_label.config(text=f"({len(self.pending_customers)})")
            
            if self.pending_customers:
                # 显示客户卡片
                for customer in self.pending_customers:
                    self.create_customer_card(customer)
            else:
                # 显示空状态
                tk.Label(
                    self.scrollable_frame,
                    text="✓ 太棒了！所有客户都已回复",
                    bg=BG_COLOR,
                    fg="green",
                    font=("微软雅黑", 10),
                    pady=30
                ).pack()
            
            # 更新最后查询时间
            self.last_query_label.config(text=datetime.now().strftime("%H:%M:%S"))
            
        except Exception as e:
            print(f"[Error] 刷新客户列表失败: {e}")
    
    def load_pending_customers_on_start(self):
        """启动时加载待回复客户"""
        try:
            print("[启动] 正在从数据库加载待回复客户...")
            
            # 从数据库获取待回复客户
            pending_list = self.detector.检测待回复(hours=48)  # 查询最近48小时
            
            print(f"[启动] 找到 {len(pending_list)} 个待回复客户")
            
            # 清空现有列表
            for widget in self.scrollable_frame.winfo_children():
                widget.destroy()
            
            # 转换为UI格式
            self.pending_customers = []
            for item in pending_list:
                customer = {
                    "nick": item.get('客户昵称', ''),
                    "last_message": item.get('最后消息', '')[:50],
                    "time": item.get('时间', '')
                }
                self.pending_customers.append(customer)
            
            # 更新计数
            self.customer_count_label.config(text=f"({len(self.pending_customers)})")
            
            if self.pending_customers:
                # 显示客户卡片
                for customer in self.pending_customers:
                    self.create_customer_card(customer)
                print(f"[启动] 已显示 {len(self.pending_customers)} 个待回复客户")
            else:
                # 显示空状态
                tk.Label(
                    self.scrollable_frame,
                    text="暂无待回复客户\n点击下方按钮刷新",
                    bg=BG_COLOR,
                    fg="gray",
                    font=("微软雅黑", 10),
                    pady=30
                ).pack()
                print("[启动] 当前没有待回复客户")
            
            # 更新最后查询时间
            self.last_query_label.config(text=datetime.now().strftime("%H:%M:%S"))
            
        except Exception as e:
            print(f"[Error] 加载待回复客户失败: {e}")
            import traceback
            traceback.print_exc()
    
    def manual_query(self):
        """手动查询"""
        print("[手动] 开始查询...")
        
        if not self.engine:
            print("[手动] 浏览器未启动，请先点击'开始监听'")
            return
        
        # 在新线程中执行查询
        def do_query():
            try:
                result = self.engine.查询员工消息("定义新趋势")
                if result and result.get('success'):
                    for msg in result.get('messages', []):
                        self.db.保存聊天记录(
                            msg.get('nick'),
                            msg.get('message'),
                            msg.get('time'),
                            msg.get('direction')
                        )
                    self.root.after(0, self.refresh_customer_list_from_db)
            except Exception as e:
                print(f"[手动] 查询失败: {e}")
        
        threading.Thread(target=do_query, daemon=True).start()
    
    
    def open_settings(self):
        """打开设置窗口"""
        print("[设置] 打开设置窗口")
        # TODO: 创建设置窗口
    
    def import_cookies(self):
        """Cookie导入窗口"""
        # 创建导入窗口
        cookie_window = tk.Toplevel(self.root)
        cookie_window.title("Cookie导入 - 从千牛工作台")
        cookie_window.geometry("600x700")
        cookie_window.configure(bg=BG_COLOR)
        cookie_window.attributes('-topmost', True)
        
        # 标题
        tk.Label(
            cookie_window,
            text="🍪 Cookie导入工具",
            bg=BG_COLOR,
            fg=TEXT_COLOR,
            font=("微软雅黑", 14, "bold")
        ).pack(pady=15)
        
        # 说明文字
        instruction_frame = tk.Frame(cookie_window, bg=CARD_BG, relief="solid", bd=1)
        instruction_frame.pack(fill="x", padx=20, pady=10)
        
        instruction_text = """使用步骤：
        
1. 打开千牛工作台（内置浏览器）
2. 按 F12 打开开发者工具
3. 点击 "Application" 标签
4. 左侧找到 "Cookies" → 展开 → 选择 taobao.com 域名
5. 在Cookie列表中，全选所有Cookie（Ctrl+A）
6. 右键 → Copy（复制）
7. 粘贴到下面的文本框
8. 点击"导入Cookie"按钮"""
        
        tk.Label(
            instruction_frame,
            text=instruction_text,
            bg=CARD_BG,
            fg=TEXT_COLOR,
            font=("微软雅黑", 9),
            justify="left",
            padx=15,
            pady=15
        ).pack()
        
        # Cookie输入框
        tk.Label(
            cookie_window,
            text="请粘贴Cookie内容：",
            bg=BG_COLOR,
            fg=TEXT_COLOR,
            font=("微软雅黑", 10, "bold")
        ).pack(anchor="w", padx=20, pady=5)
        
        cookie_text = scrolledtext.ScrolledText(
            cookie_window,
            wrap=tk.WORD,
            width=70,
            height=15,
            font=("Consolas", 9),
            bg=CARD_BG,
            fg=TEXT_COLOR
        )
        cookie_text.pack(padx=20, pady=5)
        
        # 状态标签
        status_label = tk.Label(
            cookie_window,
            text="",
            bg=BG_COLOR,
            fg="gray",
            font=("微软雅黑", 9)
        )
        status_label.pack(pady=5)
        
        # 导入按钮
        def do_import():
            cookie_content = cookie_text.get("1.0", "end-1c").strip()
            
            if not cookie_content:
                status_label.config(text="❌ 请先粘贴Cookie内容", fg="red")
                return
            
            try:
                status_label.config(text="正在导入Cookie...", fg="orange")
                cookie_window.update()
                
                # 解析Cookie
                cookies = self.parse_cookie_from_devtools(cookie_content)
                
                if not cookies:
                    status_label.config(text="❌ Cookie解析失败，请检查格式", fg="red")
                    return
                
                # 保存Cookie
                import json
                cookie_file = "imported_cookies.json"
                with open(cookie_file, 'w', encoding='utf-8') as f:
                    json.dump(cookies, f, ensure_ascii=False, indent=2)
                
                status_label.config(
                    text=f"✅ 成功导入 {len(cookies)} 个Cookie！\n" + 
                         f"已保存到: {cookie_file}\n" +
                         "下次启动Playwright将自动使用这些Cookie",
                    fg="green"
                )
                
                print(f"[Cookie] 导入成功：{len(cookies)} 个Cookie")
                
            except Exception as e:
                status_label.config(text=f"❌ 导入失败: {str(e)}", fg="red")
                print(f"[Error] Cookie导入失败: {e}")
        
        btn_frame = tk.Frame(cookie_window, bg=BG_COLOR)
        btn_frame.pack(pady=15)
        
        tk.Button(
            btn_frame,
            text="✓ 导入Cookie",
            bg=BUTTON_COLOR,
            fg="white",
            font=("微软雅黑", 10, "bold"),
            relief="flat",
            cursor="hand2",
            padx=30,
            pady=10,
            command=do_import
        ).pack(side="left", padx=5)
        
        tk.Button(
            btn_frame,
            text="✗ 取消",
            bg="white",
            fg="gray",
            font=("微软雅黑", 10),
            relief="flat",
            cursor="hand2",
            bd=1,
            padx=30,
            pady=10,
            command=cookie_window.destroy
        ).pack(side="left", padx=5)
    
    def parse_cookie_from_devtools(self, cookie_text):
        """解析Cookie - 支持两种格式"""
        cookies = []
        
        try:
            cookie_text = cookie_text.strip()
            
            # 检测Cookie格式
            # 如果包含分号，就是Cookie字符串格式
            if '; ' in cookie_text and '\t' not in cookie_text:
                print("[Parse] 检测到Cookie字符串格式（分号分隔）")
                return self._parse_cookie_string(cookie_text)
            else:
                print("[Parse] 检测到Chrome表格格式（Tab分隔）")
                return self._parse_cookie_table(cookie_text)
            
        except Exception as e:
            print(f"[Error] Cookie解析失败: {e}")
            import traceback
            traceback.print_exc()
            return []
    
    def _parse_cookie_string(self, cookie_str):
        """解析Cookie字符串格式（分号分隔）"""
        cookies = []
        
        # 分割Cookie字符串
        cookie_pairs = cookie_str.split('; ')
        
        for pair in cookie_pairs:
            if '=' in pair:
                name, value = pair.split('=', 1)
                name = name.strip()
                value = value.strip()
                
                if name and value:
                    cookie = {
                        "name": name,
                        "value": value,
                        "domain": ".taobao.com",
                        "path": "/",
                        "expires": -1,
                        "httpOnly": False,
                        "secure": False,
                        "sameSite": "Lax"
                    }
                    cookies.append(cookie)
        
        print(f"[Parse] 解析到 {len(cookies)} 个Cookie")
        return cookies
    
    def _parse_cookie_table(self, cookie_text):
        """解析Chrome表格格式（Tab分隔）"""
        cookies = []
        lines = cookie_text.strip().split('\n')
        
        for line in lines:
            if not line.strip():
                continue
            
            # 分割字段（Tab分隔）
            parts = line.split('\t')
            
            if len(parts) >= 2:
                # 通常格式：Name  Value  Domain  Path  Expires...
                name = parts[0].strip()
                value = parts[1].strip() if len(parts) > 1 else ""
                domain = parts[2].strip() if len(parts) > 2 else ".taobao.com"
                path = parts[3].strip() if len(parts) > 3 else "/"
                
                # 过滤掉空的Cookie
                if name and value:
                    cookie = {
                        "name": name,
                        "value": value,
                        "domain": domain if domain.startswith('.') else f".{domain}",
                        "path": path,
                        "expires": -1,
                        "httpOnly": False,
                        "secure": False,
                        "sameSite": "Lax"
                    }
                    cookies.append(cookie)
        
        print(f"[Parse] 解析到 {len(cookies)} 个Cookie")
        return cookies
    
    def follow_qianniu_window(self):
        """跟随千牛窗口（吸附功能）"""
        import win32process
        import psutil
        
        while self.running:
            try:
                # 查找千牛窗口
                hwnd = self.find_qianniu_window()
                
                if hwnd:
                    if win32gui.IsIconic(hwnd):
                        self.root.withdraw()
                        time.sleep(0.2)
                        continue
                    
                    try:
                        rect = win32gui.GetWindowRect(hwnd)
                        x, y, x2, y2 = rect
                        
                        if x <= -1000 or y <= -1000:
                            self.root.withdraw()
                            continue
                        
                        self.root.deiconify()
                        
                        # 计算位置：在千牛左边
                        my_x = x - SIDEBAR_WIDTH
                        my_y = y
                        my_h = y2 - y
                        
                        geo_str = f"{SIDEBAR_WIDTH}x{my_h}+{my_x}+{my_y}"
                        if self.root.geometry() != geo_str:
                            self.root.geometry(geo_str)
                    except:
                        pass
                else:
                    self.root.withdraw()
            except Exception as e:
                print(f"Error: {e}")
            
            time.sleep(0.02)
    
    def find_qianniu_window(self):
        """查找千牛窗口"""
        import win32process
        import psutil
        
        found_windows = []
        
        def enum_handler(hwnd, ctx):
            if win32gui.IsWindowVisible(hwnd):
                try:
                    _, pid = win32process.GetWindowThreadProcessId(hwnd)
                    proc_name = psutil.Process(pid).name().lower()
                    
                    if "aliworkbench" in proc_name or "qianniu" in proc_name:
                        rect = win32gui.GetWindowRect(hwnd)
                        w = rect[2] - rect[0]
                        h = rect[3] - rect[1]
                        title = win32gui.GetWindowText(hwnd)
                        
                        if w > 600 and h > 500:
                            if "工作台" not in title:
                                ctx.append((hwnd, w, h, title))
                except:
                    pass
        
        win32gui.EnumWindows(enum_handler, found_windows)
        
        if found_windows:
            found_windows.sort(key=lambda x: x[1]*x[2], reverse=True)
            return found_windows[0][0]
        
        return None
    
    def minimize_window(self):
        """最小化窗口"""
        self.root.withdraw()
    
    def quit_app(self):
        """退出程序"""
        self.running = False
        self.root.quit()
    
    def run(self):
        """启动主循环"""
        self.root.mainloop()


if __name__ == "__main__":
    print("=" * 60)
    print("千牛AI客服管理界面")
    print("=" * 60)
    
    app = AICustomerServiceUI()
    app.run()
