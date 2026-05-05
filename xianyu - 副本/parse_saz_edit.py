#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
解析 zhuabao6.saz 文件，查找编辑商品相关的 API
"""
import zipfile
import json
import re
from pathlib import Path

def parse_saz_file(saz_path, output_json='zhuabao6_analysis.json'):
    """解析 .saz 文件并提取编辑相关的 API"""
    
    results = []
    edit_apis = []  # 专门存储编辑相关的 API
    
    with zipfile.ZipFile(saz_path, 'r') as z:
        files = sorted([f for f in z.namelist() if f.endswith('_c.txt')])
        
        for i, request_file in enumerate(files, 1):
            try:
                # 读取请求
                request_data = z.read(request_file).decode('utf-8', errors='ignore')
                
                # 解析请求行和头部
                lines = request_data.split('\n')
                if not lines:
                    continue
                    
                # 第一行: METHOD URL HTTP/1.1
                first_line = lines[0].strip()
                match = re.match(r'(\w+)\s+(.+?)\s+HTTP', first_line)
                if not match:
                    continue
                
                method = match.group(1)
                url = match.group(2)
                
                # 只关注闲鱼相关的 API
                if 'goofish.com' not in url and 'taobao.com' not in url:
                    continue
                
                # 解析请求头
                headers = {}
                body_start = 0
                for j, line in enumerate(lines[1:], 1):
                    if line.strip() == '':
                        body_start = j + 1
                        break
                    if ':' in line:
                        key, value = line.split(':', 1)
                        headers[key.strip()] = value.strip()
                
                # 获取请求体
                request_body = '\n'.join(lines[body_start:]).strip() if body_start > 0 else ''
                
                # 读取响应
                response_file = request_file.replace('_c.txt', '_s.txt')
                response_data = ''
                response_body = ''
                status_code = 0
                
                if response_file in z.namelist():
                    response_data = z.read(response_file).decode('utf-8', errors='ignore')
                    resp_lines = response_data.split('\n')
                    if resp_lines:
                        # 解析状态码
                        status_match = re.match(r'HTTP/[\d.]+\s+(\d+)', resp_lines[0])
                        if status_match:
                            status_code = int(status_match.group(1))
                        
                        # 找响应体
                        resp_body_start = 0
                        for k, line in enumerate(resp_lines):
                            if line.strip() == '':
                                resp_body_start = k + 1
                                break
                        response_body = '\n'.join(resp_lines[resp_body_start:]).strip()
                
                # 提取 API 名称
                api_name = ''
                if 'mtop' in url:
                    api_match = re.search(r'/h5/([^/]+?)/', url)
                    if api_match:
                        api_name = api_match.group(1)
                elif 'api=' in url:
                    api_match = re.search(r'[?&]api=([^&]+)', url)
                    if api_match:
                        api_name = api_match.group(1)
                
                record = {
                    'index': i,
                    'method': method,
                    'url': url,
                    'api_name': api_name,
                    'host': headers.get('Host', ''),
                    'cookie': headers.get('Cookie', '')[:200] if headers.get('Cookie') else '',  # 只取前200字符
                    'request_body': request_body[:500] if request_body else '',  # 只取前500字符
                    'status_code': status_code,
                    'response_preview': response_body[:1000] if response_body else '',  # 只取前1000字符
                    'is_edit_related': False
                }
                
                # 判断是否与编辑相关
                edit_keywords = ['edit', 'update', 'modify', 'publish', 'item.edit', 'item.update', 
                                'weixin.item', 'idle.item.edit', 'idle.item.update']
                
                for keyword in edit_keywords:
                    if keyword in url.lower() or keyword in api_name.lower():
                        record['is_edit_related'] = True
                        edit_apis.append(record)
                        break
                
                results.append(record)
                
            except Exception as e:
                print(f"解析第 {i} 个请求时出错: {e}")
                continue
    
    # 保存结果
    output = {
        'total_requests': len(results),
        'edit_related_count': len(edit_apis),
        'edit_apis': edit_apis,
        'all_apis': results
    }
    
    with open(output_json, 'w', encoding='utf-8') as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    
    print(f"\n{'='*60}")
    print(f"解析完成！共 {len(results)} 个请求")
    print(f"其中编辑相关的 API: {len(edit_apis)} 个")
    print(f"{'='*60}\n")
    
    if edit_apis:
        print("编辑相关的 API 列表：\n")
        for idx, api in enumerate(edit_apis, 1):
            print(f"{idx}. [{api['method']}] {api['api_name'] or '(未解析)'}")
            print(f"   URL: {api['url'][:100]}{'...' if len(api['url']) > 100 else ''}")
            print(f"   Host: {api['host']}")
            print(f"   Status: {api['status_code']}")
            
            # 检查 Cookie 中是否有 _m_h5_tk (web cookie 标志)
            has_web_cookie = '_m_h5_tk' in api['cookie']
            print(f"   包含 web cookie (_m_h5_tk): {'是' if has_web_cookie else '否'}")
            print()
    else:
        print("⚠️  未找到明确的编辑相关 API")
        print("\n显示所有 API (前20个)：\n")
        for idx, api in enumerate(results[:20], 1):
            print(f"{idx}. [{api['method']}] {api['api_name'] or api['url'][:80]}")
    
    print(f"\n详细结果已保存到: {output_json}")
    return output

if __name__ == '__main__':
    parse_saz_file('zhuabao6.saz')
