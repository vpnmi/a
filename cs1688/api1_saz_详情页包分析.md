# api1.saz 详情页包分析

抓包来源：`c:\Users\li\Desktop\zhuabao\api1.saz`  
详情页：`https://detail.1688.com/offer/630916659711.html`  
offerId：630916659711，sellerMemberId：b2b-1651661976

---

## 一、详情页主数据在哪里

在当前抓包里，**商品主体信息（标题 subject、价格、SKU 等）不是由某一个 mtop 接口一次性返回的**。

- **012**：`GET https://detail.1688.com/offer/630916659711.html`  
  这是详情页 **HTML 文档**（约 201KB）。页面内通常会内嵌一段 JSON（例如 `window.__INIT_DATA__`、`__GLOBAL_DATA__`、`offerDetails` 等），**整份商品详情多数就在这段内嵌数据里**。要拿主数据可以：请求该 HTML → 用正则或解析取出内嵌 JSON → 再解析 JSON。

---

## 二、详情页相关的 API（按会话号）

| 会话 | 接口 | 说明 |
|------|------|------|
| **012** | GET detail.1688.com/offer/630916659711.html | **详情页 HTML**，内嵌商品主数据 |
| **020、060** | mtop.alibaba.alisite.cbu.server.**ModuleAsyncService** | 页面模块（如 wp_pc_common_topnav），返回分类/导航等 |
| **077、079、080、081、085、087、112、120、149、152** | **mtop.1688.mmga.offerdetail.service** | 详情**子服务**，按不同 serviceName 拉不同块（如 offerCertificateService 等），不是整份商品详情 |
| **082** | mtop.1688.**shop.data.get** | 店铺数据 |
| **084、121、147** | mtop.taobao.**widgetservice.getjsoncomponent** | 通用组件（领券、邀请等） |
| **090** | mtop.alibaba.wireless.live.offer.**getliveinfobyofferidwap** | 直播相关 |
| **093** | mtop.cbu.user.undertake.common.ltpp | 承接/承诺相关 |
| **100** | mtop.1688.trade.service.mtoprateservice.**querydsrratedatav2** | 店铺评分/DSR |
| **102** | mtop.taobao.widgetservice.**getjsoncomponentrequirelogin** | 需登录的组件 |
| **103** | mtop.alibaba.cbu.distribute.proxyadvice.query | 分销建议 |
| **109** | mtop.1688.new.find.factory.ic.buyer.**offer.creation.query** | 找工厂/报价相关 |
| **116** | mtop.com.alibaba.china.buy.service.favorite.**queryfavoritestatus** | 收藏状态 |
| **127、131** | mtop.com.alibaba.cbu.**distribution.shop.query** | 分销店铺查询 |
| **141** | mtop.1688.pc.plugin.**placement.decision.batchget** | 插件位决策 |
| **150** | mtop.1688.**freightinfoservice.getfreightinfowithscene** | **运费** |
| **154** | mtop.alibaba.cbu.distribute.**distributeoffertag.query** | 分销标签 |

---

## 三、结论：哪个是「详情页主 API」/ 含标题·价格·描述的返回

- **含「标题、价格、描述」的返回**：在本次抓包里**只有 012**——即 **GET detail.1688.com/offer/{offerId}.html 的 HTML 响应**。该 HTML 内嵌了商品主数据（subject、price、sku 等），需解析页面里的内嵌 JSON。
- **没有**单独一个 mtop 接口在本次抓包里返回「标题+价格+SKU+主图+描述」的完整详情；详情被拆成多块（主数据在 HTML，其余在 offerdetail 子服务、店铺、运费等）。
- **主数据**：来自 **012 的 HTML**，需解析页面里的内嵌 JSON。
- **详情子数据/补充数据**：用 **mtop.1688.mmga.offerdetail.service**，通过不同 `mmgaRequest.serviceName` 拉不同模块（如 offerCertificateService、saleRankService 等）；其中 saleRankService(081) 返回的是「店铺销量排行」列表（多条商品的 subject/price），不是当前商品的主详情。

若要写脚本：**拉详情主数据（标题、价格、描述）**可优先请求 `https://detail.1688.com/offer/{offerId}.html` 并解析内嵌 JSON；**拉运费、店铺等**再用上表里对应接口。项目内已提供 `get_detail_from_html.py` 做详情页 HTML 解析示例。

---

## 四、拼凑一览：有多少 API、各拿什么（全部打印用哪些）

从抓包可见，详情页是由 **多条 API 拼凑** 出来的，数量与用途如下。

### 4.1 主数据（一条接口即可拿全）

| 数量 | 接口 | 可拿到内容 |
|------|------|-------------|
| **1** | **GET detail.1688.com/offer/{offerId}.html** | **商品主图**、**标题**、**主价/价格区间**、**类目**、**SKU 多维度名称**（维度名 + 每维可选值）、**SKU 价格 + SKU 名称**（规格组合 → 价格）、**商品属性**、**短描述/详情描述**。以上均可从该 HTML 内嵌 JSON 一次解析，无需再请求其他接口。 |

脚本 `get_detail_from_html.py` 已从这一条 HTML 里解析并**全部打印**：主图列表、SKU 多维度名称、每条 SKU 的名称+价格。

### 4.2 补充数据（按需再请求的 mtop 等）

| 数量 | 接口 | 用途 |
|------|------|------|
| 多条 | **mtop.1688.mmga.offerdetail.service**（不同 serviceName） | 证书、销量排行等详情子块，非主图/主价/主 SKU |
| 1 | mtop.1688.**shop.data.get** | 店铺数据 |
| 1 | mtop.1688.**freightinfoservice.getfreightinfowithscene** | 运费 |
| 若干 | mtop.taobao.**widgetservice.getjsoncomponent**（及 requirelogin） | 领券、邀请等组件 |
| 1 | mtop.alibaba.wireless.live.offer.**getliveinfobyofferidwap** | 直播信息 |
| 1 | mtop.1688.trade.service.mtoprateservice.**querydsrratedatav2** | 店铺 DSR 评分 |
| 1 | mtop.com.alibaba.china.buy.service.favorite.**queryfavoritestatus** | 收藏状态 |
| 若干 | mtop.com.alibaba.cbu.**distribution.shop.query**、**distributeoffertag.query**、proxyadvice.query | 分销相关 |
| 其他 | ModuleAsyncService、ltpp、placement.decision 等 | 导航、承诺、插件位等 |

### 4.3 小结

- **主图 + SKU 价格 + SKU 名称 + SKU 多维度名称**：只用在 **1 个 API**（详情页 HTML）里解析即可，无需拼多个接口。
- **抓包里与详情相关的 API 总数**：约 **15+ 种**（按接口/用途区分），其中**主数据只来自 1 个**，其余为店铺、运费、组件、直播、DSR、收藏、分销等补充。
