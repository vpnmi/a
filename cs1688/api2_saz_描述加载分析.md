# api2.saz 描述加载分析

抓包文件：`C:\Users\li\Desktop\zhuabao\api2.saz`  
详情页：`https://detail.1688.com/offer/603250434320.html`

---

## 一、描述相关请求结论

### 1. 首屏 HTML（002）里和「描述」有关的内容

- 页面内出现 **`detailDescription`**，但对应的是**业务描述结构**，不是详情富文本：
  - `detailDescription.dataDesc`（如 payOrder30DayStr、deliveryLimit）
  - `detailDescription.exposeInfo`、`pieceWeightScale` 等
- 在本次抓包里**没有**在 002 的 HTML 中搜到：
  - `detailDescUrl` / `descUrl` / `descriptionUrl` 这类「描述页 URL」
  - 也没有单独的「详情富文本」大段 HTML/JSON

因此：**本包里的详情页首屏 HTML 没有直接带「详情描述」的 URL 或正文。**

### 2. 和「描述」有关的请求

| 会话 | 请求 | 说明 |
|------|------|------|
| **054** | GET `gm.mmstat.com/item.od.expose?…name=module-desc&offerId=603250434320` | 仅**打点曝光**（module-desc），不返回描述内容 |
| **059, 061–064, 078, 095, 098, 107, 116** | POST/GET `h5api.m.1688.com/h5/mtop.1688.mmga.offerdetail.service/1.0/` | 详情子服务，不同 **serviceName** 拉不同模块 |

### 3. mtop.1688.mmga.offerdetail.service 已出现的 serviceName

从 POST body 里解析到的有：

- `pcCustomService`
- `shopCategoryService`
- `saleRankService`
- `offerSimilarRecommendService`
- `profileReadFnService`
- `offerCertificateService`
- `offerFavoriteService`
- `offerRecommendService`

**没有**出现专门用于「详情描述正文」的 serviceName（如 `offerDescService`、`getOfferDesc` 等）。

### 4. 其他可能和描述有关的请求

- **067** GET `https://systemjs.1688.com/krump/schema/2268.html`  
  - 页面 schema/配置，不是描述正文。
- **112** GET `https://air.1688.com/kapp/1688-pc-materials/flow-assets/flow-connect.html`  
  - 物料/流程资源，不是商品详情描述接口。

---

## 二、描述是怎么加载的（推断）

在 **api2.saz** 里：

1. **没有**发现单独一个「拉取详情描述 HTML/富文本」的接口（没有 detailDescUrl、也没有返回大段描述的 mtop）。
2. 详情描述很可能属于下面两种情况之一：
   - **首屏已内嵌**：描述在 002 的 HTML 里，但放在别的字段或结构里（例如别的 key、或被前端组件名/打包名混淆），需要再对 002 做更细的关键字/结构搜索；或
   - **懒加载 / 其它请求**：描述在用户点击「详情」或滚动到详情区域时，由**另一条未出现在本包里的请求**拉取（例如别的 mtop serviceName、或其它域名下的接口），本包未包含该请求。

---

## 三、建议

1. **再抓一包**：打开同一条详情页，**点击「详情」Tab 或滚动到详情区域**，再保存一份 .saz，重点看此时新出现的：
   - 是否有新的 `mtop.1688.mmga.offerdetail.service` 且带新的 serviceName；
   - 是否有 `detailDescUrl`、`desc`、`content`、`description` 等字样的 GET/POST。
2. **在 002 里再搜**：用编辑器或脚本在 002 的响应体里搜索：
   - `content`、`detailContent`、`description`、`richText`、`html` 等 key；
   - 或直接搜 `&lt;img`、`<p>` 等标签，看描述是否已内嵌在首屏。
3. **脚本侧**：当前 `get_detail_from_html.py` 已做：
   - 从首屏取 `detailDescUrl` 再 GET 一次；
   - 从 mtop 返回里取 `detailDesc` 等字段。  
   若 1688 改用**其它 serviceName 或其它接口**专门返回描述，需要根据新抓包把该接口和参数补进脚本。

---

## 四、本包内与「描述」相关的会话汇总

- **002**：详情页 HTML（约 248KB），内含 `detailDescription` 结构，但不是详情富文本。
- **054**：module-desc 曝光打点，无描述内容。
- **059, 061–064, 078, 095, 098, 107, 116**：mtop offerdetail 各类子服务，当前未发现返回「详情描述正文」的 serviceName。

结论：**仅凭 api2.saz，无法确定「描述」是由哪一个 API 加载；需要针对「详情」区域再做一次抓包或对 002 做更细的全文搜索。**
