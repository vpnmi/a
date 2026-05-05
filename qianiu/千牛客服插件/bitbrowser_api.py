"""
比特浏览器 API 客户端 - 简化清晰版
逻辑清晰，无冗余，包含所有API接口

================================================================================
⚠️ 重要规则 - 必须遵守 ⚠️
================================================================================

🔒 文件管理规则：
   1. 此文件由 专管封装api001 聊天窗口单独管理
   2. 如果其他 Cursor 聊天窗口要修改此文件，必须：
      - 再三和用户确认修改内容
      - 必须得到用户明确的执行命令
      - 才能进行修改
   3. 禁止未经用户明确授权就修改此文件

📋 使用规则（其他程序必须遵守）：
   
   【必须通过封装API的操作】（统一管理，确保数据一致性）：
   1. 序号→ID映射关系：
      - ✅ 必须使用：api.get_seq_id_mapping(seqs)
      - ❌ 禁止直接调用 get_all_browsers() 来获取映射关系
   
   2. 创建/删除/更新浏览器：
      - ✅ 创建浏览器：api.create_browser(...)
      - ✅ 删除浏览器：api.delete_browser(browser_id)
      - ✅ 批量删除：api.delete_batch_browser(browser_ids)
      - ✅ 更新浏览器：api.update_browser(browser_id, ...)
      - ❌ 禁止直接调用官方API进行这些操作
   
   3. 缓存管理：
      - 缓存检查、刷新由封装API自动执行
      - ❌ 禁止直接调用 refresh_seq_id_cache() 刷新缓存
      - ❌ 禁止直接修改缓存文件
      - 如果缓存不存在或缺失，封装API会自动获取并更新
   
   【允许直接使用的方法】（只读/查询操作）：
   1. 获取浏览器列表（用于预览/显示）：
      - ✅ api.get_all_browsers() - 获取完整列表
      - ✅ api.get_cached_browsers() - 从缓存读取（快速预览）
      - ✅ api.get_browser_list() - 分页获取
   
   2. 获取浏览器详情：
      - ✅ api.get_browser_detail(browser_id) - 获取完整详情
   
   3. 获取分组信息：
      - ✅ api.get_group_list() - 获取分组列表
      - ✅ api.get_group_detail(group_id) - 获取分组详情
      - ✅ api.get_cached_group_names() - 从缓存获取分组名称
   
   4. 浏览器操作：
      - ✅ api.open_browser(browser_id, ...) - 打开浏览器
      - ✅ api.close_browser(browser_id) - 关闭浏览器
      - ✅ api.open_browsers_by_seqs(seqs) - 通过序号打开
   
   【统一管理原则】：
   - 所有写入操作（创建/删除/更新）必须通过封装API
   - 所有序号→ID映射必须通过 get_seq_id_mapping() 获取
   - 缓存管理完全由封装API自动处理
   - 确保数据一致性和统一管理

================================================================================
"""
import requests
import time
from typing import Optional, Dict, Any, List


