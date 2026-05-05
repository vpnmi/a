# 订单详情 API（来自 88.saz 抓包）

## 接口概览

| 项目 | 说明 |
|------|------|
| **接口名** | `mtop.idle.web.trade.order.detail` |
| **用途** | 订单详情（含收货地址、订单状态、商品信息等），PC 端「订单详情」页进入时调用 |
| **Host** | `h5api.m.goofish.com` |
| **路径** | `/h5/mtop.idle.web.trade.order.detail/1.0/` |
| **方法** | POST |
| **Content-Type** | `application/x-www-form-urlencoded` |

---

## 请求

### Body（表单）

- 单参：`data`，值为 **JSON 字串**（需 URL 编码）。

抓包解码后：

```json
{"tid":"2701717179007006878"}
```

| 参数 | 类型 | 说明 |
|------|------|------|
| tid | string | 订单 ID（orderId） |

---

## 响应中的收货地址

成功时 `ret` 含 `"SUCCESS::调用成功"`，业务数据在 `data`。收货地址在 **components** 里 `render === "addressInfoVO"` 的区块中：

- `data.components[]` 中找出 `render == "addressInfoVO"` 的项
- 该项的 `data` 结构示例：

```json
{
  "address": "江西省上饶市余干县玉亭镇地址: 江西省上饶市余干县玉亭镇九峰路55号电话: 18062352755  收货人: 陈冬",
  "name": "李22",
  "phoneNumber": "13817197712",
  "modifyAddress": { ... },
  "modifyTips": "修改前请先和卖家沟通，\n卖家同意后新地址才会生效"
}
```

| 字段 | 说明 |
|------|------|
| **address** | 完整收货地址字串（可能包含「地址:」「电话:」「收货人:」拼接在一起） |
| **name** | 收货人姓名 |
| **phoneNumber** | 收货人电话 |

代码解析建议：遍历 `data.components`，若 `c.render == "addressInfoVO"`，则从 `c.data` 取 `address`、`name`、`phoneNumber` 作为订单的收货信息。若同时存在 `orderInfoVO` 的 `orderInfoList` 中 title 为「收货地址」的项，可优先或并存使用；实测 88.saz 中订单详情页的收货信息主要由 **addressInfoVO** 提供。

---

## 与已买列表的关系

- **已买列表**：`mtop.idle.web.trade.bought.list`，列表接口不一定返回收货地址。
- **订单详情**：本接口 `mtop.idle.web.trade.order.detail` 按订单 ID 查询，**可拿到收货地址**。已买商品若列表无地址，可点「详情」时调用本接口补全并展示。

---

## 抓包来源

- 文件：`88.saz`
- 场景：PC 端从「已买到的」进入某笔订单的「订单详情」页（URL 含 `order-detail?orderId=...`）。
- 对应请求：`raw/46_c.txt`（POST order.detail），响应：`raw/46_s.txt`。
