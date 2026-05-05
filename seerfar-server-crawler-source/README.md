# 热销数据服务（hot-products）

## 类目数据诊断

部署后可用管理员 Token 调用：

```http
GET /api/diag/categories
Authorization: Bearer <token>
```

返回全库条数、含 `category_cn_path` / `category_en_path` / `category_path` 的条数、填充率及样例 SKU。

爬虫日志目录下 `sync.log` 中搜索 `[upsert-diag]` 可看到**首条入库商品**的类目相关字段与全部字段名，便于对照 seerfar 接口是否变更。

## 更新类目数据

1. **修改解析逻辑后**（`index.mjs` 中 `extractCategoryFields` 等）：重启 Node 服务。
2. 在桌面客户端「热销选品」使用 **同步 → 同步 WB + Ozon（更新全库）**，使新解析逻辑重新写入 SQLite。
3. 若接口本身不再返回类目字段，需联系数据源或更新爬虫/接口，代码无法凭空生成类目。

## 仅爬取 Excel 中的「好卖产品」

将表格（`.xlsx`）放在本机任意路径，启动 Node 前设置环境变量指向该文件：

```bash
# Windows PowerShell 示例（路径请改成你的文件）
$env:CRAWL_EXCEL_PATH = "C:\Users\Administrator\Downloads\争取意见每个人都要写，这个东西直接影响到我软件的抓取数据.xlsx"
node index.mjs
```

也可用别名：`HOT_PRODUCTS_EXCEL_PATH`（与上面二选一）。

**行为说明**

- 读取 **第一个工作表**，自动识别列名（中英文均可）：
  - **SKU / nmId / 货号 / 商品ID** 等 → 收集为白名单；若至少有一个有效 SKU，则 **只对匹配 SKU 的商品入库**（其余搜索结果丢弃）。
  - **关键词 / 搜索词**、**标题 / 商品名** → 为每一行生成 **WB + Ozon** 搜索策略（可用 `CRAWL_EXCEL_PLATFORMS=wb` 或 `ozon` 只跑单平台）。
  - 可选列 **平台**：填写 `WB` / `Ozon` 可限制该行只在对应平台搜索。
- 若表头无法识别，则使用 **第一列非空文本** 作为搜索词。
- 仅有标题、无 SKU 列时：按标题子串 **过滤入库**（接口返回的标题需包含表格中的关键词/标题片段）。
- 未设置 `CRAWL_EXCEL_PATH` 时，行为与原来一致（全量策略 + 数据库热门类目）。

**调参**：`CRAWL_EXCEL_MAX_PAGES`（每个关键词策略最大翻页数，默认 80）；`CRAWL_EXCEL_PLATFORMS=wb|ozon|both`（默认 both，即每行在 WB 与 Ozon 各搜一次）。

`GET /api/stats` 会返回 `excelCrawlPath`、`excelCrawlActive`（是否已成功加载并生成策略）。

## 爬虫凭据

不间断爬取依赖管理员在 `/api/crawler/login` 配置的 seerfar 账号；无凭据时不会拉取新数据。

**桌面端**：在「设置」页填写 seerfar 邮箱/密码并保存（会调用上述接口）。

若点击「同步」提示 **未配置爬虫账号**，请先完成上述配置。

## YemeiData WB 热销榜抓取

`POST /api/sync` 支持可选参数 `source`，可切到 yemeidata 数据源：

```json
{
  "platform": "wb",
  "source": "yemeidata"
}
```

- `source` 默认值为 `seerfar`
- 设为 `yemeidata` 时，抓取页面为 `https://yemeidata.com/workbench/selection/hot`
- 账号仍通过 `POST /api/crawler/login`（桌面端设置页）配置

## 浏览器路径（Puppeteer）

爬虫使用 `puppeteer-core`，需本机已安装 **Google Chrome**、**Edge** 或 **Chromium**。  
Linux 服务器默认尝试 `/usr/lib64/chromium-browser/headless_shell` 等路径。

若启动失败，请设置环境变量：

```bash
export CHROME_PATH=/path/to/chrome
# 或
export PUPPETEER_EXECUTABLE_PATH=/path/to/chromium
```

Windows 常见路径会自动探测：`Program Files\\Google\\Chrome\\Application\\chrome.exe` 等。

## 抓不到数据时排查

1. 查看服务器目录下 **`sync.log`** 是否有 `策略 "xxx" 首次搜索无结果`、`搜索框未找到`、`被踢回登录页`。
2. 确认 seerfar 后台页面结构未大改（选择器失效需改 `crawler.mjs`）。
3. 调用 `GET /api/stats` 查看 `syncMessage` 最后一次进度说明。
4. **深度调试**：启动前设置 `CRAWLER_DEBUG=1`，可在控制台看到部分 JSON 解析与响应处理异常（勿长期在生产开启）。
5. **仍无列表时**：可设置 `CRAWLER_NO_BLOCK_RESOURCES=1` 关闭对图片/字体/媒体的请求拦截（少数 SPA 可能依赖资源加载后才发接口）。
6. 若一次搜索在超时内**未解析出商品列表**，但拦截到了 XHR，服务会在 **`server/crawler-last-samples.json`** 写入最近若干条响应样例（URL、片段），便于对照接口是否变更。

爬虫已避免用 **`analytics` 等过宽关键字** 过滤 URL，以免把真实业务接口当成统计脚本跳过。

**XHR 策略**：对 **`seerfar.cn` / `seerfar.com`** 主域的响应，在排除静态资源后 **一律尝试 `JSON.parse` + 提取列表**，不再依赖 URL 中是否包含 `api`、`product` 等关键字（路径变更时仍尽量能命中）。

## 类目字段（持续兼容）

服务端会尝试从 **`categoryInfo`（含 JSON 字符串）**、`extra` / `ext` / `metadata`、`breadcrumbs` 面包屑、**数组型 `categoryPath`**、`dimension` / `extra` / `raw` 等嵌套对象中解析类目路径与 ID。同步后若仍大量为空，请查看 `sync.log` 中 `[upsert-diag]` 的字段名并反馈。

## 入库 SKU 与字段兼容

接口若返回 **`nmId` / `vendorCode` / `productId`** 等而没有 `sku`，服务端会 **`deriveProductSku`** 自动推导后再写入，避免整批数据被丢弃。标题、链接也兼容 `name`、`productName`、`url` 等别名。

若 `sync.log` 出现 **`[upsert-warn] 本批 N 条全部未入库`**，请把该条日志中的「首条键」发出来便于继续适配字段。

## 持续自动更新（不间断）

服务启动且已配置爬虫凭据时，会进入 **`continuousCrawl` 循环**：每跑完一轮全量策略后，等待一段时间再跑下一轮。

- **默认间隔**：**2 分钟**（原为 3 分钟，可通过环境变量覆盖）。
- **配置间隔**（分钟，最小为 1）：

```bash
export CRAWL_INTERVAL_MINUTES=1
node index.mjs
```

- **`GET /api/stats`** 返回 `crawlerConfigured`（是否已配置爬虫账号）、`crawlIntervalMinutes`（当前间隔）。

**重要**：Node 进程需 **长期运行**（如 `systemd`、`pm2`、`docker`）。若只偶尔手动启动服务，数据不会自动持续更新。

```bash
# 示例：pm2
pm2 start index.mjs --name seerfar-server --cwd /path/to/server
```
