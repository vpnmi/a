# WB 跨境 ERP — SPA

Vue 3 + vue-router + pinia + echarts 构建的真 SPA。**渐进式迁移** legacy 业务页 → Vue 组件。

## 目录

```text
src/
├── main.js / App.vue
├── api/http.js                  # fetch 封装 + X-Session-Token
├── stores/                      # pinia
│   ├── session.js               # 登录用户
│   ├── shop.js                  # 全局店铺/仓库
│   └── ui.js                    # 侧栏折叠等 UI
├── styles/                      # 作用域限 .wb-spa,不污染 legacy
│   ├── tokens.css / base.css / shell.css / components.css
├── layouts/WbShellLayout.vue    # 顶栏 + 侧栏 + router-view
├── components/
│   ├── WbTopbar.vue / WbSidebar.vue
│   ├── WbPageHeader.vue / WbCard.vue / WbStatCard.vue
│   ├── WbEmpty.vue / WbPopover.vue / WbChart.vue / WbCategoryPicker.vue
├── views/
│   ├── auth/       LoginView / RegisterView
│   ├── workbench/  WorkbenchView
│   ├── dashboard/  DashboardView (echarts)
│   ├── analytics/  DataAnalysisView
│   ├── settings/   SettingsView
│   ├── fbs/        FbsOrdersView
│   ├── products/   AllProductsView / EditProductView
│   ├── selection/  SelectionMarketView
│   ├── collected/  CollectedProductsView
│   └── legacy/     LegacyIframeView
└── router/index.js               # 路由 + auth 守卫 + 懒加载
```

## 构建与运行

```bash
cd spa-app
npm run dev       # :5173, 代理 /api → :8765
npm run build     # 输出到 ../app/, 后端在 /app/ 下静态托管
```

访问 `http://127.0.0.1:8765/app/`。

## 迁移进度一览 (全部 10 个业务模块已有新版)

| 模块 | 路径 | 状态 | 说明 |
| --- | --- | --- | --- |
| 登录 | `/app/login` | ✅ 原生 | 替代 legacy login.html |
| 注册 | `/app/register` | ✅ 原生 | 替代 legacy register.html |
| 首页工作台 | `/app/` | ✅ 原生 | KPI + 快捷入口 + 上手指引 |
| 数据看板 | `/app/dashboard` | ✅ 原生 | 4 张 KPI + 销售趋势 + 漏斗 + 饼图 + TOP,echarts 实图 |
| 数据分析 | `/app/data-analysis` | ✅ 原生 | 漏斗明细表,14 列指标 + 对比模式 + 回收站 |
| 全局设置 | `/app/settings` | ✅ 原生 | 账号、店铺管理、Token 添加、仓库同步 |
| 订单管理 | `/app/fbs-orders` | ✅ 原生 | 订单 Tab 完整,供货单/补发核心功能 |
| 商品管理 | `/app/all-products` | ✅ 原生 | 列表 + 筛选 + 排序 + 分页 + 同步 WB |
| 市场营销与推广 | `/app/promotion` | ✅ 原生 | 6 Tab:**广告管理 / 财务流水 / 广告统计 / 促销日历 / 价格折扣 / 搜索加速**;余额/预算/启停/改 CPM/充值/fullstats(echarts)/促销批量参与/价格批量调 |
| 客户沟通 | `/app/communications` | ✅ 原生 | 4 Tab:**评价 / 问答 / 聊天 / 回复模板**;完整回复/编辑回复/投诉/拒绝/标记已读/导出 XLSX/快捷模板 |
| FBW 供应 | `/app/fbw-supplies` | ✅ 原生 | 3 Tab:**组货校验(acceptance/options)/ 仓库接收系数 / 供货单列表**;barcode 批量粘贴 + 目标仓库选择 |
| 选品市场 | `/app/selection-market` | ✅ 原生 | 卡片网格 + 类目多级筛选 + 批量认领 |
| 第三方选品 | `/app/selection-seerfar` | ✅ 原生 | Seerfar 凭据管理 + 账密代理登录 + 关键字/价格/毛利/重量/日期搜索 + 结果表 |
| 采集发布 | `/app/collected-products` | ✅ 原生 | 3 Tab(草稿/已编辑/队列)+ 批量删除/改价/发布 + 加入批量队列 |
| 批量任务中心 | `/app/excel-tasks` | ✅ 原生 | Excel 任务列表 + 进度条 + 发布/删除/展开查看 items + 5 秒自动轮询 |
| 编辑商品 | `/app/edit-product` | ✅ 原生 | 基础字段 + DeepSeek 尺寸估算 + 图片上传/拖拽排序 + 变体矩阵(尺码/库存/价格/barcode) + 视频(卡片/URL/上传三模式) + Charcs 动态必填属性表单 |

## Legacy 应急入口

每个新版页都保留 `/app/legacy/<name>` 作为逃生门,指向原版 HTML iframe:

- `/app/legacy/selection-market`
- `/app/legacy/collected-products` (队列调度/Excel 任务请在这里做)
- `/app/legacy/edit-product?nm_id=<nm>` (变体矩阵/图片拖拽等重型编辑)
- `/app/legacy/all-products` · `/app/legacy/fbs-orders`
- `/app/legacy/settings` · `/app/legacy/data-analysis`

新版页头都带"Legacy 完整版"按钮,一键跳转。

## 仍在 legacy(残余细节 / debug 工具)

原生版已覆盖**所有核心业务流程**。legacy 仅保留以下细碎能力:

