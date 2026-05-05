# WB 俄罗斯 - 商品管理 / 发布 / 数据分析

Qt 桌面端：内嵌浏览器打开 WB 卖家后台，采集、发布、数据分析时会用到浏览器。API 请求使用配置的 JWT Token。

## 运行

```bash
cd wb
pip install -r requirements.txt
python wb_browser_ui.py
```

或在本项目根目录：

```bash
python -m wb.wb_browser_ui
```

## 配置

- **API Token**：在 `wb_config.json` 中设置 `api_token`（JWT），或设置环境变量 `WB_API_TOKEN`。
- **卖家后台地址**：`wb_config.json` 中 `seller_base_url`，默认 `https://seller.wildberries.ru/`。
- **Python 拉 v4/detail（反爬 498）**：`pip install -r requirements.txt` 会安装 **curl_cffi**（模拟 Chrome TLS）。若 pip 走代理失败，请先关闭失效的 `HTTP_PROXY`/`HTTPS_PROXY` 或在能联网的环境安装。
  - 若仍返回 antibot 页：在浏览器打开 `wildberries.ru` 通过校验后，从开发者工具复制 **Cookie**，写入环境变量 **`WB_COOKIE`** 或 **`WB_V4_COOKIE`**，或在 `wb_config.json` 增加 `"wb_cookie": "这里粘贴整段"`（勿泄露给他人）。

浏览器 Cookie/缓存 持久化在 `wb/.browser_data/wb_storage`，重启后无需重复登录。

### 类目属性名（俄文 → 中文）

- 编辑页加载商品时，服务端根据 `charcs_schema_json` 提取属性名，在表 **`wb_charc_label_zh`** 查已有译文；**没有的**会批量调用 **DeepSeek**（`deepseek-chat`），结果写入库，响应里带 `charc_display_names`，前端标签显示中文，俄文以小字附在括号内。
- **密钥**：环境变量 **`DEEPSEEK_API_KEY`**，或 `wb_config.json` 的 **`deepseek_api_key`**。
- **关闭在线翻译**（仅用库里已有）：环境变量 **`WB_SKIP_CHARC_DEEPSEEK=1`**。
- 建表在首次 **`init_table` / 保存采集`** 时自动执行（与 `wb_collected_products` 同库）。

## 测试发布（Content API）

采集入库后，可用脚本把 **同一条 nm 的库记录** 组装成 `POST /content/v2/cards/upload` 试发：

```bash
cd wb
python wb_publish_test.py 211422296 --dry-run
python wb_publish_test.py 211422296 --apply
# 需要主图时务必加 --upload-media；--apply 时货号默认带随机后缀（可用 --vendor 指定前缀）：
python wb_publish_test.py 211422296 --apply --upload-media
python wb_publish_test.py 211422296 --apply --vendor 我的前缀 --upload-media
# 必须固定整段货号（且保证店内未占用）时：
python wb_publish_test.py 211422296 --apply --vendor 固定货号 --no-vendor-random --upload-media
```

- 需配置 **`api_token`**（**Content** 发卡片；**商品列表**按官方说明常需 **Promotion** 权限）与 **MySQL `db`**。
- 先 **`--dry-run`** 看 JSON；确认后再 **`--apply`**（会真实创建/更新卡片，以官方返回为准）。
- **主图**：`basket*.wbbasket.ru` 等链 WB **无法用 media/save 代拉**，脚本会**本机下载**后走 **`POST /content/v3/media/file`**；其它公网图先 **media/save**，失败再 **media/file**。下载失败可安装 **`curl_cffi`**。列表解析 nmID 会多次重试。
- **`characteristics`** 默认为空；类目若强制属性，接口会报错，需对照 `charcs` 自行补全后再发。

---

## cursor
我的专属 Cursor 指令集 & 云记忆库（私有）
