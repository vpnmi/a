# WB 采集 vs 发布 API 对照

面向 **`POST /content/v2/cards/upload`**（及同类创建/更新卡片接口）常见必填项，说明当前采集是否覆盖、缺口在哪。

## 采集原则（按你的要求）

- **要采**：Wildberries **商品本身 / 目录站**上能拿到的属性——`v4/detail`、`商详 HTML 特征表`、`charcs` 类目模板、品牌、类目、尺寸价格、描述成分等，凡对映射 **`characteristics` / description / dimensions** 有帮助的，尽量入库。
- **不采**：**你们内部字段**——例如**自编号 vendorCode**、**自建分类**、内部备注、自有 ERP 标签等；这些不由本工具从 WB 拉取，发布时在你们系统里填即可。

---

## 一、发布侧常见必填（官方流程摘要）

1. **subjectID**（类目/предмет）— 必传。  
2. **title、description** — 标题与描述。  
3. **brand**（品牌名）— 与平台品牌库一致。  
4. **vendorCode** — 卖家侧货号，**平台 catalog 无此字段**，需自填或生成。  
5. **dimensions** — 销售规格数组（如 `techSize` / `wbSize`、价格 `price`、SKU 维度等，以当前 API 文档为准）。  
6. **characteristics** — 类目属性：`[{ "id": charcID, "value": ... }, ...]`，**必须与该类目模板一致**；模板来自 **`GET /content/v2/object/charcs/{subjectId}`**。  
7. **媒体** — 一般需先 **`POST /content/v3/media/file`**（或文档中的媒体接口）上传，再在卡片里引用返回的 media id；**不能**直接把 wildberries.ru 上的外链当最终发布图（需走卖家媒体上传）。

---

## 二、当前入库字段（`wb_collected_products`）

| 发布相关项 | 表字段 / 来源 | 说明 |
|------------|----------------|------|
| subjectID | `subject_id`, `subject_parent_id`, `entity` | v4/detail ✅ |
| 标题 | `title`（`name`） | ✅ |
| 描述 | `description` | v4 的 `description` 或 `compositions` 拼成文本；常仍偏短或空 |
| 成分/组成 | `compositions_json` | v4 `compositions` 原文 JSON |
| 品牌 | `brand`, `brand_id` | ✅ |
| 价格 | `price_basic`, `price_product`（戈比） | ✅ |
| 规格/尺寸结构 | `sizes_json` | v4 `sizes[]`，便于对照 dimensions |
| 图 URL | `main_image`, `images_json` | 按 basket 规则拼接，**供参考**；发布需重新上传媒体 |
| 类目特征模板 | **`charcs_schema_json`** | **已配置 Content API Token 时**，保存 `GET .../object/charcs/{subjectId}` 的响应，用于知道必填 charcID/名称/类型 |
| 目录摘录 | **`catalog_attrs_json`** | v4 中 `options`、`colors`、`description`、`contents`、`ingredients` 等摘录，辅助映射到 `characteristics` |
| **商详「Характеристики」类表格** | **`product_specs_kv_json`** | 每次 `v4` 入库后，由 **`…/info/ru/card.json`** HTTP 拉取并解析 `options` / `grouped_options` 等为键值 JSON（与页面特征表语义一致） |
| **卡片建立 / 更新时间（UTC）** | **`card_create_date_utc`**, **`card_update_date_utc`** | 同上 **`card.json`** 顶层 `create_date`、`update_date`（ISO8601，入库为 UTC 无时区 `datetime(6)`）；`create_date` 可作首发参考，`update_date` 为数据最近更新 |
| 全量 | `raw_json` | 完整 v4，可自行再解析 |
| 货号 | — | **不采**，发布时自填 |
| 媒体 ID | — | **不采**，需走卖家上传接口 |
| 评价/评分等 | — | 非发布必填，当前不采 |

控制台写入后会打印：`发布辅助: 描述=有/无 charcs模板=有/无`。  
商详参数队列跑完后会打印：`[WB 商详参数] 已写入 nm_id=… 共 N 条 WB 侧属性`（或 DOM 未解析到键值）。

---

## 三、与商详页「Характеристики」块的关系

页面上 **发质类型、功效、保质期、体积文案** 等多半对应 **`characteristics` 里若干 charcID**。  
当前逻辑：

- **模板**：`charcs_schema_json` 告诉你 **要填哪些 ID、是否必填**。  
- **取值**：优先从 **`description` / `compositions_json` / `catalog_attrs_json` / `raw_json`** 里找；**不能保证**与页面每一项一一自动对齐，缺项需 **人工对照 charcs** 或 **再采详情 HTML / 其它公开接口**（若允许）。

---

## 四、你需要配置什么

- **`wb_config.json` 的 `api_token`**：需具备 **Content** 类目权限，才能拉到 `charcs`；否则 `charcs_schema_json` 为空，仅依赖 `raw_json` 自建映射。  
- **数据库**：首次保存会自动 `ALTER` 增加 `description`、`compositions_json`、`charcs_schema_json`、`catalog_attrs_json`、`product_specs_kv_json`、`card_create_date_utc`、`card_update_date_utc` 等。

---

## 五、代码入口

- 拉 charcs：`wb_api.get_subject_charcs(token, subject_id)`  
- 写入：`wb_db.save_product(...)`（内部会调 charcs 并写入新列）

更多卖家接口以 [WB OpenAPI — Work with products](https://dev.wildberries.ru/en/docs/openapi/work-with-products) 为准。
