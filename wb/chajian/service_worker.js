import { fetchBasketCardJson } from "./lib/wb_card_fetch.js";
import { apiPostJson } from "./lib/api.js";
import { runWbDirectApiTests } from "./lib/wb_direct_test.js";
import {
  enqueueTask,
  enqueueNmListTask,
  getQueueAndLog,
  clearQueued,
  setPaused,
  clearLog,
  startWorkerIfNeeded,
} from "./lib/wb_collect_runtime.js";

chrome.runtime.onInstalled.addListener(() => {
  console.log("[wb-chajian] installed");
  installSeerfarHeaderRule();
});

// 启动期也注册一次（防扩展刷新但 onInstalled 没触发的情况）
installSeerfarHeaderRule();

/**
 * declarativeNetRequest 动态规则：扩展往 seerfar.cn 发请求时，强制改写
 * Origin / Referer 为官网值。否则浏览器会自动塞 chrome-extension://<id>，
 * 触发 seerfar 服务端 403。
 */
function installSeerfarHeaderRule() {
  const RULE_ID = 1001;
  try {
    chrome.declarativeNetRequest.updateDynamicRules(
      {
        removeRuleIds: [RULE_ID],
        addRules: [
          {
            id: RULE_ID,
            priority: 1,
            action: {
              type: "modifyHeaders",
              requestHeaders: [
                { header: "Origin", operation: "set", value: "https://seerfar.cn" },
                {
                  header: "Referer",
                  operation: "set",
                  value: "https://www.seerfar.cn/admin/sign-in.html",
                },
              ],
            },
            condition: {
              requestDomains: ["seerfar.cn"],
              resourceTypes: ["xmlhttprequest"],
            },
          },
        ],
      },
      () => {
        const le = chrome.runtime.lastError;
        if (le) console.warn("[wb-chajian] DNR rule failed:", le.message);
        else console.log("[wb-chajian] DNR rule installed: rewrite seerfar.cn Origin/Referer");
      }
    );
  } catch (e) {
    console.warn("[wb-chajian] declarativeNetRequest 不可用:", e && e.message);
  }
}

// 用 alarm 周期性唤醒 service worker，防止它因空闲被卸载导致 worker 循环中断；
// 注意：alarm 触发会让 SW 启动；启动时 wb_collect_runtime 模块加载，但不会自动启 worker —
// 由调用方（enqueue / start / resume）触发。这里仅起 keep-alive 作用。
try {
  chrome.alarms.create("wb-collect-tick", { periodInMinutes: 0.5 });
} catch (e) {
  /* 忽略 */
}
chrome.alarms.onAlarm.addListener((a) => {
  if (a && a.name === "wb-collect-tick") {
    // 检查队列里是否还有 queued/running 任务，有则确保 worker 在跑
    chrome.storage.local.get(["wbCollect"]).then((obj) => {
      const s = obj && obj.wbCollect;
      if (!s || s.paused) return;
      if (!Array.isArray(s.queue)) return;
      const has = s.queue.some((t) => t.status === "queued" || t.status === "running");
      if (has) startWorkerIfNeeded();
    });
  }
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
  if (msg?.type === "COLLECT_QUEUE_ENQUEUE") {
    (async () => {
      try {
        const r = await enqueueTask({
          keyword: msg.keyword || "",
          page_url: msg.page_url || "",
          max_pages: msg.max_pages || 2,
        });
        sendResponse(r);
      } catch (e) {
        sendResponse({ ok: false, error: String(e && e.message ? e.message : e) });
      }
    })();
    return true;
  }
  if (msg?.type === "COLLECT_QUEUE_ENQUEUE_NM") {
    (async () => {
      try {
        const r = await enqueueNmListTask({
          nm_ids: msg.nm_ids || [],
          label: msg.label || "",
        });
        sendResponse(r);
      } catch (e) {
        sendResponse({ ok: false, error: String(e && e.message ? e.message : e) });
      }
    })();
    return true;
  }
  if (msg?.type === "COLLECT_QUEUE_STATE") {
    (async () => {
      try {
        const r = await getQueueAndLog(msg.since || 0);
        sendResponse({ ok: true, ...r });
      } catch (e) {
        sendResponse({ ok: false, error: String(e && e.message ? e.message : e) });
      }
    })();
    return true;
  }
  if (msg?.type === "COLLECT_QUEUE_PAUSE") {
    (async () => {
      sendResponse(await setPaused(true));
    })();
    return true;
  }
  if (msg?.type === "COLLECT_QUEUE_RESUME") {
    (async () => {
      sendResponse(await setPaused(false));
    })();
    return true;
  }
  if (msg?.type === "COLLECT_QUEUE_CLEAR") {
    (async () => {
      sendResponse(await clearQueued());
    })();
    return true;
  }
  if (msg?.type === "COLLECT_QUEUE_LOG_CLEAR") {
    (async () => {
      sendResponse(await clearLog());
    })();
    return true;
  }
  if (msg?.type === "COLLECT_QUEUE_START") {
    (async () => {
      const started = startWorkerIfNeeded();
      sendResponse({ ok: true, started });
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
