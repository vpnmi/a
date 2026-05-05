# 卖出订单 Web 页

根据**店铺 UID** 查看已卖出商品，与桌面端「订单管理」同数据源（表 `sell_orders`，按 `user_key` 即店铺 uid 分桶）。

## 功能

- 输入店铺 UID 后点击「查询 / 刷新」从数据库加载订单
- 状态 Tab：全部、待发货、待付款、已发货、退款中、已成功、已关闭（数量与桌面端一致）
- 订单号精确查询、分页、每页 20/50/100 条
- 表格列：订单号、创建时间、商品id、买家、商品信息、上家商品id、总价、数量、状态、实付、操作（详情展开地址/电话/收货人）
- 商品信息 / 上家商品id 可点击打开闲鱼商品页
- 导出：勾选后导出选中订单，不勾选则导出当前页全部（TXT 制表符分隔）

数据需在**桌面端**点击「同步订单」从闲鱼接口拉取并写入数据库后，本页「刷新」才能看到最新结果。

## 部署到服务器

1. 环境变量与主项目一致（连接同一 MySQL）：
   - `DB_HOST`、`DB_USER`、`DB_PASSWORD`、`DB_NAME`（可选 `DB_PORT`）
2. 在项目根目录或 `web` 目录下执行：

```bash
# 项目根目录执行（推荐，便于 import db）
cd /path/to/xianyu-auto-reply-main
uvicorn web.app:app --host 0.0.0.0 --port 5000
```

或：

```bash
cd /path/to/xianyu-auto-reply-main/web
uvicorn app:app --host 0.0.0.0 --port 5000
```

需保证 `sys.path` 包含项目根（当前 `app.py` 已把根目录加入 path）。

3. 浏览器访问 `http://服务器IP:5000/` 即可。

## API

- `GET /`：返回 `index.html`
- `GET /api/shop_uids`：返回 `{ "shop_uids": ["uid1", ...] }`，用于输入框下拉提示
- `GET /api/sell_orders?shop_uid=xxx&status=all&page=1&page_size=20&order_id=`：返回 `{ "orders", "total", "counts", "page", "page_size" }`
