# WB API 功能总览

来源：[WB API 开发者文档](https://dev.wildberries.ru/en?utm_source=seller-portal&utm_campaign=api-integrations&utm_content=cta-banner-link)

---

## 门户入口与工具

| 入口 | 说明 |
|------|------|
| **Documentation** | 官方 API 文档 |
| **Release Notes** | 版本与更新说明 |
| **Sandbox** | 沙箱测试环境 |
| **Swagger** | 在线 API 调试 |
| **API Status** | 服务状态与事件日志 |
| **Community** | 开发者社区 |

---

## 一、商品与内容（Product Management）

- **商品内容管理**：商品信息、图文、属性等
- **价格管理**：定价、促销价等
- **仓库与库存**：仓库信息、库存数量、库存水平

适用场景：商品管理、发布、上下架、改价、库存同步。

---

## 二、订单（Orders）

| 类型 | 说明 |
|------|------|
| **FBS** | 组装任务、元数据、发货、通行证等 |
| **DBW** | 订单流程：组装、状态更新、元数据 |
| **DBS** | 订单流程：组装、配送、状态更新、元数据 |
| **In-Store Pickup** | 门店自提：组装、状态更新、元数据 |

适用场景：订单列表、状态更新、发货、自提。

---

## 三、供应与仓储（FBW Supplies）

- 供应单管理
- 仓库数据
- 供应状态

适用场景：备货、入库、供应单跟踪。

---

## 四、营销与促销（Marketing and Promotions）

- **促销日历**
- **WB Promotion / WB Media** 活动创建与运行
- **竞价（Bids）** 管理
- **财务与统计**：投放花费、效果统计

适用场景：广告、促销、活动、数据分析。

---

## 五、客户沟通（Customer Communication）

- 客户问题与反馈
- 聊天与置顶反馈
- 退货处理

适用场景：客服、评价、退货工单。

---

## 六、资费（Tariffs）

- 订阅/套餐说明
- 物流费用
- 退货政策与费用

适用场景：成本核算、费用查询。

---

## 七、分析与数据（Analytics and Data）

- **搜索分析**：商品相关搜索词
- **库存报表**
- **销售漏斗**

适用场景：数据分析、选品、运营报表。

---

## 八、报表（Reports）

- 商品报表
- 扣款（Holdbacks）
- 验收费用（Acceptance expenses）
- 付费仓储明细

适用场景：财务对账、仓储成本分析。

---

## 九、文档与核算（Documents and Accounting）

- 余额
- 销售报表
- 单据与文档流

适用场景：对账、开票、财务文档。

---

## 与你当前项目的对应关系

| 你的功能模块 | 可用的 WB API 方向 |
|--------------|--------------------|
| **商品管理** | Product Management（内容、价格、库存） |
| **商品发布** | Product Management（创建/更新商品） |
| **数据分析** | Analytics and Data、Reports、Marketing 统计 |
| **采集** | 需内嵌浏览器登录后台或配合 Product API 写入 |

建议：在 [Swagger](https://dev.wildberries.ru/en) 或文档页找到具体接口（如商品列表、创建商品、报表接口），用你已有的 JWT Token 在请求头 `Authorization: Bearer <token>` 调用；采集仍可用 Qt 浏览器做登录与页面数据抓取，再通过 API 回写。
