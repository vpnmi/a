import { fetchBasketCardJson } from "./lib/wb_card_fetch.js";
import { apiPostJson } from "./lib/api.js";
import { runWbDirectApiTests } from "./lib/wb_direct_test.js";

chrome.runtime.onInstalled.addListener(() => {
  console.log("[wb-chajian] installed");
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type === "PROXY_FETCH") {
    (async () => {
      try {
        const r = await fetch(msg.url, {
          method: msg.method || "GET",
          headers: msg.headers || {},
          body: msg.body,
        });
        const text = await r.text();
        const headers = {};
        r.headers.forEach((value, key) => {
          headers[key] = value;
        });
        sendResponse({
          status: r.status,
          statusText: r.statusText,
          headers,
          body: text,
        });
      } catch (e) {
        sendResponse({ error: String(e && e.message ? e.message : e) });
      }
    })();
    return true;
  }
  if (msg?.type === "WB_DIRECT_API_TEST") {
    (async () => {
      try {
        const rows = await runWbDirectApiTests(msg.token);
        sendResponse({ ok: true, rows });
      } catch (e) {
        sendResponse({ ok: false, error: String(e && e.message ? e.message : e) });
      }
    })();
    return true;
  }
  if (msg?.type === "COLLECT_NM") {
    const nm = parseInt(String(msg.nmId || ""), 10);
    (async () => {
      try {
        if (!Number.isFinite(nm) || nm <= 0) {
          sendResponse({ ok: false, error: "nm_id 无效" });
          return;
        }
        const { card } = await fetchBasketCardJson(nm);
        const res = await apiPostJson("/api/chajian/collect-card", {
          nm_id: nm,
          card_json: card,
          collect_entry_type: "chajian",
          collect_entry_value: String(nm),
        });
        sendResponse({
          ok: Boolean(res.ok && res.data && res.data.ok),
          status: res.status,
          data: res.data,
        });
      } catch (e) {
        sendResponse({ ok: false, error: String(e && e.message ? e.message : e) });
      }
    })();
    return true;
  }
  if (msg?.type === "PUBLISH") {
    (async () => {
      try {
        const body = {
          nm_ids: msg.nm_ids || [],
          seller_sid: (msg.seller_sid || "").trim(),
          upload_media: msg.upload_media !== false,
          push_to_wb: msg.push_to_wb !== false,
        };
        if (msg.warehouse_id != null && String(msg.warehouse_id).trim() !== "") {
          body.warehouse_id = msg.warehouse_id;
        }
        if (msg.warehouse_name != null) body.warehouse_name = msg.warehouse_name;
        if (msg.pending_stock_amount != null) body.pending_stock_amount = msg.pending_stock_amount;
        const res = await apiPostJson("/api/collected-products/publish", body);
        sendResponse({
          ok: Boolean(res.ok && res.data && res.data.ok),
          status: res.status,
          data: res.data,
        });
      } catch (e) {
        sendResponse({ ok: false, error: String(e && e.message ? e.message : e) });
      }
    })();
    return true;
  }
  return false;
});
