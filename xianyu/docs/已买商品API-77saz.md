# 已买的商品 API（来自 77.saz 抓包）

## 接口概览

| 项目 | 说明 |
|------|------|
| **接口名** | `mtop.idle.web.trade.bought.list` |
| **用途** | 拉取「我买到的」/ 已买商品列表（PC 端「已买到的」页） |
| **Host** | `h5api.m.goofish.com` |
| **路径** | `/h5/mtop.idle.web.trade.bought.list/1.0/` |
| **方法** | POST |
| **Content-Type** | `application/x-www-form-urlencoded` |

---

## 请求

### URL 与 Query 参数（与现有 mtop 一致）

- 基础 URL：`https://h5api.m.goofish.com/h5/mtop.idle.web.trade.bought.list/1.0/`
- Query 需带：`jsv`、`appKey=34839810`、`t`、`sign`、`v=1.0`、`type=json`、`accountSite=xianyu`、`dataType=json`、`timeout=20000`、`api=mtop.idle.web.trade.bought.list`、`valueType=string`、`sessionOption=AutoLoginOnly`，以及可选的 `spm_cnt`、`spm_pre`、`log_id`。

### Body（表单）

- 单参：`data`，值为 **JSON 字符串**（需 URL 编码后放在 body 里）。

抓包中的原始 body：

```
data=%7B%22pageNumber%22%3A1%2C%22orderStatus%22%3A%22ALL%22%7D
```

解码后为：

```json
{"pageNumber":1,"orderStatus":"ALL"}
```

| 参数 | 类型 | 说明 |
|------|------|------|
| `pageNumber` | number | 页码，从 1 开始 |
| `orderStatus` | string | 订单状态筛选，抓包为 `"ALL"`（全部）；可能还有如待付款、待发货等枚举，需后续抓包确认 |

---

## 请求头（与其它 mtop 一致）

- `Origin: https://www.goofish.com`
- `Referer: https://www.goofish.com/`
- `Content-type: application/x-www-form-urlencoded`
- `Cookie`：需带闲鱼登录态（如 `cookie2`、`_tb_token_`、`unb` 等）
- 签名：URL 中的 `t`、`sign` 与现有 mtop 签名规则一致（通常用 `_m_h5_tk` 等参与计算）

---

## 响应

- **Content-Type**：`application/json; charset=UTF-8`
- **Body**：JSON，结构为 mtop 标准（如 `data`、`ret` 等），其中应包含已买订单/商品列表；抓包中 15 号请求响应约 3,415 字节（可能含 gzip），具体字段需解压后解析。

---

## 调用顺序（77.saz 中「已买到的」页）

1. 打开页面：`GET https://www.goofish.com/bought?spm=...`（03）
2. 其它 mtop：如 gaia、user.page.nav 等（13、14、16…）
3. **已买列表**：`POST mtop.idle.web.trade.bought.list`，body `data={"pageNumber":1,"orderStatus":"ALL"}`（15）

---

## 小结

- **API**：`mtop.idle.web.trade.bought.list`，POST，body 里传 `data={"pageNumber":1,"orderStatus":"ALL"}`（可改页码与状态）。
- **签名与 Cookie**：与项目里已有 mtop 调用（如卖出订单、下单等）保持一致即可复用。
