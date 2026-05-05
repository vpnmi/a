/**
 * 在扩展 Service Worker 内直连 Wildberries 官方 HTTPS API，用于验证：
 * - 网络/TLS 是否可达；
 * - Authorization（Bearer / ApiKey）是否被网关接受；
 * 与 Python wb_api.py 中 URL、鉴权方式对齐。
 */

const SELLER_INFO_URL = "https://common-api.wildberries.ru/api/v1/seller-info";
const CARDS_LIST_URL = "https://content-api.wildberries.ru/content/v2/get/cards/list";
const PRICES_UPLOAD_TASK_URL =
  "https://discounts-prices-api.wildberries.ru/api/v2/upload/task";

export function wbAuthHeaders(token) {
  const t = (token || "").trim();
  const auth = t.startsWith("eyJ") ? `Bearer ${t}` : `ApiKey ${t}`;
  return {
    "Content-Type": "application/json",
    Authorization: auth,
  };
}

function clip(s, n) {
  const x = String(s || "");
  return x.length <= n ? x : x.slice(0, n) + "…";
}

/**
 * @param {string} token
 * @returns {Promise<Array<{ step: string, httpStatus: number|null, reachable: boolean, okHint: string, detail: string }>>}
 */
export async function runWbDirectApiTests(token) {
  const t = (token || "").trim();
  if (!t) {
    throw new Error("未填写 WB API Token");
  }
  const h = wbAuthHeaders(t);
  const out = [];

  // 1) 拉取数据：卖家信息（任意类别 Token 均可，官方文档）
  try {
    const r = await fetch(SELLER_INFO_URL, { method: "GET", headers: h });
    const text = await r.text();
    let okHint = r.ok ? "HTTP 成功，鉴权通过" : `HTTP ${r.status}（仍表示已连上 WB 网关）`;
    if (r.ok) {
      try {
        const j = JSON.parse(text);
        const sid = j.sid != null ? String(j.sid) : "";
        const name = j.name || j.tradeMark || "";
        okHint = `成功 · sid=${sid} · ${clip(name, 80)}`;
      } catch {
        okHint = `HTTP ${r.status} · 响应非 JSON`;
      }
    }
    out.push({
      step: "① common-api · GET /api/v1/seller-info（拉取卖家信息）",
      httpStatus: r.status,
      reachable: true,
      okHint,
      detail: clip(text, 1500),
    });
  } catch (e) {
    out.push({
      step: "① common-api · GET /api/v1/seller-info",
      httpStatus: null,
      reachable: false,
      okHint: `请求失败：${e?.message || e}`,
      detail: "",
    });
  }

  // 2) 拉取数据：商品卡列表（POST，需 Content 等权限；403 仅表示权限类别不足，直连仍成立）
  try {
    const body = JSON.stringify({
      settings: {
        cursor: { limit: 1 },
        filter: {},
        sort: { ascending: false },
      },
    });
    const r = await fetch(CARDS_LIST_URL, { method: "POST", headers: h, body });
    const text = await r.text();
    let okHint;
    if (r.ok) {
      okHint = "成功 · 可拉取商品卡列表（Content 类权限足够）";
    } else if (r.status === 401) {
      okHint = "401 · Token 无效或过期";
    } else if (r.status === 403) {
      okHint =
        "403 · 已连上 content-api；常见为 Token 类别不含列表所需权限（官方文档称部分场景需 Promotion 等）";
    } else {
      okHint = `HTTP ${r.status} · 已连上 content-api`;
    }
    out.push({
      step: "② content-api · POST /content/v2/get/cards/list（拉取商品列表·最小页）",
      httpStatus: r.status,
      reachable: true,
      okHint,
      detail: clip(text, 1500),
    });
  } catch (e) {
    out.push({
      step: "② content-api · POST /content/v2/get/cards/list",
      httpStatus: null,
      reachable: false,
      okHint: `请求失败：${e?.message || e}`,
      detail: "",
    });
  }

  // 3) 发布相关通路：价折网关 POST /api/v2/upload/task（故意提交空 data，不向 WB 写入有效改价）
  try {
    const body = JSON.stringify({ data: [] });
    const r = await fetch(PRICES_UPLOAD_TASK_URL, { method: "POST", headers: h, body });
    const text = await r.text();
    let okHint;
    if (r.status === 400) {
      okHint =
        "400 · 已连上 discounts-prices-api；空列表被网关拒绝属预期（未执行真实改价）";
    } else if (r.ok) {
      try {
        const j = JSON.parse(text);
        if (j && j.error === true) {
          okHint = `HTTP ${r.status} · 网关返回业务 error（仍表示直连价折 API 成功）`;
        } else {
          okHint = `HTTP ${r.status} · 响应见详情`;
        }
      } catch {
        okHint = `HTTP ${r.status} · 已连上价折网关`;
      }
    } else if (r.status === 401) {
      okHint = "401 · Token 无效或无权访问价折 API";
    } else if (r.status === 403) {
      okHint = "403 · 已连上网关；Token 可能缺少 Prices and Discounts 权限";
    } else {
      okHint = `HTTP ${r.status} · 已发起价折 upload/task 请求`;
    }
    out.push({
      step: "③ discounts-prices-api · POST /api/v2/upload/task（发布价折通路·空 data 探测）",
      httpStatus: r.status,
      reachable: true,
      okHint,
      detail: clip(text, 1500),
    });
  } catch (e) {
    out.push({
      step: "③ discounts-prices-api · POST /api/v2/upload/task",
      httpStatus: null,
      reachable: false,
      okHint: `请求失败：${e?.message || e}`,
      detail: "",
    });
  }

  return out;
}