class BitBrowserAPI:
    """比特浏览器 API 客户端"""
    
    def __init__(self, api_url: str = "http://127.0.0.1:54345", api_key: str = ""):
        self.api_url = api_url.rstrip('/')
        self.api_key = api_key
        self.headers = {"Content-Type": "application/json"}
        if api_key:
            self.headers["Authorization"] = f"Bearer {api_key}"
    
    def _request(self, endpoint: str, data: Dict = None, timeout: int = 10) -> Optional[Dict[str, Any]]:
        """统一的HTTP请求方法（处理429错误）"""
        url = f"{self.api_url}{endpoint}"
        data = data or {}
        
        try:
            response = requests.post(url, headers=self.headers, json=data, timeout=timeout)
            
            # 处理429错误（请求太频繁）
            if response.status_code == 429:
                time.sleep(0.4)
                response = requests.post(url, headers=self.headers, json=data, timeout=timeout)
            
            # 记录详细日志
            print(f"[BitBrowser API] {endpoint} - 状态码: {response.status_code}")
            
            # 如果状态码不是200，记录错误信息
            if response.status_code != 200:
                print(f"[BitBrowser API] 错误响应: {response.text[:500]}")
                response.raise_for_status()
            
            result = response.json()
            print(f"[BitBrowser API] {endpoint} - 响应: {str(result)[:500]}")
            return result
        except requests.exceptions.HTTPError as e:
            print(f"[BitBrowser API] HTTP错误 {endpoint}: {e}")
            if hasattr(e.response, 'text'):
                print(f"[BitBrowser API] 错误响应内容: {e.response.text[:500]}")
            return None
        except Exception as e:
            print(f"[BitBrowser API] 请求失败 {endpoint}: {e}")
            import traceback
            print(f"[BitBrowser API] 详细错误: {traceback.format_exc()}")
            return None
    
    # ========== 浏览器列表相关 ==========
    
    def get_browser_list(self, page: int = 0, page_size: int = 100, 
                        group_id: str = None, name: str = None,
                        sort_properties: str = "seq", sort_direction: str = "desc") -> Optional[Dict[str, Any]]:
        """
        获取浏览器窗口列表（单页）
        
        Args:
            page: 页码，从0开始
            page_size: 每页数量
            group_id: 分组ID（可选）
            name: 窗口名称，用于模糊查询（可选）
            sort_properties: 排序字段，默认"seq"（可选）
            sort_direction: 排序方向，默认"desc"，可选"asc"（可选）
        """
        data = {
            "page": page,
            "pageSize": page_size
        }
        if group_id:
            data["groupId"] = group_id
        if name:
            data["name"] = name
        if sort_properties:
            data["sortProperties"] = sort_properties
        if sort_direction:
            data["sortDirection"] = sort_direction
        
        return self._request("/browser/list", data)
    
    def get_all_browsers(self, page_size: int = 100) -> List[Dict[str, Any]]:
        """
        获取所有浏览器窗口（自动分页）
        
        逻辑简化：
        1. 循环获取每一页
        2. 解析数据（统一处理）
        3. 判断是否还有下一页
        """
        all_browsers = []
        page = 0
        
        while True:
            result = self.get_browser_list(page=page, page_size=page_size)
            
            if not result:
                break
            
            if isinstance(result, dict) and result.get("success") == False:
                break
            
            # 解析数据
            browsers = self._解析浏览器列表(result)
            
            if not browsers:
                break
            
            all_browsers.extend(browsers)
            
            # 判断是否还有下一页
            if len(browsers) < page_size:
                break
            
            page += 1
        
        return all_browsers
    
    def _解析浏览器列表(self, result: Any) -> List[Dict[str, Any]]:
        """解析浏览器列表（统一处理不同格式）"""
        if isinstance(result, list):
            return result
        
        if isinstance(result, dict):
            # 格式1: {"data": {"data": {"list": [...]}}} (简洁列表的嵌套格式)
            if "data" in result:
                data = result["data"]
                # 处理嵌套的data.data.list格式
                if isinstance(data, dict):
                    if "list" in data:
                        return data["list"]
                    elif "data" in data:
                        inner_data = data["data"]
                        if isinstance(inner_data, dict) and "list" in inner_data:
                            return inner_data["list"]
                        elif isinstance(inner_data, list):
                            return inner_data
                elif isinstance(data, list):
                    return data
            
            # 格式2: {"list": [...]}
            if "list" in result:
                return result["list"]
        
        return []
    
    def get_browser_concise_list(self, page: int = 0, page_size: int = 100) -> Optional[Dict[str, Any]]:
        """获取浏览器列表（简洁版）"""
        return self._request("/browser/list/concise", {
            "page": page,
            "pageSize": page_size
        })
    
    # ========== 浏览器操作相关 ==========
    
    def open_browser(self, browser_id: str, args: Optional[List[str]] = None, 
                     load_extensions: bool = False, extract_ip: bool = False,
                     queue: bool = False) -> Optional[Dict[str, Any]]:
        """打开浏览器
        
        ⚠️ 自动处理：
        1. 自动关闭：打开前会先关闭浏览器（确保浏览器完全关闭）
        2. 自动延时：关闭后统一延时2秒，避免浏览器来不及关闭就重新打开
        3. 无头模式自动清除URL：如果使用无头模式（args=["--headless"]），会自动清除URL配置
        
        使用示例：
            # 直接打开无头模式浏览器（会自动关闭、延时、清除URL）
            api.open_browser(browser_id, args=["--headless"])
        
        Args:
            browser_id: 浏览器ID
            args: 浏览器启动参数，例如 ["--headless"] 表示无头模式
            load_extensions: 是否加载扩展（已废弃，使用args参数）
            extract_ip: 是否提取IP（已废弃）
            queue: 是否以队列方式打开，设置为true后可有效防止多线程同时启动时导致的并发报错
        """
        # 步骤1：先关闭浏览器（不管是否打开，关闭操作是安全的）
        self.close_browser(browser_id)
        
        # 步骤2：统一延时2秒，确保浏览器完全关闭后再打开
        time.sleep(2)
        
        # 步骤3：如果是无头模式，先清除URL配置
        if args and "--headless" in args:
            # 自动清除URL配置（无头模式必须）
            clear_result = self.clear_browser_url([browser_id])
            if clear_result and clear_result.get("success"):
                print(f"[BitBrowser API] 无头模式：已自动清除浏览器 {browser_id[:20]}... 的URL配置")
            else:
                print(f"[BitBrowser API] 无头模式：清除URL配置失败，继续尝试打开浏览器...")
        
        # 步骤4：打开浏览器
        data = {
            "id": browser_id,
            "args": args or []
        }
        if queue:
            data["queue"] = True
        return self._request("/browser/open", data, timeout=15)
    
    def close_browser(self, browser_id: str) -> Optional[Dict[str, Any]]:
        """关闭浏览器"""
        return self._request("/browser/close", {"id": browser_id})
    
    def close_browsers_by_seqs(self, seqs: List[int]) -> Optional[Dict[str, Any]]:
        """通过序号批量关闭浏览器"""
        return self._request("/browser/close/byseqs", {"seqs": seqs})
    
    def open_browsers_by_seqs(self, seqs: List[int]) -> Optional[Dict[str, Any]]:
        """
        通过序号批量打开浏览器
        
        注意：BitBrowser API 可能不支持直接通过序号打开，所以此方法会：
        1. 优先从缓存文件查找序号对应的浏览器ID
        2. 如果缓存中没有，再从API获取所有浏览器列表
        3. 通过浏览器ID逐个打开
        
        Args:
            seqs: 浏览器序号列表
        
        Returns:
            包含成功和失败信息的字典
        """
        if not seqs:
            return {"success": False, "error": "序号列表为空"}
        
        # 先尝试直接调用API（如果支持）
        direct_result = self._request("/browser/open/byseqs", {"seqs": seqs}, timeout=15)
        if direct_result and direct_result.get("success"):
            return direct_result
        
        # 如果直接调用失败，使用备用方案：通过ID打开
        print(f"[BitBrowser API] /browser/open/byseqs 接口不存在，使用备用方案：通过ID打开")
        
        # 使用统一入口获取序号→ID映射（遵守统一管理规则）
        seq_to_id = self.get_seq_id_mapping(seqs=seqs)
        
        # 检查是否找到了所有序号
        not_found_seqs = [seq for seq in seqs if seq not in seq_to_id]
        if not_found_seqs:
            return {"success": False, "error": f"未找到序号 {not_found_seqs} 对应的浏览器"}
        
        # 逐个打开浏览器
        success_count = 0
        failed_seqs = []
        
        for seq in seqs:
            if seq not in seq_to_id:
                failed_seqs.append(seq)
                continue
            
            browser_id = seq_to_id[seq]
            
            if not browser_id:
                failed_seqs.append(seq)
                print(f"[BitBrowser API] 序号 {seq} 的浏览器ID为空")
                continue
            
            # 打开浏览器
            print(f"[BitBrowser API] 正在打开序号 {seq} (ID: {browser_id[:20]}...)")
            result = self.open_browser(browser_id)
            if result and result.get("success"):
                success_count += 1
                print(f"[BitBrowser API] ✓ 序号 {seq} 打开成功")
            else:
                failed_seqs.append(seq)
                error_msg = result.get("msg") or result.get("error") or "未知错误" if result else "API返回None"
                print(f"[BitBrowser API] ✗ 序号 {seq} 打开失败: {error_msg}")
        
        # 返回结果
        if success_count == len(seqs):
            return {
                "success": True,
                "count": success_count,
                "message": f"成功打开 {success_count} 个浏览器"
            }
        elif success_count > 0:
            return {
                "success": True,
                "count": success_count,
                "failed_count": len(failed_seqs),
                "failed_seqs": failed_seqs,
                "message": f"成功打开 {success_count} 个，失败 {len(failed_seqs)} 个"
            }
        else:
            return {
                "success": False,
                "error": f"所有浏览器打开失败",
                "failed_seqs": failed_seqs
            }
    
    def delete_browser(self, browser_id: str) -> Optional[Dict[str, Any]]:
        """删除浏览器"""
        return self._request("/browser/delete", {"id": browser_id})
    
    def delete_batch_browser(self, browser_ids: List[str]) -> Optional[Dict[str, Any]]:
        """批量删除浏览器"""
        return self._request("/browser/delete/ids", {"ids": browser_ids})
    
    # ========== 浏览器信息相关 ==========
    
    def get_browser_detail(self, browser_id: str) -> Optional[Dict[str, Any]]:
        """获取浏览器详情"""
        return self._request("/browser/detail", {"id": browser_id})
    
    def create_browser(self, group_id: str = "", name: str = None, 
                      browser_fingerprint: Dict[str, Any] = None,
                      proxy_method: int = 2,
                      proxy_type: str = None,
                      proxy_host: str = None,
                      proxy_port: int = None,
                      proxy_username: str = None,
                      proxy_password: str = None,
                      remark: str = None,
                      platform: str = None,
                      url: str = None,
                      userName: str = None,
                      password: str = None,
                      cookie: str = None,
                      fa_secret_key: str = None,
                      is_syn_open: bool = None,
                      **kwargs) -> Optional[Dict[str, Any]]:
        """
        创建浏览器窗口
        
        Args:
            group_id: 分组ID（必传），如果没有指定，系统会默认创建一个API分组
            name: 浏览器窗口名称（可选）
            browser_fingerprint: 指纹对象（必传），传空对象 {} 会随机生成指纹
            proxy_method: 代理方式，2=自定义，3=提取IP，默认2
            proxy_type: 代理类型 ['noproxy', 'http', 'https', 'socks5', 'ssh']，默认noproxy
            proxy_host: 代理主机
            proxy_port: 代理端口
            proxy_username: 代理账号
            proxy_password: 代理密码
            remark: 浏览器窗口备注信息
            platform: 账号平台URL，如：https://www.facebook.com
            url: 额外打开的url，多个用逗号,连接
            userName: 平台账号用户名，用于自动填充
            password: 平台账号密码，用于自动填充
            cookie: 平台账号cookie，json格式的cookie字符串
            fa_secret_key: 2FA密钥的SecretKey
            is_syn_open: 多开设置，是否允许多个账号同时打开同一个浏览器窗口
            **kwargs: 其他可选参数，参考API文档
        
        注意：
            - win7/win8/win server 2012 请指定 coreVersion 为 104 内核版本
            - win8 以下不支持 firefox 火狐内核
            - 创建窗口时，参数只需要提交必要参数，如代理信息、分组信息、指纹信息
        """
        data = {
            "groupId": group_id,
            "browserFingerPrint": browser_fingerprint if browser_fingerprint is not None else {},
            "proxyMethod": proxy_method
        }
        
        if name:
            data["name"] = name
        
        # 代理配置
        # 注意：当 proxyMethod=2 时，proxyType 是必传的，如果没有指定则默认为 "noproxy"（直连模式）
        if proxy_method == 2:
            data["proxyType"] = proxy_type if proxy_type else "noproxy"
        elif proxy_type:
            data["proxyType"] = proxy_type
            
        if proxy_host:
            data["host"] = proxy_host
        if proxy_port:
            data["port"] = proxy_port
        if proxy_username:
            data["proxyUserName"] = proxy_username
        if proxy_password:
            data["proxyPassword"] = proxy_password
        
        # 其他参数
        if remark:
            data["remark"] = remark
        if platform:
            data["platform"] = platform
        if url:
            data["url"] = url
        if userName:
            data["userName"] = userName
        if password:
            data["password"] = password
        if cookie:
            data["cookie"] = cookie
        if fa_secret_key:
            data["faSecretKey"] = fa_secret_key
        if is_syn_open is not None:
            data["isSynOpen"] = is_syn_open
        
        # 其他可选参数
        data.update(kwargs)
        
        return self._request("/browser/add", data)
    
    def update_browser(self, browser_id: str, **kwargs) -> Optional[Dict[str, Any]]:
        """更新浏览器信息（完整更新）"""
        data = {"id": browser_id}
        data.update(kwargs)
        return self._request("/browser/update", data)
    
    def update_partial(self, browser_ids: List[str], **kwargs) -> Optional[Dict[str, Any]]:
        """部分更新浏览器信息（只更新传入的字段）"""
        data = {"ids": browser_ids}
        data.update(kwargs)
        return self._request("/browser/update/partial", data)
    
    def update_browser_remark(self, browser_ids: List[str], remark: str) -> Optional[Dict[str, Any]]:
        """批量修改窗口备注"""
        return self._request("/browser/remark/update", {
            "remark": remark,
            "browserIds": browser_ids
        })
    
    def batch_update_browser_group(self, browser_ids: List[str], group_id: str) -> Optional[Dict[str, Any]]:
        """批量修改窗口分组"""
        return self._request("/browser/group/update", {
            "groupId": group_id,
            "browserIds": browser_ids
        })
    
    def clear_browser_url(self, browser_ids: List[str]) -> Optional[Dict[str, Any]]:
        """
        清除浏览器URL配置（无头模式必须步骤）
        
        ⚠️ 重要：使用无头模式打开浏览器前，必须先调用此方法清除URL配置！
        
        原因说明：
        - BitBrowser 无头模式不支持启动时打开多个URL
        - 如果浏览器配置中有多个URL（用逗号分隔），会导致 "Multiple targets are not supported in headless mode" 错误
        - 此方法会清除浏览器的URL配置，使其可以在无头模式下正常启动
        
        使用流程：
            1. 先调用 clear_browser_url() 清除URL配置
            2. 再调用 open_browser(browser_id, args=["--headless"]) 打开无头模式浏览器
        
        示例：
            # 清除URL配置
            api.clear_browser_url(browser_ids=[browser_id])
            
            # 打开无头模式浏览器
            result = api.open_browser(browser_id, args=["--headless"])
        
        Args:
            browser_ids: 浏览器ID列表（支持批量清除）
        
        Returns:
            API响应结果，成功时返回 {"success": True}
        """
        # 优先使用 update_partial（更简单，不需要指纹配置）
        return self.update_partial(browser_ids, url="")
    
    # ========== 代理相关 ==========
    
    def batch_update_proxy(self, browser_ids: List[str], proxy_config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """批量修改窗口代理信息"""
        data = {"browserIds": browser_ids}
        data.update(proxy_config)
        return self._request("/browser/proxy/update", data)
    
    # ========== 进程管理相关 ==========
    
    def get_pids(self, browser_ids: List[str]) -> Optional[Dict[str, Any]]:
        """获取指定窗口的PIDs"""
        return self._request("/browser/pids", {"ids": browser_ids})
    
    def get_alive_pids(self, browser_ids: List[str]) -> Optional[Dict[str, Any]]:
        """获取活着窗口的PIDs"""
        return self._request("/browser/pids/alive", {"ids": browser_ids})
    
    def get_alive_browsers_pids(self) -> Optional[Dict[str, Any]]:
        """获取所有活着窗口的PIDs"""
        return self._request("/browser/pids/all", {})
    
    # ========== 窗口管理相关 ==========
    
    def arrange_windows(self) -> Optional[Dict[str, Any]]:
        """一键自适应排列窗口"""
        return self._request("/browser/arrange", {})
    
    def clear_browser_cache(self, browser_id: str) -> Optional[Dict[str, Any]]:
        """清理窗口缓存"""
        return self._request("/browser/clear-cache", {"id": browser_id})
    
    # ========== 分组管理相关 ==========
    
    def get_group_list(self, page: int = 0, page_size: int = 100) -> Optional[Dict[str, Any]]:
        """获取分组列表"""
        return self._request("/group/list", {
            "page": page,
            "pageSize": page_size
        })
    
    def add_group(self, group_name: str, sort_num: int = 0) -> Optional[Dict[str, Any]]:
        """添加分组"""
        return self._request("/group/add", {
            "groupName": group_name,
            "sortNum": sort_num
        })
    
    def edit_group(self, group_id: str, group_name: str, sort_num: int = 0) -> Optional[Dict[str, Any]]:
        """修改分组"""
        return self._request("/group/edit", {
            "id": group_id,
            "groupName": group_name,
            "sortNum": sort_num
        })
    
    def delete_group(self, group_id: str) -> Optional[Dict[str, Any]]:
        """删除分组"""
        return self._request("/group/delete", {"id": group_id})
    
    def get_group_detail(self, group_id: str) -> Optional[Dict[str, Any]]:
        """获取分组详情"""
        return self._request("/group/detail", {"id": group_id})
    
    # ========== Selenium相关（可选功能）==========
    
    def get_selenium_driver(self, browser_id: str):
        """获取 Selenium WebDriver 实例"""
        try:
            from selenium import webdriver
            from selenium.webdriver.chrome.options import Options
            from selenium.webdriver.chrome.service import Service
            
            open_result = self.open_browser(browser_id)
            if not open_result or not open_result.get("success"):
                return None
            
            data = open_result.get("data", {})
            http_url = data.get("http", "")
            if not http_url:
                return None
            
            debugger_address = http_url.replace("http://", "") if http_url.startswith("http://") else http_url
            chrome_options = Options()
            chrome_options.add_experimental_option("debuggerAddress", debugger_address)
            
            # 使用 BitBrowser 返回的 chromedriver 路径（确保版本匹配）
            chromedriver_path = data.get("driver", "")
            if chromedriver_path:
                service = Service(chromedriver_path)
                driver = webdriver.Chrome(service=service, options=chrome_options)
            else:
                # 如果没有提供路径，使用系统默认（可能版本不匹配）
                driver = webdriver.Chrome(options=chrome_options)
            
            return driver
        except ImportError:
            print("[BitBrowser API] 需要安装 selenium: pip install selenium")
            return None
        except Exception as e:
            print(f"[BitBrowser API] 获取Driver失败: {e}")
            return None
    
    def navigate_to_url(self, browser_id: str, url: str, script: Optional[str] = None) -> bool:
        """导航到URL"""
        try:
            driver = self.get_selenium_driver(browser_id)
            if not driver:
                return False
            
            driver.get(url)
            time.sleep(2)
            
            if script:
                try:
                    driver.execute_script(script)
                except:
                    pass
            
            driver.quit()
            return True
        except Exception as e:
            print(f"[BitBrowser API] 导航失败: {e}")
            return False
    
    def execute_script(self, browser_id: str, script: str) -> Optional[Dict[str, Any]]:
        """执行JavaScript脚本"""
        try:
            driver = self.get_selenium_driver(browser_id)
            if not driver:
                return None
            
            result = driver.execute_script(f"return {script}" if not script.strip().startswith("return") else script)
            driver.quit()
            
            return {"success": True, "result": result}
        except Exception as e:
            print(f"[BitBrowser API] 执行脚本失败: {e}")
            return None
    
    # ========== 缓存相关方法 ==========
    
    def refresh_seq_id_cache(self) -> Dict[str, Any]:
        """
        刷新浏览器列表缓存到JSON文件
        
        缓存文件格式：简化版浏览器信息（序号、ID、分组、名称、备注）
        缓存文件路径：项目根目录/浏览器列表完整缓存.json
        
        Returns:
            包含成功状态、数量、文件路径的字典
        """
        import json
        import os
        
        try:
            # 获取所有浏览器
            print("[BitBrowser API] 开始刷新浏览器列表缓存...")
            browsers = self.get_all_browsers(page_size=100)
            
            if not browsers:
                return {
                    "success": False,
                    "error": "获取浏览器列表为空",
                    "count": 0,
                    "cache_file": ""
                }
            
            # 构建简化版缓存数据（只保留必要字段）
            cache_data = []
            for browser in browsers:
                cache_item = {
                    "seq": browser.get("seq"),
                    "id": browser.get("id", ""),
                    "group": browser.get("groupName", "") or browser.get("group", "") or "",
                    "name": browser.get("name", ""),
                    "remark": browser.get("remark", "") or browser.get("note", "") or browser.get("memo", "")
                }
                cache_data.append(cache_item)
            
            # 保存到JSON文件
            # 缓存文件路径：项目根目录/浏览器列表完整缓存.json
            current_dir = os.path.dirname(os.path.abspath(__file__))
            cache_file = os.path.join(current_dir, "浏览器列表完整缓存.json")
            
            with open(cache_file, 'w', encoding='utf-8') as f:
                json.dump(cache_data, f, ensure_ascii=False, indent=2)
            
            print(f"[BitBrowser API] 缓存刷新成功：{len(cache_data)} 个浏览器")
            print(f"[BitBrowser API] 缓存文件：{cache_file}")
            
            return {
                "success": True,
                "count": len(cache_data),
                "cache_file": cache_file
            }
        except Exception as e:
            error_msg = str(e)
            print(f"[BitBrowser API] 刷新缓存失败: {error_msg}")
            import traceback
            print(f"[BitBrowser API] 详细错误: {traceback.format_exc()[:500]}")
            return {
                "success": False,
                "error": error_msg,
                "count": 0,
                "cache_file": ""
            }
    
    def get_cached_browsers(self) -> List[Dict[str, Any]]:
        """
        从缓存文件中获取浏览器列表
        
        Returns:
            浏览器列表（简化版：序号、ID、分组、名称、备注）
        """
        import json
        import os
        
        try:
            # 缓存文件路径
            current_dir = os.path.dirname(os.path.abspath(__file__))
            cache_file = os.path.join(current_dir, "浏览器列表完整缓存.json")
            
            if not os.path.exists(cache_file):
                print(f"[BitBrowser API] 缓存文件不存在: {cache_file}")
                return []
            
            with open(cache_file, 'r', encoding='utf-8') as f:
                cache_data = json.load(f)
            
            print(f"[BitBrowser API] 从缓存读取：{len(cache_data)} 个浏览器")
            return cache_data
        except Exception as e:
            print(f"[BitBrowser API] 读取缓存失败: {e}")
            return []
    
    def get_cached_group_names(self) -> List[str]:
        """
        从缓存中获取分组名称列表（去重、排序）
        
        Returns:
            分组名称列表
        """
        browsers = self.get_cached_browsers()
        if not browsers:
            return []
        
        # 提取所有分组名称（去重、过滤空字符串）
        groups = set()
        for browser in browsers:
            group = browser.get("group", "")
            if group and group.strip():
                groups.add(group.strip())
        
        # 排序并返回列表
        return sorted(list(groups))
    
    def get_cached_browsers_by_group(self, group_name: str) -> List[Dict[str, Any]]:
        """
        从缓存中获取指定分组的浏览器列表
        
        Args:
            group_name: 分组名称
        
        Returns:
            该分组的浏览器列表
        """
        browsers = self.get_cached_browsers()
        if not browsers:
            return []
        
        # 过滤出指定分组的浏览器
        group_browsers = [
            browser for browser in browsers
            if browser.get("group", "").strip() == group_name.strip()
        ]
        
        return group_browsers
    
    def get_seq_id_mapping(self, seqs: Optional[List[int]] = None, force_refresh: bool = False) -> Dict[int, str]:
        """
        获取序号到ID的映射关系（统一管理入口）
        
        ⚠️ 重要：这是获取序号→ID映射的唯一入口，其他程序必须使用此方法！
        
        规则：
        1. 必须通过此方法获取映射关系，禁止直接调用 get_all_browsers() 或访问缓存文件
        2. 优先从缓存读取
        3. 如果缓存文件不存在或为空，自动调用API获取并更新缓存
        4. 如果请求的序号在缓存中不存在，自动刷新缓存
        5. 缓存管理完全由封装API自动处理，其他程序无需关心
        
        Args:
            seqs: 需要查询的序号列表，None表示获取所有序号→ID映射
            force_refresh: 是否强制刷新缓存（默认False，仅在需要时自动刷新）
        
        Returns:
            字典：{序号: 浏览器ID}
            示例：{3438: "3616d3bcacc9458ebc93efe9395ac31b", 3439: "xxx", ...}
        
        使用示例：
            # 获取指定序号的映射
            mapping = api.get_seq_id_mapping([3438, 3439])
            browser_id = mapping.get(3438)
            
            # 获取所有序号的映射
            all_mapping = api.get_seq_id_mapping()
        """
        # 步骤1：检查缓存文件是否存在
        cached_browsers = self.get_cached_browsers()
        
        # 步骤2：如果缓存不存在或为空，自动获取并更新
        if not cached_browsers or force_refresh:
            print("[BitBrowser API] 缓存不存在或强制刷新，自动获取浏览器列表并更新缓存...")
            refresh_result = self.refresh_seq_id_cache()
            if refresh_result.get("success"):
                cached_browsers = self.get_cached_browsers()
            else:
                print(f"[BitBrowser API] 警告：刷新缓存失败，尝试直接从API获取...")
                # 如果刷新失败，直接从API获取（不更新缓存）
                cached_browsers = []
                all_browsers = self.get_all_browsers(page_size=100)
                for browser in all_browsers:
                    cached_browsers.append({
                        "seq": browser.get("seq"),
                        "id": browser.get("id", ""),
                        "group": browser.get("groupName", "") or browser.get("group", "") or "",
                        "name": browser.get("name", ""),
                        "remark": browser.get("remark", "") or browser.get("note", "") or browser.get("memo", "")
                    })
        
        # 步骤3：构建映射字典
        seq_to_id = {}
        for browser in cached_browsers:
            seq = browser.get("seq")
            browser_id = browser.get("id", "")
            if seq is not None and browser_id:
                seq_to_id[seq] = browser_id
        
        # 步骤4：如果指定了序号列表，检查是否都在缓存中
        if seqs:
            missing_seqs = [seq for seq in seqs if seq not in seq_to_id]
            if missing_seqs:
                print(f"[BitBrowser API] 缓存中未找到 {len(missing_seqs)} 个序号，自动刷新缓存...")
                # 自动刷新缓存
                refresh_result = self.refresh_seq_id_cache()
                if refresh_result.get("success"):
                    # 重新读取缓存
                    cached_browsers = self.get_cached_browsers()
                    seq_to_id = {}
                    for browser in cached_browsers:
                        seq = browser.get("seq")
                        browser_id = browser.get("id", "")
                        if seq is not None and browser_id:
                            seq_to_id[seq] = browser_id
                    # 再次检查
                    still_missing = [seq for seq in seqs if seq not in seq_to_id]
                    if still_missing:
                        print(f"[BitBrowser API] 警告：刷新后仍有 {len(still_missing)} 个序号未找到: {still_missing}")
        
        # 步骤5：如果指定了序号列表，只返回这些序号的映射
        if seqs:
            return {seq: seq_to_id[seq] for seq in seqs if seq in seq_to_id}
        else:
            # 返回所有映射
            return seq_to_id


# ================================================================================
# 修改记录
# ================================================================================
# 2025-12-10 - 专管封装api001
#   - 添加文件管理规则和使用规则说明
#   - 添加 get_seq_id_mapping() 统一入口方法
#   - 修改 open_browsers_by_seqs() 使用统一入口
#   - 实现缓存自动管理机制
#   - 完善使用规则：明确必须通过封装API的操作和允许直接使用的方法
#   - 明确创建/删除/更新操作必须通过封装API统一管理
# ================================================================================

