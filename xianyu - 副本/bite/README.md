# bite - 比特浏览器闲鱼采集

使用比特浏览器 + Playwright 采集闲鱼商品详情，支持挤爆时自动换 IP/指纹重试。

## 前置条件

1. **比特浏览器**：已安装并启动，API 默认 `http://127.0.0.1:54345`
2. **Python 依赖**：`pip install playwright requests && playwright install chromium`
3. **API Token**：若比特浏览器开启鉴权，设置环境变量 `BIT_API_TOKEN`

## 用法

```bash
# 采集商品（自动创建窗口或使用代理）
python -m bite.run_collect 871206715990

# 指定 URL
python -m bite.run_collect "https://www.goofish.com/item?id=871206715990"

# 指定已有窗口 ID
python -m bite.run_collect 871206715990 --browser-id xxx

# 输出原始 API JSON
python -m bite.run_collect 871206715990 --raw

# 挤爆时重试次数（默认 3）
python -m bite.run_collect 871206715990 --max-retry 5
```

## 代理配置

在 `bite/proxies.txt` 中配置代理，每行一个：

```
socks5://user:pass@host:port
http://user:pass@host:port
```

挤爆时会按顺序换 IP 并重试；无代理时仅更新指纹。

## 流程说明

1. 创建或复用比特浏览器窗口（每次打开可更新指纹和代理）
2. 打开窗口，Playwright 连接 ws 端点
3. 注入脚本捕获 `mtop.taobao.idle.pc.detail` 响应
4. 采集成功则返回；若检测到挤爆，关闭窗口 → 换 IP/指纹 → 重新打开 → 重试

## 模块说明

| 文件 | 说明 |
|------|------|
| `bit_api.py` | 比特浏览器 API：创建/更新/打开/关闭窗口 |
| `proxy_manager.py` | 代理管理：读取、消耗代理 |
| `collector.py` | 采集逻辑：Playwright + 注入脚本 |
| `config.py` | 配置：API 地址、Token、代理路径 |
