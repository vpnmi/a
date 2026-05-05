"""
千牛消息事件监听器
监听千牛弹窗通知，触发查询
"""

import uiautomation as auto
import time
from datetime import datetime
import threading

class QianniuEventListener:
    """千牛事件监听器 - 监听弹窗消息"""
    
    def __init__(self, on_message_callback=None):
        """
        初始化监听器
        
        Args:
            on_message_callback: 检测到新消息时的回调函数
        """
        self.on_message_callback = on_message_callback
        self.is_listening = False
        self.listen_thread = None
        self.seen_windows = set()  # 记录已见过的窗口
        
    def start(self):
        """启动监听"""
        if self.is_listening:
            print("[事件监听] 已在运行中")
            return
        
        self.is_listening = True
        self.listen_thread = threading.Thread(target=self._listen_loop, daemon=True)
        self.listen_thread.start()
        print("[事件监听] 已启动千牛消息监听")
    
    def stop(self):
        """停止监听"""
        self.is_listening = False
        if self.listen_thread:
            self.listen_thread.join(timeout=2)
        print("[事件监听] 已停止监听")
    
    def _listen_loop(self):
        """监听循环（在后台线程中运行）"""
        print("[事件监听] 监听循环已启动")
        
        while self.is_listening:
            try:
                # 获取所有窗口
                root = auto.GetRootControl()
                
                for win in root.GetChildren():
                    if not win.Name:
                        continue
                    
                    # 检测千牛通知窗口
                    if self._is_qianniu_notification(win):
                        window_id = self._get_window_id(win)
                        
                        # 如果是新窗口
                        if window_id not in self.seen_windows:
                            self.seen_windows.add(window_id)
                            
                            # 提取通知信息
                            notification_info = self._extract_notification_info(win)
                            
                            if notification_info:
                                print(f"\n[事件监听] 检测到新消息！")
                                print(f"  时间: {datetime.now().strftime('%H:%M:%S')}")
                                print(f"  客户: {notification_info.get('customer', '未知')}")
                                print(f"  消息: {notification_info.get('message', '未知')}")
                                
                                # 触发回调
                                if self.on_message_callback:
                                    try:
                                        self.on_message_callback(notification_info)
                                    except Exception as e:
                                        print(f"[事件监听] 回调执行失败: {e}")
                
                # 每0.5秒检查一次（响应更快）
                time.sleep(0.5)
                
            except Exception as e:
                # 忽略错误，继续监听
                pass
        
        print("[事件监听] 监听循环已退出")
    
    def _is_qianniu_notification(self, win):
        """判断是否是千牛通知窗口"""
        try:
            rect = win.BoundingRectangle
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            
            # 通知窗口特征：
            # 1. 小窗口（宽度 200-500，高度 50-300）
            # 2. 位于屏幕右下角或右上角
            # 3. 标题可能包含关键词
            
            if 200 < w < 500 and 50 < h < 300:
                # 检查窗口位置（通常在屏幕右侧）
                if rect.right > 1000:  # 简单判断：x坐标大于1000说明在右侧
                    return True
            
            return False
            
        except:
            return False
    
    def _get_window_id(self, win):
        """获取窗口唯一ID"""
        try:
            rect = win.BoundingRectangle
            return f"{win.Name}_{rect.left}_{rect.top}_{rect.right}_{rect.bottom}"
        except:
            return f"{win.Name}_{time.time()}"
    
    def _extract_notification_info(self, win):
        """提取通知窗口的信息"""
        try:
            info = {
                'customer': None,
                'message': None,
                'time': datetime.now().strftime('%H:%M:%S')
            }
            
            # 递归读取窗口所有文本
            texts = []
            
            def 递归读取文本(control, depth=0):
                """递归读取控件文本"""
                if depth > 5:  # 限制深度
                    return
                
                try:
                    # 读取控件名称
                    if control.Name and control.Name.strip():
                        text = control.Name.strip()
                        if text and len(text) < 200:  # 过滤过长的文本
                            texts.append(text)
                    
                    # 尝试读取值
                    try:
                        value = control.GetValuePattern().Value
                        if value and value.strip() and len(value) < 200:
                            texts.append(value.strip())
                    except:
                        pass
                    
                    # 递归子控件
                    for child in control.GetChildren():
                        递归读取文本(child, depth + 1)
                        
                except:
                    pass
            
            # 从窗口根节点开始
            递归读取文本(win)
            
            # 去重
            texts = list(dict.fromkeys(texts))
            
            # 尝试识别客户昵称和消息
            if texts:
                # 第一个非空文本通常是客户昵称
                if len(texts) >= 1:
                    info['customer'] = texts[0]
                
                # 第二个通常是消息预览
                if len(texts) >= 2:
                    info['message'] = texts[1]
                
                # 如果只有一个文本，可能是消息内容
                if len(texts) == 1:
                    info['message'] = texts[0]
            
            # 如果提取到了信息，返回
            if info['customer'] or info['message']:
                return info
            
            return None
            
        except Exception as e:
            print(f"[事件监听] 提取信息失败: {e}")
            return None


# 测试代码
if __name__ == "__main__":
    def on_new_message(info):
        """新消息回调"""
        print(f"\n【回调触发】")
        print(f"  客户: {info.get('customer')}")
        print(f"  消息: {info.get('message')}")
        print(f"  → 这里可以触发查询操作！")
    
    listener = QianniuEventListener(on_message_callback=on_new_message)
    
    print("=" * 60)
    print("千牛事件监听器测试")
    print("=" * 60)
    print("\n等待千牛弹窗消息...")
    print("请在千牛中触发一条新消息\n")
    
    listener.start()
    
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n\n停止监听...")
        listener.stop()
