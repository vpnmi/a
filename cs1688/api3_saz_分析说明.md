# api3.saz 抓包分析说明

## 结论摘要

- **005**：详情页 HTML（与 api1/api2 的 002 类似），是**同一会话内点击「详情」Tab 后的主文档**，体积较大，内含 `detailDescription` 结构。
- **描述来源**：首屏 HTML 中 **`detailDescription.offerDetail.detailUrl`**（如 `https://itemcdn.tmall.com/1688offer/icoss...`）为详情描述的 CDN 地址；页面未内嵌详情富文本时，前端会按此 URL 拉取描述内容。
- **商品属性**：同一结构下 **`detailDescription.offerDetail.featureAttributes`** 为数组，每项含 `name`、`value`（或 `values`），可直接用作「商品属性」。
- **mtop**：api3 中出现的 offerdetail 相关 mtop 为收藏、物流、保障、推荐等，**没有**单独返回详情描述正文的接口。

## 已接入 get_detail_from_html.py

1. **detailUrl**  
   - 从大 JSON 的 `result.data.detailDescription.offerDetail.detailUrl` 或 `data.detailDescription.offerDetail.detailUrl` 读取。  
   - 正则兜底：匹配 `"detailUrl":"https://itemcdn.tmall.com/..."`。  
   - 若未解析到详情描述正文，会在「7. 商品描述」中输出该 CDN 地址。  
   - **网络模式**下会尝试 GET 该 URL，若返回 HTML/JSON 则解析为描述正文并提取描述中的图片 URL。

2. **featureAttributes**  
   - 从 `offerDetail.featureAttributes` 解析 `name`/`value`（或 `values[0]`），合并到「6. 商品属性」，按属性名去重。

## 请求一览（api3 中与详情相关的部分）

| 序号 | 类型 | 说明 |
|------|------|------|
| 001  | 埋点 | 点击详情 Tab（gm.mmstat） |
| 005  | HTML | 详情页主文档，含 detailDescription.offerDetail.detailUrl / featureAttributes |
| 024  | 静态 | od-product-description 等前端组件 JS |
| 053/066/093/102/115/117/120/122/188/192 | mtop | 订阅、店铺、收藏、物流、卖点、保障、推荐等，无描述正文 |

## 使用建议

- 本地 HTML：若该 HTML 来自「已打开详情 Tab」的页面，可直接解析出 **detailUrl** 与 **featureAttributes**。  
- 网络模式：脚本会先尝试已有的 detailDescUrl；若无则使用 **detailUrl** 请求描述 CDN，成功则得到详情描述与描述图。
