# 1688 搜索 API 说明（来自 so1.saz 抓包）

采集流程：**搜索得到商品 ID 列表 → 再根据 ID 做详情采集**。本文记录搜索阶段用到的请求与解析方式。

---

## 1. 搜索页请求（拿 pageId，必须带 Cookie）

- **方法**: GET  
- **URL**: `https://s.1688.com/selloffer/offer_search.htm`
- **Query**:
  - `keywords`：关键词，**GBK 编码**（如 沙发 → `%C9%B3%B7%A2`）
  - `spm`：固定 `a26352.13672862.searchbox.0` 即可

**示例**:
```
GET https://s.1688.com/selloffer/offer_search.htm?keywords=%C9%B3%B7%A2&spm=a26352.13672862.searchbox.0
```

- **请求头**: 需带 1688 登录 **Cookie**（如 `cookie2`, `_tb_token_`, `unb`, `sgcookie`, `cna` 等）。
- **响应**: HTML。页面脚本里会写入：
  - `window.data.pageId` 或 `window.data.pageMessage.pageId`：**必须解析出来**，供下面「列表接口」使用。
  - 部分版本会在 `window.data.abResultData` / `window.data.offerresultData` 里带首屏数据（含 `offerList`），若有也可直接解析出商品 ID。

**解析 pageId**：在 HTML 里用正则匹配，例如：
- `window\.data\.pageId\s*=\s*["']([^"']+)["']`
- 或 `window\.data\.pageMessage\.pageId\s*=\s*["']([^"']+)["']`
- 或从 `window.data.pageMessage = {"pageId":"xxx",...}` 里取 `pageId`。

---

## 2. 搜索列表接口（getOfferList，拿商品 ID 列表）

- **方法**: GET（JSONP）
- **URL**: `https://h5api.m.1688.com/h5/mtop.relationrecommend.wirelessrecommend.recommend/2.0/`
- **Query 参数**（需与抓包一致）:

| 参数 | 说明 |
|------|------|
| jsv | 2.7.4 |
| appKey | 12574478 |
| t | 当前时间戳（毫秒） |
| sign | 签名（见下） |
| api | mtop.relationrecommend.WirelessRecommend.recommend |
| v | 2.0 |
| type | jsonp |
| dataType | jsonp |
| callback | 随机回调名，如 mtopjsonp2 |
| data | **JSON 字符串**，需 URL 编码。内容为：`{"appId":32517,"params":"<params_json>"}` |

**data.params**（params 为 JSON 再字符串化后放入 data.params）:

```json
{
  "beginPage": 1,
  "pageSize": 60,
  "method": "getOfferList",
  "pageId": "<从步骤1解析的 pageId>",
  "verticalProductFlag": "pcmarket",
  "searchScene": "pcOfferSearch",
  "charset": "GBK",
  "spm": "a26352.13672862.searchbox.0",
  "keywords": "<GBK 编码后的关键字，如 %C9%B3%B7%A2>"
}
```

- **请求头**:  
  - 必须带 1688 **Cookie**（与搜索页同域/同账号），含 `_m_h5_tk`、`_m_h5_tk_enc` 等（sign 一般依赖 `_m_h5_tk`）。  
  - `Referer: https://s.1688.com/`

**签名 sign**（阿里系常见规则，需与当前 1688 一致）：  
- 从 Cookie 取 `_m_h5_tk`，按 `_` 拆成 `[token, 时间戳]`。  
- 常见算法：`md5(token + "&" + t + "&" + appKey + "&" + data)`，其中 `data` 为请求里 **data 参数原始值**（未编码）。  
- 若抓包看到 sign 与上述不符，以抓包为准。

**响应**: JSONP，形如 `mtopjsonp2({...})`。  
- 解析 JSON 后，在返回的 `data` 里找 **offerList**（或类似路径，以实际响应为准）。  
- 列表中每项应有 **offerId**（商品 ID），收集起来即可供「详情采集」用。

---

## 3. 采集流程小结

1. **请求搜索页**  
   `GET https://s.1688.com/selloffer/offer_search.htm?keywords=<GBK>&spm=a26352.13672862.searchbox.0`  
   → 从 HTML 中解析出 **pageId**（及可选首屏 offerList）。

2. **请求列表接口**  
   `GET https://h5api.m.1688.com/h5/mtop.relationrecommend.wirelessrecommend.recommend/2.0/?...&data=...`  
   → 其中 `data` 里 params 含 `pageId`、`keywords`、`beginPage`、`pageSize` 等。  
   → 解析 JSONP 得到 **offerList**，提取每条的 **offerId**。

3. **详情采集**  
   对每个 offerId 请求 1688 详情页或详情 API（如 `https://detail.1688.com/offer/<offerId>.html`），再配合现有详情采集逻辑（如油猴脚本/详情接口）。

---

## 4. 注意事项

- **Cookie**：两处请求都需已登录 1688 的 Cookie；可用项目内 1688 采集页的持久化 Cookie（.browser_data/1688_storage）。
- **关键字编码**：keywords 使用 **GBK** 编码后再 URL 编码（如 沙发 → %C9%B3%B7%A2）。
- **分页**：列表接口里 `beginPage` 从 1 开始，每页 `pageSize` 最大 60；多页则多次请求改 `beginPage`，`pageId` 和 `keywords` 保持不变。
- **sign 与 token**：若 1688 更新签名或 token 规则，需重新抓包对比 so1.saz 里的 052 会话（getOfferList）确认。

抓包来源：`c:\Users\li\Desktop\zhuabao\so1.saz`（Fiddler），搜索关键词「沙发」，对应会话 016（搜索页）、052（getOfferList）。