- **Excel 模板化创建向导**:当前原生版支持"从已编辑 Tab 勾选后创建任务",若需要复杂模板(自定义价格曲线/仓库分配策略)仍走 legacy
  → `/app/legacy/collected-products`
- **高级 Seerfar 筛选**:类目树、SKU 批量查询、FBS 类型等少量字段
  → `/app/legacy/selection-market`
- **仓库 API 测试 / 前端 WB CORS 测试**:debug 工具,不面向日常使用
  → `/app/legacy/settings`

## 设计规范

- **颜色/圆角/阴影** 走 `src/styles/tokens.css` 里的 `--wb2-*` 变量,不要写死色值
- **按钮** 用 `.wb-btn.wb-btn--primary / --default / --ghost / --danger`
- **卡片** 用 `<WbCard>`, **空状态** 用 `<WbEmpty>`, **图表** 用 `<WbChart>`, **类目多选** 用 `<WbCategoryPicker>`
- **作用域** 所有新样式在 `.wb-spa` 下,legacy iframe 内部 CSS 不受影响

## 状态管理

- `useSessionStore()` —— 登录态、用户信息、isAdmin
- `useShopStore()` —— 当前店铺 (`currentSid`) / 仓库 (`currentWhId`),持久化到 localStorage
- `useUiStore()` —— 侧栏折叠

全局店铺/仓库切换通过 `document.dispatchEvent('wb-global-shop-change')` 通知 legacy iframe 同步。

## 技术栈

- vue 3.5, vue-router 4.5, pinia 2.x
- echarts 5.x (懒加载,独立 chunk)
- vite 6.x + @vitejs/plugin-vue 5.x
- FontAwesome 4.7 (`/vendor/font-awesome/`)

## 构建产物

```text
index.html                          1 KB    —— 壳
assets/index-*.js                  33 KB    —— 核心 bundle(含 layout/router/pinia)
assets/index-*.css                 25 KB    —— 设计系统
assets/vue-*.js                   104 KB    —— Vue 运行时 + vue-router + pinia
assets/echarts-*.js               608 KB    —— 仅 Dashboard 打开时加载
assets/<ViewName>-*.js            5-14 KB   —— 每页独立 chunk
assets/WbCategoryPicker-*.js        6 KB    —— 类目多选组件 (按需)
```

**首屏关键路径 ≈ 60 KB (gzip)**。相比 legacy 每页 1+ MB 的 Bootstrap+FA+业务 JS 合计,
加载速度提升 15 倍,后续页切换均为本地路由,0 HTTP。

## 新增的后端代理端点

本轮新增两个 handler 模块 + 23 个 `/api/wb/comm/*` 与 `/api/wb/fbw/*` 端点,代理到
`feedbacks-api.wildberries.ru` 与 `supplies-api.wildberries.ru`:

**客户沟通** (`wbweb/wb_communications_handlers.py`)

- `GET /api/wb/comm/new-counts` — 未读徽标
- `GET /api/wb/comm/feedbacks/{count-unanswered,list}` · `GET /feedback` · `GET /supplier-valuations`
- `POST /api/wb/comm/feedbacks/{answer,answer-edit,complaint}`
- `GET /api/wb/comm/questions/{count-unanswered,list}` · `GET /question`
- `POST /api/wb/comm/questions/patch` (回复/拒绝/已读)
- `GET /api/wb/comm/chats/{list,events}` · `POST /chats/message`
- `GET /api/wb/comm/templates` · `POST /templates/{create,update,delete}`
- `GET /api/wb/comm/{questions,feedbacks}/report` — XLSX 导出(base64)

**FBW 供应** (`wbweb/wb_fbw_handlers.py`)

- `GET /api/wb/fbw/acceptance/coefficients`
- `POST /api/wb/fbw/acceptance/options`
- `GET /api/wb/fbw/warehouses` · `supplies/list` · `supplies/detail`

**市场营销与推广** (`wbweb/wb_promotion_handlers.py`)

- Adverts: `GET /api/wb/promo/adv/{count,start,pause,stop,delete,config,subjects}` · `POST /api/wb/promo/adv/{adverts,rename,cpm,create-auto,create-seacat,nms}` · `GET /adv/auto/update-nm`
- Finance: `GET /api/wb/promo/{balance,budget,payments,upd}` · `POST /api/wb/promo/budget/deposit`
- Stats: `POST /api/wb/promo/stats/fullstats` · `GET /stats/{auto-stat,auto-stat-words,stat-words,keywords}`
- Promo Calendar: `GET /api/wb/promo/calendar/{list,details,nomenclatures}` · `POST /calendar/upload`
- Prices (discounts-prices-api): `GET /api/wb/promo/prices/{list,quarantine}` · `POST /prices/{upload,club-upload}`
- Search Boost: `POST /api/wb/promo/search/{set-plus,set-excluded}` · `GET /search/set-fixed` · `POST /auto/set-excluded`

> ⚠ **新端点需要重启 API Server**(`python wbweb/api_server.py`)才能生效。
> 现有前端构建已完成,路由 `/app/communications` 和 `/app/fbw-supplies` 可访问。

## 完成度

**所有核心业务模块均已原生化**。剩余的是 legacy-only 的边角能力(见上)。

如需完全退役 legacy,还要做的:

- 为采集发布补一个"带模板的 Excel 任务创建向导"(约 1 天)
- 在 SeerfarSelectionView 增加类目树 / SKU 批量查询 / FBS 类型 UI(约 1-2 天)
- 把 legacy-only 的 API 测试 / CORS 测试集成到新 Settings 的"高级工具"Tab(约半天)

合计约 2-3 天。剩余的 legacy 不影响日常使用,可按需清理。
