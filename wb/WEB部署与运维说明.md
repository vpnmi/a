# WB Web 端部署与运维说明

## 1. 当前部署方案是什么

本项目当前采用的是：

- 进程托管：`systemd`（Linux 系统服务）
- Web 服务程序：`python3 /www/wwwroot/wb/wbweb/api_server.py`
- 监听端口：`8765`
- 代码目录：`/www/wwwroot/wb`
- 前端与 API：同进程同端口（`wbweb` 静态页面 + `/api/*`）
- 面板关系：可与宝塔共存，但不依赖宝塔 Python 项目管理器

一句话：这是 **Python + systemd 常驻服务** 方案，宝塔主要用于域名、反向代理、SSL、防火墙。

---

## 2. 服务管理（启停重启）

服务名：`wb-web.service`

- 查看状态  
  `sudo systemctl status wb-web.service`

- 启动服务  
  `sudo systemctl start wb-web.service`

- 停止服务  
  `sudo systemctl stop wb-web.service`

- 重启服务  
  `sudo systemctl restart wb-web.service`

- 开机自启  
  `sudo systemctl enable wb-web.service`

- 取消开机自启  
  `sudo systemctl disable wb-web.service`

- 实时日志  
  `sudo journalctl -u wb-web.service -f`

- 最近 200 行日志  
  `sudo journalctl -u wb-web.service -n 200 --no-pager`

---

## 3. 当前服务文件位置（服务器）

`/etc/systemd/system/wb-web.service`

核心参数如下：

- `WorkingDirectory=/www/wwwroot/wb`
- `ExecStart=/usr/bin/python3 /www/wwwroot/wb/wbweb/api_server.py`
- `Environment=WB_WEB_PORT=8765`
- `Restart=always`

---

## 4. 域名绑定怎么做（宝塔）

> 说明：DNS 解析在域名服务商后台配置；宝塔只负责站点绑定与反向代理。

### 第一步：DNS 解析（域名平台）

新增 `A` 记录：

- 主机记录：`wb`（或 `@`）
- 记录值：`81.68.81.201`

等待解析生效。

### 第二步：宝塔添加站点

宝塔 -> 网站 -> 添加站点

- 域名：`wb.你的域名`
- 类型：纯静态
- 站点根目录可用：`/www/wwwroot/wb_site`（仅做入口占位）

### 第三步：宝塔反向代理到本地服务

进入该站点 -> 反向代理 -> 添加

- 代理名称：`wb_api`
- 目标 URL：`http://127.0.0.1:8765`
- 发送域名（Host）：保持默认（透传）

保存并启用。

### 第四步：配置 SSL

站点 -> SSL

- 申请 Let’s Encrypt
- 开启“强制 HTTPS”

最终访问地址：

- `https://wb.你的域名/collected-products.html`

---

## 5. 端口与安全建议

- 测试阶段可临时放行 `8765/tcp`
- 正式阶段建议：
  - 仅放行 `80/443`
  - `8765` 只允许本机回环或内网访问
  - 通过宝塔 Nginx 反代访问

---

## 6. 常见故障排查

### 1) 浏览器 502

优先检查：

- 服务是否在跑：`systemctl status wb-web.service`
- 本机探活：`curl -I http://127.0.0.1:8765/collected-products.html`
- 宝塔反向代理目标是否正确：`127.0.0.1:8765`
- 云安全组 / 宝塔防火墙是否放行对应端口

### 2) 页面打不开但服务是 active

通常是外网链路问题（安全组、防火墙、反代配置），不是程序本体问题。

### 3) 地址写错

正确页面是：

- `/collected-products.html`

不是：

- `/collected-products.ht`

---

## 7. 本地桌面端仅采集（不启动本地 Web）

本地运行桌面端时，先设置环境变量：

- PowerShell：`$env:WB_SKIP_WEB_SERVER='1'; python -m wb.wb_browser_ui`

这样本地不再拉起 `8765`，仅保留桌面采集能力。

---

## 8. 后续更新代码怎么发布

推荐流程：

1. 本地更新 `wb` 代码
2. 上传到服务器 `/www/wwwroot/wb`
3. 重启服务：`sudo systemctl restart wb-web.service`
4. 观察日志：`sudo journalctl -u wb-web.service -n 100 --no-pager`

