# WB API 商品相关数据说明

## 一、商品列表接口（当前在用）

**接口**：`POST https://content-api.wildberries.ru/content/v2/get/cards/list`  
**文档**：[Work with products](https://dev.wildberries.ru/en/openapi/work-with-products)

### 拉取方式与数量

- **分页**：cursor 分页，每批最多 **limit（建议 50）**，可多次请求直到 `cursor` 无下一页。
- **类别**：不按类别过滤，一次请求返回**当前账号下所有类目**的商品；通过多次分页可拉全量（例如 6000+ 条）。

### 单条卡片返回字段（与类目、维度）

| 字段 | 说明 | 当前表格 |
|------|------|----------|
| `nmID` | 商品卡 ID | nmID |
| `imtID` | 图片/模板 ID | — |
| `nmUUID` | 卡片 UUID | — |
| **`subjectID`** | **类目 ID（数字）** | — |
| **`subjectName`** | **类目名称（文本）** | **类目** |
| `vendorCode` | 货号 | 货号 |
| `brand` | 品牌 | 品牌 |
| `title` | 标题 | 商品名 |
| `description` | 描述 | — |
| `createdAt` / `updatedAt` | 创建/更新时间 | 更新时间 |
| `dimensions` | 尺寸重量等 | — |
| `characteristics` | 属性数组 | — |
| `sizes` | 规格/SKU 数组 | — |

**结论**：  
- **类目**：有，用 `subjectName`（或 `subjectID`）即可，已加到表格「类目」列。  
- **访问量、销量**：该接口**不返回**访问量、销量，表格里这两列目前只能是「—」或后续从统计接口补。

---

## 二、访问量、销量等统计（需单独接口）

访问量、销量、点击、加购等属于**分析/统计**，需用 **Analytics** 类接口，且通常需要**分析类 Token**（与内容接口可能不同）。

### 销售漏斗（推荐）

- **按商品统计（按期间）**  
  `POST /api/analytics/v3/sales-funnel/products`  
  - 可按 `nmIds`、`brandNames`、`subjectIds`、`tagIds` 过滤。  
  - 返回：曝光、点击、加购、下单、购买等，最多约 365 天。

- **按商品统计（按天）**  
  `POST /api/analytics/v3/sales-funnel/products/history`  
  - 最近 7 天按天维度。

- **按分组统计（按天）**  
  `POST /api/analytics/v3/sales-funnel/grouped/history`  
  - 按类目(subject)、品牌、标签分组。

**文档**：[Analytics](https://dev.wildberries.ru/en/docs/openapi/analytics)  
**注意**：需使用带 **Analytics** 权限的 Token；数据有延迟（约 1 小时内更新）。

### 其他报表

- 销售报告：`GET /api/v1/supplier/sales`  
- 订单：`GET /api/v1/supplier/orders`  
- 库存：`GET /api/v1/supplier/stocks`  

（与「访问量」不完全同一接口，但可辅助算销量。）

---

## 三、小结

| 维度 | 来源接口 | 说明 |
|------|----------|------|
| 类目 | Content 商品列表 | `subjectName` / `subjectID`，已展示在「类目」列 |
| 访问量 | Analytics 销售漏斗 | 需单独调 analytics API，按 nmID 可关联 |
| 销量 | Analytics / 销售报告 | 同上，需统计类接口 |
| 其他 | 同上 + 报表 | 点击、加购、订单等均在 Analytics/报表 |

**拉取类别 / 全量**：  
- 商品列表接口**不按类别过滤**，分页拉取即可得到全部类目；  
- 返回条数由账号下商品总数决定（例如 6000+ 条，分多页拉完）。  
**访问量、类目等**：  
- **类目**已从当前接口取并显示；  
- **访问量**（及更细的销量、点击等）需要再接 Analytics/报表接口，并用同一批 `nmID` 做关联。
