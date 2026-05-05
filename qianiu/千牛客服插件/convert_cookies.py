"""
Cookie快速导入工具
直接将Cookie字符串转换为Playwright格式
"""

import json

# 您提供的Cookie字符串
cookie_string = """thw=xx; t=1130d9bbd05076be544e34ee661c787b; cna=qcHHIUCkOBcCAY0LKkNgXRnT; cookie2=13c88f9ce87058afbbee7e8d19fb5a7f; _tb_token_=565b8e53f3353; xlly_s=1; sca=002f0d7e; _samesite_flag_=true; 3PcFlag=1766196011372; wk_cookie2=144869fad72036c4451742de9b34b27c; wk_unb=UUpgQy7YFH5fwgtw1w%3D%3D; sgcookie=E1003GxcYLoF97uzmEOKerXhko5uxSbGGdD%2BKJBd%2BtWpfFAC64l%2Fhsg44yeTmdCl011BxH6FHM5YA1KTjqALkqeHXgJLNKYEOI8091KOD8%2BrNG90zeFlhSYyvjU8G10QMFqG; _hvn_lgc_=0; havana_lgc2_0=eyJoaWQiOjIyMTU3NTAzMTMzNzksInNnIjoiZGQ3YzA1ZDI3OTAyOTAxNDAxZWFhYjBlNWFmZjk2ZGMiLCJzaXRlIjowLCJ0b2tlbiI6IjFZc3F2NTJzeC1kY0N5X3lvczNNM05nIn0; unb=2215750313379; csg=8a7fab0b; lgc=%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF; cancelledSubSites=empty; cookie17=UUpgQy7YFH5fwgtw1w%3D%3D; dnk=%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF; skt=0c73a00975fc3ab0; tracknick=%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF; _l_g_=Ug%3D%3D; sg=%E5%8A%BF9b; _nk_=%5Cu5B9A%5Cu4E49%5Cu65B0%5Cu8D8B%5Cu52BF; cookie1=UNCFMz3z5%2BAobXXihqVv5aKVCBHWuYvX%2BfThdhS%2FSPo%3D; uc1=existShop=true&cookie16=VFC%2FuZ9az08KUQ56dCrZDlbNdA%3D%3D&cookie21=W5iHLLyFeYFnNZKBCYQf&cookie15=VT5L2FSpMGV7TQ%3D%3D&pas=0&cookie14=UoYY5RF9OsDB3Q%3D%3D; sn=; uc3=nk2=1VWeaYK%2B8l%2B6hg%3D%3D&vt3=F8dD2kerLHuHLk5Bz0w%3D&id2=UUpgQy7YFH5fwgtw1w%3D%3D&lg2=URm48syIIVrSKA%3D%3D; existShop=MTc2NjE5NjA3MA%3D%3D; uc4=id4=0%40U2gqzJgrDm29kbpdSmHWEZRm0W9aG4AH&nk4=0%4014ljQ7xOZFSK43ww4uSJQVRxPRmU; _cc_=Vq8l%2BKCLiw%3D%3D; aui=2215750313379; havana_lgc_exp=1797300073636; sdkSilent=1766224873636; havana_sdkSilent=1766224873636; mtop_partitioned_detect=1; _m_h5_tk=45345c04a172d9145a01ad9ed3a93b08_1766215162200; _m_h5_tk_enc=71fac2aa8d017a130beb0be9997b3dcc; tfstk=g_rqnK2HIiIVzAC3LJmN4KvXMbixRc5QSlGsIR2ihjcDcnOgzJFZGOQxczlaZ7lm1xGXQGPUCt3fHRvZI7Nu_VBx1fca1R4fFMsQH-ntj55CAM9pE8R00fAsjmnlFYggvMsQH-4gE0I5ArT-qLhJShVio4coQbcijAxcUbDZpFA0scXPUADMiCciSQxodbcijcVgETksZxmij52lUAHO45Vv4bucelzGknYHd3Ganb-MjujtuXyD5hxg4xu4j-cyhKZr3qln77uOdoV7IoZxyaLSX8aU_PVhNEG08vPrRr5e0WPxI7obxOQxyVqabYUR_FlUS-aLS4Wcm8oqgVqZzKYZ0PVYbqU2B9eom7UK9qbRwYrbAVlKzQf0F8lm8PPfwhcb88VrRuOWAD4Lalunxgyv6YAtmlU2sF0meYlCUT8I9kMfQMUcwFLtzaHrO9BpWF30SYlCdU89W4AEUX6v6; isg=BAMDY6XBbizwwCLe9rbozAQTkseteJe61NiF6zXgX2LZ9CMWvUgnCuHmboS61O-y"""

def convert_cookie_string_to_playwright(cookie_str):
    """
    将Cookie字符串转换为Playwright storage_state格式
    """
    cookies = []
    
    # 分割Cookie字符串
    cookie_pairs = cookie_str.strip().split('; ')
    
    for pair in cookie_pairs:
        if '=' in pair:
            name, value = pair.split('=', 1)
            name = name.strip()
            value = value.strip()
            
            if name and value:
                cookie = {
                    "name": name,
                    "value": value,
                    "domain": ".taobao.com",  # 淘宝域名
                    "path": "/",
                    "expires": -1,  # 会话Cookie
                    "httpOnly": False,
                    "secure": False,
                    "sameSite": "Lax"
                }
                cookies.append(cookie)
    
    # Playwright storage_state格式
    storage_state = {
        "cookies": cookies,
        "origins": []
    }
    
    return storage_state

# 转换Cookie
print("正在转换Cookie...")
storage_state = convert_cookie_string_to_playwright(cookie_string)

print(f"成功解析 {len(storage_state['cookies'])} 个Cookie")

# 保存为imported_cookies.json
output_file = "imported_cookies.json"
with open(output_file, 'w', encoding='utf-8') as f:
    json.dump(storage_state, f, ensure_ascii=False, indent=2)

print(f"已保存到: {output_file}")
print("\n下次运行Playwright时将自动使用这些Cookie！")
print("\n主要Cookie列表：")
for i, cookie in enumerate(storage_state['cookies'][:10], 1):
    print(f"  {i}. {cookie['name']}: {cookie['value'][:30]}...")
