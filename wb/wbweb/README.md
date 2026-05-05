# wbweb — Wildberries 采集 / 商品管理（Web）

## 目录说明

- `index.html` — 入口，跳转到 **登录页**（未登录不可进业务页）
- `login.html` / `register.html` — 用户登录、注册
- `data-analysis.html` / `settings.html` — 侧栏「数据分析」「全局设置」
- `collected-products.html` — **WB 采集箱**（`#wb-collect-box`）：Bootstrap 5 + Font Awesome 4，DOM 与参考页 `wb-collect-box` / `wb-unclaimed-content` 对齐
- `css/collected-products.css` — 在 Bootstrap 上补充紫色主题、bootstrap-table 风格复选框与商品头像等
- `js/collected-products.js` — `name="wb-collect-status"` 切换各 `content-tab`、已编辑等表格渲染、全选、分页（示例总数 171）

## 本地预览（推荐：带数据库接口）

1. 在 `wb/wb_config.json` 中配置好 `db`（MySQL），并 `pip install pymysql`。
2. 在 **`wbweb` 目录**启动（会同时提供页面 + API，**不要**只用 `http.server`）：

```bash
cd wbweb
python api_server.py
```

3. 浏览器打开：`http://127.0.0.1:8765/` 或 `login.html` → **注册/登录** 后再进 `collected-products.html` 等页面。  
   - **业务页**（`collected-products.html`、`data-analysis.html`、`settings.html`）在 `<head>` 中加载 `auth-guard.js`：**无会话则立即跳转登录**。  
   - **接口**：`GET /api/collected-products`、`GET /api/collected-counts`、`POST /api/wb/seller-info` **均需已登录**（请求头 `X-Session-Token`）；未登录返回 `401`。  
   - 已编辑表格：`GET /api/collected-products?page=1&page_size=20`（需登录）  
   - 全局设置：`POST /api/user/shops` 保存店铺；`POST /api/wb/seller-info` 查询 WB（需登录）  
   - 登录态：`sessionStorage` + `js/session.js`；`js/collected-products.js` 等对 API 自动带鉴权头。

### 用户与关联店铺（MySQL）

与 `wb_config.json` 的 **同一数据库** 中自动建表（首次调用 `wb_auth_db` 或相关 API 时）：

| 表名 | 说明 |
|------|------|
| `wb_users` | 用户：`username`（唯一）、`password_hash`（PBKDF2）、`email`、`display_name` |
| `wb_user_sessions` | 登录会话：`token`、`user_id`、`expires_at`（默认 7 天） |
| `wb_user_shops` | 用户关联 WB 店铺：`user_id`、`wb_api_token`、`seller_sid`、`shop_name`、`seller_info_json` |

> **安全说明**：WB Token 当前为明文入库，仅适合内网/自用；若对外部署请改为加密存储并启用 HTTPS。

接口摘要：

- `POST /api/auth/register` — body: `username`, `password`, `email?`, `display_name?`
- `POST /api/auth/login` — body: `username`, `password` → 返回 `token`（写入前端 `sessionStorage`）
- `POST /api/auth/logout` — 需 `X-Session-Token` 或 body `token`
- `GET /api/auth/me` — 需 `X-Session-Token`
- `GET /api/user/shops` — 当前用户店铺列表（**不返回完整 Token**，仅尾部掩码）
- `POST /api/user/shops` — body: `token`（WB API Token）, `seller`（可选，缺省则服务端再调 seller-info）；**同一用户 + 同一 Token 只保留一条店铺记录**（再次提交则更新快照）。全局设置页在「查询店铺信息」成功后会**自动调用**本接口保存。

改端口：`set WB_WEB_PORT=9000`（Windows）或 `export WB_WEB_PORT=9000`（Linux/macOS）后再运行 `api_server.py`。

### 仅看静态 HTML（无数据库）

直接打开 `collected-products.html` 或 `python -m http.server` 时，**没有** `/api/*`，列表会提示加载失败。

## 与参考 HTML 的差异说明

- **已对齐**：`btn-check` 状态单选、`wb-*-content` 分块、`#wb-unclaimed-table` 表头字段（含 `bs-checkbox`、`sortable desc`、采集价格 `help-tips`）、行内 `avatar product-avatar` + `collect-product-title`、`fa-calendar-check-o` / `fa-trash`、`card-body bs-table-result`、`bootstrap-table` 外层与底部分页文案样式。
- **未接入（可后续补）**：`bootstrap-table` / jQuery 插件本体（固定表头双表格、加载中遮罩）、Tom Select 对 `form-select` 的包装、Element UI 的 `el-select`（各 Tab 用原生 `form-select` 代替以减依赖）。

## 后续步骤

- 对接本地/远程接口：按 Tab 状态、创建人筛选拉取 `wb_collected_products` 等表数据
- 批量关联店铺 / 批量删除 / 行操作 调用后端 API
