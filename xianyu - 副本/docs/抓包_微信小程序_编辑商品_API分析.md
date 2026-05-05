# 抓包分析：微信小程序闲鱼「编辑商品」流程（99.saz）

## 来源

- 抓包文件：`99.saz`（微信小程序内编辑闲鱼商品发布）
- 域名：**acs.m.goofish.com**，appKey **12574478**（微信端）

## 与编辑/发布相关的 mtop 接口

| 序号 | 接口名 | 方法 | 用途 |
|------|--------|------|------|
| 11/64 | **mtop.idle.wx.idleitem.editdetail** | POST | 获取编辑页数据（入参 itemId） |
| 102 | **mtop.idle.wx.idleitem.edit** | POST | 提交编辑（完整表单） |
| 7/61/107/164 | mtop.taobao.idle.wx.output | POST | 资源输出（如 resourceId） |
| 19/75-83 | mtop.idle.wx.idleitem.badwords.prepubcheck | POST | 发布前敏感词检查 |
| 13/59/66/94 | mtop.idle.wx.kgraph.property.recommend | POST | 属性推荐 |

## 1. 获取编辑页数据：editdetail

- **URL**：`https://acs.m.goofish.com/h5/mtop.idle.wx.idleitem.editdetail/1.0/2.0/?jsv=2.4.12&appKey=12574478&t=...&sign=...&api=mtop.idle.wx.idleitem.editdetail&...`
- **Body (data)**：
```json
{
  "utdid": "zkE1IkHXQn0CAXJcbrh5DOmR",
  "platform": "windows",
  "miniAppVersion": "9.9.9",
  "itemId": "1029322225628"
}
```
- **响应**：返回该商品的完整可编辑数据（类目、地址、图片、标题、描述、价格、运费等），用于填充编辑页或作为 edit 提交的基底。

## 2. 提交编辑：idle.wx.idleitem.edit

- **URL**：`https://acs.m.goofish.com/h5/mtop.idle.wx.idleitem.edit/1.0/2.0/?jsv=2.4.12&appKey=12574478&t=...&sign=...&api=mtop.idle.wx.idleitem.edit&...`
- **Body (data)**：完整表单，主要字段包括：
  - **itemId**：商品 ID
  - **imageInfoDOList**：图片列表（url, major, widthSize, heightSize, type, extraInfo）
  - **itemTextDTO**：title, desc, titleDescSeparate, descPath
  - **itemPriceDTO**：priceInCent, origPriceInCent
  - **itemAddrDTO**：area, city, divisionId, gps, poiId, poiName, prov
  - **itemCatDTO**：catId, catName, tbCatId, channelCatId
  - **itemLabelExtList**：品牌/成色等标签
  - **itemPostFeeDTO**：canFreeShipping, supportFreight, onlyTakeSelf 等
  - **quantity**：库存
  - **stuffStatus**：成色等
  - **properties**：规格属性
  - **itemStatus**：商品状态（抓包中为 null；可选 1=上架/在售、0=下架，提交时可按「提交后状态」写入，维持现状则不改）
  - 以及 utdid, platform, miniAppVersion 等公共字段

## 在项目中的用法（与「留言」一致）

- 留言接口原为微信端（acs + 12574478），在网页 IM 里直接调会报 **FAIL_SYS_UNAUTHORIZED_ENTRANCE**。
- 改为 **h5api.m.goofish.com + appKey 34839810** 后在 IM 页同源 fetch 即可正常使用。
- 编辑接口同样可做成「网页端入口」：
  - 在 `xianyu_browser_helpers` 中增加：
    - `build_idle_wx_editdetail_request(cookie_dict, item_id)` → (url, body_str)
    - `build_idle_wx_edit_request(cookie_dict, data_obj)` → (url, body_str)
  - 使用 **h5api + 34839810**，在 IM 页面内 `fetch(..., credentials: 'include')` 调用，避免 Session 过期与入口未授权。
- 项目已有 **test_publish_item.py --edit** 用微信 Cookie 调 `mtop.idle.wx.idleitem.edit`；若要在主程序里「编辑商品」，可复用上述 build_* 在页面内发请求，再对接现有发布/编辑表单或一键编辑流程。

## 小结

| 接口 | 用途 | 入参要点 |
|------|------|----------|
| idle.wx.idleitem.editdetail | 拉编辑页数据 | itemId |
| idle.wx.idleitem.edit | 提交编辑 | 完整 data 对象（见上） |

按与留言相同方式接入：**h5api + 34839810 + 页面内 fetch** 即可在项目中复用这套编辑 API。
