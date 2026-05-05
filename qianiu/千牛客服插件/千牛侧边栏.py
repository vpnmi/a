import tkinter as tk
import win32gui
import threading
import time

# 配置
TARGET_WINDOW_TITLE = "千牛"  # 目标窗口标题关键词（可以根据实际情况修改，比如 "工作台"）
SIDEBAR_WIDTH = 250         # 侧边栏宽度
BG_COLOR = "#f0f0f0"        # 背景色

class QianniuSideBar:
    def __init__(self):
        print(">>> 程序已启动，正在初始化界面...")
        self.root = tk.Tk()
        self.root.title("千牛伴侣")
        self.root.overrideredirect(True) # 无边框模式
        self.root.configure(bg=BG_COLOR)
        # 窗口置顶，保证不被遮挡
        self.root.attributes('-topmost', True)
        
        # 界面布局
        self.create_ui()
        print(">>> 界面初始化完成，准备启动吸附线程...")
        
        # 启动吸附线程
        self.running = True
        self.tick_count = 0
        self.thread = threading.Thread(target=self.follow_target_loop)
        self.thread.daemon = True
        self.thread.start()
        
    def create_ui(self):
        # 标题栏
        title_frame = tk.Frame(self.root, bg="#FF6600", height=40)
        title_frame.pack(fill="x", side="top")
        tk.Label(title_frame, text="千牛自动填表助手", bg="#FF6600", fg="white", font=("微软雅黑", 12, "bold")).pack(pady=8)
        
        # 功能区
        content_frame = tk.Frame(self.root, bg=BG_COLOR)
        content_frame.pack(fill="both", expand=True, padx=10, pady=10)
        
        self.status_label = tk.Label(content_frame, text="正在搜索千牛窗口...", bg=BG_COLOR, font=("微软雅黑", 10), fg="gray")
        self.status_label.pack(pady=5)
        
        # --- 新增：客户名字大字显示 ---
        self.customer_name_label = tk.Label(content_frame, text="等待聊天...", bg=BG_COLOR, font=("微软雅黑", 16, "bold"), fg="#333")
        self.customer_name_label.pack(pady=10)
        
        # 模拟按钮
        btn1 = tk.Button(content_frame, text="一键提取护照", bg="white", width=20, height=2, command=self.on_btn_click)
        btn1.pack(pady=5)
        
        btn2 = tk.Button(content_frame, text="自动填写表单", bg="white", width=20, height=2)
        btn2.pack(pady=5)
        
        # 退出按钮
        close_btn = tk.Button(self.root, text="退出助手", bg="#333", fg="white", command=self.quit_app)
        close_btn.pack(side="bottom", fill="x")

    def follow_target_loop(self):
        """核心逻辑：循环检测千牛位置并跟随"""
        while self.running:
            try:
                # 1. 查找千牛窗口
                hwnd = self.find_qianniu_window()
                
                if hwnd:
                    # 2. 判断是否最小化
                    if win32gui.IsIconic(hwnd):
                        self.root.withdraw() # 隐藏自己
                        time.sleep(0.2)
                        continue

                    # 3. 获取千牛的位置和大小
                    try:
                        rect = win32gui.GetWindowRect(hwnd)
                        x, y, x2, y2 = rect
                        w = x2 - x
                        h = y2 - y
                        
                        # 再次确认不是负数坐标 (双重保险)
                        if x <= -1000 or y <= -1000:
                            self.root.withdraw()
                            continue

                        self.root.deiconify() # 显示窗口
                        
                        # 4. 计算我的位置：在千牛左边
                        my_x = x - SIDEBAR_WIDTH
                        my_y = y
                        my_h = h
                        
                        # 调整位置 (geometry格式: '宽x高+x+y')
                        geo_str = f"{SIDEBAR_WIDTH}x{my_h}+{my_x}+{my_y}"
                        if self.root.geometry() != geo_str: # 只有位置变了才设置，减少闪烁
                            self.root.geometry(geo_str)
                        
                        # 更新状态文本 (防抖动：只有变了才刷)
                        status_txt = f"✅ 已吸附千牛\n位置: ({x}, {y})"
                        if self.status_label.cget("text") != status_txt:
                             self.status_label.config(text=status_txt, fg="green")

                        # --- 新增：读取客户名字 (每1秒读一次) ---
                        self.tick_count += 1
                        if self.tick_count % 30 == 0: # 约0.6秒一次
                            try:
                                # 1. 再次获取窗口标题（这次是为了读名字）
                                full_title = win32gui.GetWindowText(hwnd)
                                
                                # 2. 简单的名字提取逻辑
                                clean_name = full_title.replace("千牛", "").replace("工作台", "").strip()
                                clean_name = clean_name.replace("定义新趋势", "").replace("-", "").strip()
                                
                                # 3. 显示在界面上 (防抖动)
                                display_text = f"正在服务:\n{clean_name}" if clean_name else "等待聊天..."
                                fg_color = "blue" if clean_name else "gray"
                                
                                if self.customer_name_label.cget("text") != display_text:
                                    self.customer_name_label.config(text=display_text, fg=fg_color)
                                    self.current_customer = clean_name
                            except:
                                pass
                    except:
                        pass
                        
                else:
                    # 没找到窗口（可能最小化到托盘了，或者关了）
                    # 既然找不到，我也得消失，不能傻站着
                    self.root.withdraw()
                    if self.tick_count % 50 == 0: # 每隔几秒打印一次，别刷屏
                        print(f"[{self.tick_count}] 未找到千牛窗口 (或已被最小化)，侧边栏暂时隐藏等待中...")
                    # self.status_label.config(text="❌ 未找到千牛窗口\n请打开千牛客户端", fg="red")
                    
            except Exception as e:
                print(f"Error: {e}")
                
            time.sleep(0.02) # 刷新率 (0.02秒一次，保证丝滑)

    def find_qianniu_window(self):
        """通用版逻辑：检查进程名 AliWorkbench.exe + 排除工作台"""
        import win32process
        import psutil
        
        found_windows = []
        
        def enum_handler(hwnd, ctx):
            if win32gui.IsWindowVisible(hwnd):
                try:
                    # 1. 获取窗口的 PID (进程ID)
                    _, pid = win32process.GetWindowThreadProcessId(hwnd)
                    # 2. 查户口：这是哪个软件开的窗口？
                    proc_name = psutil.Process(pid).name().lower()
                    
                    # 3. 只认千牛的主进程 (通常是 AliWorkbench.exe)
                    if "aliworkbench" in proc_name or "qianniu" in proc_name:
                        rect = win32gui.GetWindowRect(hwnd)
                        w = rect[2] - rect[0]
                        h = rect[3] - rect[1]
                        title = win32gui.GetWindowText(hwnd)
                        
                        # 4. 尺寸过滤 (大窗口)
                        if w > 600 and h > 500:
                            # 5. 排除工作台，剩下的就是聊天窗
                            if "工作台" not in title:
                                ctx.append((hwnd, w, h, title))
                                # print(f"候选窗口: {title} | 进程: {proc_name}")
                except:
                    pass
        
        win32gui.EnumWindows(enum_handler, found_windows)
        
        if found_windows:
            # 这里的排序逻辑是：优先找面积最大的，防止抓到登录框之类的
            found_windows.sort(key=lambda x: x[1]*x[2], reverse=True)
            return found_windows[0][0]
            
        return None

    def on_btn_click(self):
        # 懒加载：只有点了按钮才去导入引擎，防止启动太慢
        try:
            from qianniu_engine import QianniuEngine
        except ImportError:
            print("❌ 找不到 qianniu_engine.py，请确认文件就在旁边")
            return

        name = getattr(self, 'current_customer', None)
        if not name or "等待" in name:
            print("⚠️ 还没有识别到客户名字，请先在千牛里点开一个人的聊天窗")
            return
            
        print(f"🚀 开始提取 [{name}] 的护照...")
        self.status_label.config(text=f"正在搜索: {name}...", fg="blue")
        
        # 启动后台引擎 (单例模式)
        if not hasattr(self, 'engine') or self.engine is None:
            self.engine = QianniuEngine()
            # 注意：这会打开一个新浏览器窗口！
            
        # 异步运行，不要卡死界面
        def run_search():
            res = self.engine.search_passport(name)
            print(f"查询结果: {res}")
            
            # 更新UI
            if res['status'] == 'success':
                 count = len(res.get('data', []))
                 self.status_label.config(text=f"✅ 成功! 发现{count}张图片", fg="green")
            else:
                 self.status_label.config(text=f"❌ 失败: {res['msg']}", fg="red")
                 
        threading.Thread(target=run_search).start()
        
    def quit_app(self):
        self.running = False
        self.root.quit()

if __name__ == "__main__":
    app = QianniuSideBar()
    app.root.mainloop()
