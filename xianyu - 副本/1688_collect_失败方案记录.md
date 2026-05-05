# 1688 采集失败方案记录

## 一、自建请求 mtop 拿详情（已失败）

- **做法**：用 Cookie `_m_h5_tk` 算 sign，请求 `mtop.1688.mmga.offerdetail.service`（POST/GET）。
- **结果**：返回 `FAIL_SYS_ILLEGAL_ACCESS`，视为非法请求。
- **结论**：不再用自建请求该接口取详情。

---

## 二、仅拦截 offerdetail 且只对「含 offerResult/consignInfo」收尾（已失败）

- **做法**：只拦 `offerdetail.service`，仅当响应含 offerResult/consignInfo 时收尾展示。
- **结果**：详情页实际拦到的多为 invalid param、hasAttentionNew、推荐列表、发货时效等，拿不到带完整商品主数据的响应。
- **结论**：不依赖「某一条 mtop 返回完整详情」的逻辑。

---

## 三、拦截后把 invalid param 等也当「已拦截结果」展示（逻辑回流，已禁止）

- **做法**：把无效参数等响应也当成功结果展示。
- **结果**：用户指出逻辑回流。
- **结论**：禁止。

---

## 四、81 抓包分析结论（C:\Users\li\Desktop\zhuabao\81_saz_extract）

- **结论**：**商品主数据（标题、主图、详情描述链接等）来自页面直出，不是 mtop 接口。**

### 4.1 mtop 接口在抓包中的表现

- 抓包中 **mtop.1688.mmga.offerdetail.service** 被多次调用，对应请求/响应例如：
  - 434/444/453：invalid param、hasAttentionNew、数值 8001
  - 457：offerPCSellPointQueryService（榜单/运营位）
  - 458：kjProtectAttrService
  - **459**：**offerPCConsignInfoService**（代发/铺货建议，非当前商品主详情）
  - 461：pcOfferCertificateService
  - 466：发货时效（deliveryLimitTimeModel，含 offerId）
  - 523：offerRecommendService（推荐商品列表）
  - 525：profileReadFnService
- **没有任何一条 mtop 响应** 带有「当前商品标题 + 主图 + 价格 + SKU」的 **offerResult/consignInfo** 主详情结构。

### 4.2 主数据在哪个请求里

| 抓包序号 | 请求 | 说明 |
|---------|------|------|
| **326** | GET **m.1688.com**/offer/734862781161.html | 返回 HTML，含 `<title>` 商品标题、**window.__INIT_DATA**（offerImgList、offerId 等组件数据）。 |
| **342** | GET **detail.1688.com**/offer/734862781161.html?…&**forcePC=**… | 返回 HTML 内嵌脚本中的 **window.context**，结构为 `window.context.result.data`，包含：**gallery**（mainImage、offerImgList）、**description**（detailUrl 等）、productPackInfo、screen 等。 |

- 用户访问 **detail.1688.com** 详情页时，当前文档即 342 这类响应；**完整商品主数据（标题、主图、详情描述链接等）来自页面内的 window.context 与 document.title / __INIT_DATA**，不是来自 h5api 的 mtop 接口。

### 4.3 脚本应采用的方案

- 在 **detail.1688.com** 详情页，**load 完成后从页面内嵌数据提取主数据**：
  - 从 **window.context.result.data** 取 gallery（mainImage、offerImgList）、description（detailUrl）等；
  - 从 **document.title** 或 __INIT_DATA 取标题；
  - 从 location 或 context 取 offerId。
- 将上述提取结果组装成「当前商品完整信息」（与 offerResult/consignInfo 格式兼容），供复制或导入「浏览器采集」使用。
- 可保留现有接口拦截作为补充，但**主数据以页面内嵌为准**。

---

## 五、99 抓包分析结论（C:\Users\li\Desktop\zhuabao\99_saz_extract）

- **场景**：detail.1688.com/offer/**890138618973**.html（鞋子女新款大码运动鞋…）。
- **结论**：**SKU 与详情相关数据在 99 包里有两条来源。**

### 5.1 主文档（008）：window.context 里含 SKU 与主数据

| 抓包序号 | 请求 | 说明 |
|---------|------|------|
| **008** | GET **detail.1688.com**/offer/890138618973.html | 主文档。HTML 内嵌 **window.context**，`window.context.result.data` 包含：**gallery**（mainImage、offerImgList）、**description**（detailUrl）、**productPackInfo**。其中 **productPackInfo.fields.pieceWeightScale.pieceWeightScaleInfo** 为数组，每项含 **skuId、sku1、sku2**（规格/尺码）、weight、length、width、height、volume 等，即**页面直出里已有 SKU 维度数据**（尺码/规格+件重尺）。 |

- 标题在 `<title>` 中；主图、详情链接、以及「件重尺」维度的 SKU 信息（skuId、sku1、sku2）均在 **008 的 window.context** 里，与 81 结论一致：主数据+部分 SKU 来自页面直出。

