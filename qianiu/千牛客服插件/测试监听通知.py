"""
测试监听 Windows 通知
方法：监听千牛进程的窗口变化
"""

import uiautomation as auto
import time
from datetime import datetime

def 监听千牛通知():
    """监听千牛的通知窗口"""
    print("=" * 60)
    print("千牛通知监听器")
    print("=" * 60)
    print("\n开始监听千牛通知...")
    print("请在千牛中触发一条新消息，看看能否捕获。\n")
    
    seen_windows = set()  # 记录已见过的窗口
    
    while True:
        try:
            # 获取所有窗口
            root = auto.GetRootControl()
            
            for win in root.GetChildren():
                if not win.Name:
                    continue
                
                # 检测可能是通知的窗口
                # 通知窗口特征：
                # 1. 标题可能包含"账号"、"联系人"等
                # 2. 窗口较小
                # 3. 位于屏幕右下角
                
                rect = win.BoundingRectangle
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                
                # 通知窗口通常是小窗口（宽度 300-400，高度 100-200）
                if 200 < w < 500 and 50 < h < 300:
                    # 检查是否是新窗口
                    window_id = f"{win.Name}_{rect.left}_{rect.top}"
                    
                    if window_id not in seen_windows:
                        seen_windows.add(window_id)
                        
                        # 尝试读取窗口内容
                        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] 检测到新窗口！")
                        print(f"  标题: {win.Name}")
                        print(f"  位置: ({rect.left}, {rect.top})")
                        print(f"  大小: {w} x {h}")
                        
                        # 尝试读取窗口内的文本（递归读取所有子控件）
                        try:
                            texts = []
                            
                            def 递归读取文本(control, depth=0):
                                """递归读取控件及其子控件的文本"""
                                try:
                                    # 读取当前控件的名称
                                    if control.Name and control.Name.strip():
                                        texts.append(f"{'  ' * depth}→ {control.Name}")
                                    
                                    # 尝试读取文本内容（Text 属性）
                                    try:
                                        text_value = control.GetValuePattern().Value
                                        if text_value and text_value.strip():
                                            texts.append(f"{'  ' * depth}  [值] {text_value}")
                                    except:
                                        pass
                                    
                                    # 递归读取子控件
                                    for child in control.GetChildren():
                                        递归读取文本(child, depth + 1)
                                except:
                                    pass
                            
                            # 从窗口根节点开始递归
                            递归读取文本(win)
                            
                            if texts:
                                print(f"  内容:")
                                for text in texts:
                                    print(f"    {text}")
                            else:
                                print(f"  内容: (无法读取)")
                                
                            # 如果无法读取，尝试截图 + OCR
                            print(f"\n  尝试截图 OCR...")
                            try:
                                from PIL import Image
                                import win32gui
                                import win32ui
                                import win32con
                                import pytesseract
                                
                                # 配置 Tesseract
                                pytesseract.pytesseract.tesseract_cmd = r'C:\Program Files\Tesseract-OCR\tesseract.exe'
                                
                                # 获取窗口句柄
                                hwnd = win32gui.FindWindow(None, win.Name)
                                
                                if hwnd:
                                    # 截图通知窗口
                                    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                                    width = right - left
                                    height = bottom - top
                                    
                                    hwndDC = win32gui.GetWindowDC(hwnd)
                                    mfcDC = win32ui.CreateDCFromHandle(hwndDC)
                                    saveDC = mfcDC.CreateCompatibleDC()
                                    
                                    saveBitMap = win32ui.CreateBitmap()
                                    saveBitMap.CreateCompatibleBitmap(mfcDC, width, height)
                                    saveDC.SelectObject(saveBitMap)
                                    saveDC.BitBlt((0, 0), (width, height), mfcDC, (0, 0), win32con.SRCCOPY)
                                    
                                    bmpinfo = saveBitMap.GetInfo()
                                    bmpstr = saveBitMap.GetBitmapBits(True)
                                    img = Image.frombuffer(
                                        'RGB',
                                        (bmpinfo['bmWidth'], bmpinfo['bmHeight']),
                                        bmpstr, 'raw', 'BGRX', 0, 1
                                    )
                                    
                                    # 保存截图
                                    screenshot_path = "C:\\Users\\Public\\notification_screenshot.png"
                                    img.save(screenshot_path)
                                    print(f"  截图已保存: {screenshot_path}")
                                    
                                    # OCR 识别
                                    ocr_text = pytesseract.image_to_string(img, lang='chi_sim+eng')
                                    
                                    if ocr_text.strip():
                                        print(f"\n  【OCR 识别结果】")
                                        print(f"  {ocr_text.strip()}")
                                        
                                        # 尝试提取客户昵称（第一行通常是客户名）
                                        lines = [line.strip() for line in ocr_text.split('\n') if line.strip()]
                                        if len(lines) >= 2:
                                            customer_nick = lines[0]
                                            message_preview = lines[1] if len(lines) > 1 else ""
                                            
                                            print(f"\n  ✅ 提取信息:")
                                            print(f"     客户昵称: {customer_nick}")
                                            print(f"     消息预览: {message_preview}")
                                    else:
                                        print(f"  OCR 未识别到文字")
                                    
                                    # 清理
                                    win32gui.DeleteObject(saveBitMap.GetHandle())
                                    saveDC.DeleteDC()
                                    mfcDC.DeleteDC()
                                    win32gui.ReleaseDC(hwnd, hwndDC)
                                    
                            except Exception as e_ocr:
                                print(f"  OCR 失败: {e_ocr}")
                                
                        except Exception as e:
                            print(f"  内容读取失败: {e}")
                        
                        print("-" * 60)
            
            time.sleep(1)  # 每秒检查一次
            
        except KeyboardInterrupt:
            print("\n\n监听已停止。")
            break
        except Exception as e:
            # 忽略错误，继续监听
            pass

if __name__ == "__main__":
    监听千牛通知()
