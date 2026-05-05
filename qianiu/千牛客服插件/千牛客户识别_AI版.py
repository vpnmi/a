"""
千牛客户列表识别器 - 阿里云 AI 版
使用阿里云通义千问 VL 进行高精度识别
"""

import uiautomation as auto
from PIL import Image
import win32gui
import win32ui
import win32con
import win32process
import psutil
import os
import requests
import base64
import json
import re

# 阿里云 API Key
ALIYUN_API_KEY = "sk-166a23db96c14525843a8768538d1158"

# 千牛分区配置
FIXED_BOUNDARIES = {
    'A_END': 60,
    'B_END': 340,
    'D_WIDTH': 350,
}

def 获取分区坐标(window_width, window_height):
    """根据窗口尺寸动态计算各区域坐标"""
    A_END = FIXED_BOUNDARIES['A_END']
    B_END = FIXED_BOUNDARIES['B_END']
    D_WIDTH = FIXED_BOUNDARIES['D_WIDTH']
    
    return {
        'B区_客户列表': {
            'x': A_END,
            'y': 200,
            'width': B_END - A_END,
            'height': window_height - 300
        }
    }

def 查找千牛窗口():
    """查找千牛主窗口"""
    print("[Search] 正在查找千牛窗口...")
    
    root = auto.GetRootControl()
    for win in root.GetChildren():
        if not win.Name: continue
        
        if "伴侣" in win.Name or "助手" in win.Name:
            continue
            
        rect = win.BoundingRectangle
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        
        if h < 200 or w < 200:
            continue
        
        if "千牛" in win.Name or "工作台" in win.Name or "定义" in win.Name:
             print(f"[OK] 找到窗口: [{win.Name}] ({w}x{h})")
             return win.NativeWindowHandle
    
    return None

def 截图窗口(hwnd):
    """截取整个窗口"""
    try:
        hwndDC = win32gui.GetWindowDC(hwnd)
        mfcDC = win32ui.CreateDCFromHandle(hwndDC)
        saveDC = mfcDC.CreateCompatibleDC()

        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width = right - left
        height = bottom - top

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

        win32gui.DeleteObject(saveBitMap.GetHandle())
        saveDC.DeleteDC()
        mfcDC.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwndDC)

        return img
    except Exception as e:
        print(f"[Error] 截图失败: {e}")
        return None

def 阿里云AI识别(image):
    """使用阿里云通义千问 VL 识别图片中的客户名"""
    try:
        # 转换为 base64
        from io import BytesIO
        buffered = BytesIO()
        image.save(buffered, format="PNG")
        image_data = base64.b64encode(buffered.getvalue()).decode('utf-8')
        
        # API 请求
        url = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
        
        headers = {
            "Authorization": f"Bearer {ALIYUN_API_KEY}",
            "Content-Type": "application/json"
        }
        
        payload = {
            "model": "qwen-vl-max",
            "input": {
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "image": f"data:image/png;base64,{image_data}"
                            },
                            {
                                "text": "这是千牛客服软件的客户列表截图。请提取所有客户的名字（包括 tb 开头的账号和中文名字），忽略 UI 文字（如'最近星标'、'咨询未下单'等）。只输出客户名字，每行一个。"
                            }
                        ]
                    }
                ]
            }
        }
        
        print("[AI] 正在调用阿里云 AI 识别...")
        response = requests.post(url, headers=headers, json=payload, timeout=30)
        
        if response.status_code == 200:
            result = response.json()
            text = result['output']['choices'][0]['message']['content'][0]['text']
            return text
        else:
            print(f"[Error] API 调用失败: {response.text}")
            return ""
            
    except Exception as e:
        print(f"[Error] AI 识别失败: {e}")
        import traceback
        traceback.print_exc()
        return ""

def 提取客户名(text):
    """从 AI 返回的文本中提取客户名"""
    customers = []
    
    lines = text.split('\n')
    for line in lines:
        # 移除列表标记（- 或数字编号）
        line = re.sub(r'^[-\d\.]+\s*', '', line).strip()
        
        if not line or len(line) < 2:
            continue
        
        # 提取 tb 账号
        tb_matches = re.findall(r'tb\d{9,11}', line.lower())
        customers.extend(tb_matches)
        
        # 提取中文名（2-15个字符）
        chinese_matches = re.findall(r'[\u4e00-\u9fa5]{2,10}[a-zA-Z0-9]{0,5}', line)
        customers.extend(chinese_matches)
    
    return list(set(customers))

def main():
    print("=" * 60)
    print("千牛客户列表识别器 - 阿里云 AI 版")
    print("=" * 60)
    
    # 1. 查找千牛窗口
    hwnd = 查找千牛窗口()
    if not hwnd:
        input("\n按回车退出...")
        return
    
    # 2. 截图
    print("\n[Screenshot] 正在截图...")
    img = 截图窗口(hwnd)
    if not img:
        input("\n按回车退出...")
        return
    
    window_width, window_height = img.size
    print(f"[Info] 窗口尺寸: {window_width} x {window_height}")
    
    # 3. 获取客户列表区域
    regions = 获取分区坐标(window_width, window_height)
    b_config = regions['B区_客户列表']
    
    # 4. 裁剪客户列表区域
    x = b_config['x']
    y = b_config['y']
    w = b_config['width']
    h = b_config['height']
    
    customer_list_img = img.crop((x, y, x + w, y + h))
    
    # 保存调试图片
    debug_path = "C:\\Users\\Public\\qn_客户列表_AI版.png"
    customer_list_img.save(debug_path)
    print(f"[Saved] 调试图片: {debug_path}")
    
    # 5. AI 识别
    ai_result = 阿里云AI识别(customer_list_img)
    
    print("\n" + "=" * 60)
    print("AI 识别原始结果:")
    print("=" * 60)
    print(ai_result)
    
    # 6. 提取客户名
    customers = 提取客户名(ai_result)
    
    print("\n" + "=" * 60)
    print(f"识别到 {len(customers)} 个客户:")
    print("=" * 60)
    
    for i, name in enumerate(customers, 1):
        print(f"  [{i}] {name}")
    
    # 7. 保存到文件
    with open("C:\\Users\\Public\\客户列表_AI版.txt", "w", encoding="utf-8") as f:
        for name in customers:
            f.write(name + "\n")
    
    print("\n已保存到: C:\\Users\\Public\\客户列表_AI版.txt")
    
    print("\n" + "=" * 60)
    print("识别完成！")
    print("=" * 60)
    
    input("\n按回车退出...")

if __name__ == "__main__":
    main()