### 5.2 SKU 专用接口（181）：mtop.1688.wosc.queryOfferSkuSelectorModel

| 抓包序号 | 请求 | 说明 |
|---------|------|------|
| **181** | GET **h5api.m.1688.com**/h5/**mtop.1688.wosc.queryOfferSkuSelectorModel**/1.0/?…&data={"offerId":"890138618973","useCase":"1688detail","bizScene":"pcod",…} | 详情页打开 SKU 面板（如代发/铺货）时单独请求的 **SKU 选择器模型** 接口，返回 Content-Type: application/json。 |

- 该接口用于「SKU 选择器/规格面板」所需数据（如 skuMap、规格层级、价格档位等），与 offerdetail 不同。若需**完整 SKU 表（规格+价格）**，可优先在脚本中**拦截并解析此接口响应**；页面直出（008）里已有的是**件重尺**维度的 SKU 列表（pieceWeightScaleInfo），不是完整 skuMap。

### 5.3 脚本可补充的提取与拦截

- **从 window.context 补充提取**：在现有 extractDetailFromPage 中，增加对 **window.context.result.data.productPackInfo.fields.pieceWeightScale.pieceWeightScaleInfo** 的读取，得到 skuId、sku1、sku2、weight 等，写入 offerResult 或单独字段，供「浏览器采集」使用。
- **可选：拦截 mtop.1688.wosc.queryOfferSkuSelectorModel**：若需完整 SKU 选择器数据（规格+价格），在详情页拦截该接口，将响应一并收集或单独展示；该接口在用户打开 SKU/代发面板时会触发。

---

## 六、抓包 SKU 数据路径结论（81/99 续析）

### 6.1 颜色、尺码等 SKU 在何处

- **window.context 直出**：**没有**「颜色+尺码+价格」的完整 skuMap。仅部分商品在 `result.data.productPackInfo.fields.pieceWeightScale.pieceWeightScaleInfo` 下有**件重尺**维度（sku1、sku2、skuId、weight 等），无单价。
- **完整 SKU（规格+价格）**：仅在接口 **mtop.1688.wosc.queryOfferSkuSelectorModel** 的响应里。

### 6.2 81 抓包 484：queryOfferSkuSelectorModel 响应结构

| 项目 | 说明 |
|------|------|
| 请求 | GET h5api.m.1688.com/h5/mtop.1688.wosc.queryOfferSkuSelectorModel/1.0/?…&data={"offerId":"734862781161",…} |
| 响应体格式 | **JSONP**：`mtopjsonp1({"api":"mtop.1688.wosc.queryofferskuselectormodel","data":{…},"ret":[…],"v":"1.0"})`，非纯 JSON，需去掉 callback 再解析。 |
| 数据路径 | `data.skuSelectorBizModel` 下含： |

- **originalSkuInfoMap**（对象）：key = 规格字符串（如 `"7007白色>44"`，HTML 实体为 `&gt;`），value = `{ canBookCount, discountPrice, multiPrice, price, promotionSku, saleCount, skuId, specAttrs, specId }`。
- **skuInfoMap**：与 originalSkuInfoMap 结构一致。
- **skuProps** / **skuSelectorModel.skuPropsList**：规格层级数组，如 `[ { "fid":"3216", "prop":"颜色", "value":[ { "name":"7007白色", "imageUrl":"…" }, … ] }, { "fid":"450", "prop":"尺码", "value":[ { "name":"39" }, … ] } ]`。
- **skuSelectorModel.skuMap**：数组，每项与 originalSkuInfoMap 的 value 同构（skuId、specAttrs、price、discountPrice 等）。

### 6.3 脚本需做的两点

1. **解析 JSONP**：拦截到的响应若为 `mtopjsonp\d+( {...} )` 形式，先剥掉 callback 再 `JSON.parse`，否则该接口不会被收入列表。
2. **合并 SKU 到首条**：识别到 queryOfferSkuSelectorModel 且已有页面直出首条时，将 `originalSkuInfoMap` 或 `skuMap`、`skuProps` 写入首条 `offerResult`（如 `offerResult.originalSkuInfoMap`、`offerResult.skuProps`），便于复制/导入时带完整规格与价格。

---

## 七、自建请求 queryOfferSkuSelectorModel 拿 SKU（已失败）

- **做法**：详情页 load 后用 getTokenOrWait 取 Cookie `_m_h5_tk`，按与抓包一致的参数（offerId、useCase、bizScene、urlParam）和 sign 算法，主动 GET 请求 `mtop.1688.wosc.queryOfferSkuSelectorModel`。
- **结果**：服务端返回 `ret: ["FAIL_SYS_ILLEGAL_ACCESS::非法请求"]`，`data: {}`，与「一、自建请求 mtop 拿详情」一致，验签不通过。
- **结论**：**不能依赖自建请求该接口取 SKU**。SKU 只能依赖：拦截页面发出的同接口响应（XHR/fetch/JSONP 劫持），或从页面已加载数据（如 window 上缓存的 skuSelectorBizModel）读取。
