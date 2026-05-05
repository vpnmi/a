/**
 * 浏览器扩展侧采集运行时：列队 + worker + 日志（持久化在 chrome.storage.local）。
 *
 * 状态结构：
 *   wbCollect: {
 *     paused: false,
 *     running: false,
 *     currentTaskId: null,
 *     queue: [
 *       { id, keyword, kw_ru, page_url, max_pages, nm_ids, processed, saved, status, created_at }
 *     ],
 *     log: [{ ts, msg }],   // FIFO，最多 1500 行
 *     log_seq: 0,
 *   }
 *
 * 由 service_worker.js 引入并通过 chrome.runtime.onMessage 暴露指令。
 */

import { fetchBasketCardJson } from "./wb_card_fetch.js";
import { collectSearchNmIdsPages, buildV18UrlForKeyword } from "./wb_search_fetch.js";
import { apiPostJson, apiFetch } from "./api.js";

const STORAGE_KEY = "wbCollect";
const LOG_MAX = 1500;
const DETAIL_CONCURRENCY = 6;

function nowMs() {
  return Date.now();
}

function emptyState() {
  return {
    paused: false,
    running: false,
    currentTaskId: null,
    queue: [],
    log: [],
    log_seq: 0,
  };
}

async function getState() {
  const obj = await chrome.storage.local.get([STORAGE_KEY]);
  const s = obj && obj[STORAGE_KEY];
  if (!s || typeof s !== "object") return emptyState();
  if (!Array.isArray(s.queue)) s.queue = [];
  if (!Array.isArray(s.log)) s.log = [];
  if (typeof s.log_seq !== "number") s.log_seq = 0;
  return s;
}

async function setState(s) {
  await chrome.storage.local.set({ [STORAGE_KEY]: s });
}

async function mutate(fn) {
  const s = await getState();
  const out = await fn(s);
  await setState(s);
  return out;
}

function pushLog(s, msg) {
  s.log_seq += 1;
  s.log.push({ seq: s.log_seq, ts: nowMs(), msg: String(msg).slice(0, 500) });
  if (s.log.length > LOG_MAX) s.log.splice(0, s.log.length - LOG_MAX);
}

async function appendLog(msg) {
  await mutate(async (s) => {
    pushLog(s, msg);
  });
  console.log("[wb-collect]", msg);
}

function genTaskId() {
  return Date.now().toString(36) + "-" + Math.floor(Math.random() * 1e6).toString(36);
}

function isCJK(s) {
  return /[㐀-鿿豈-﫿]/.test(s);
}

/** 调后端 DeepSeek 翻译（中文 → 俄文）。无中文直接原样返回。 */
async function translateZhToRuViaServer(keyword) {
  const k = (keyword || "").trim();
  if (!k) return { ru: "", err: "空文本" };
  if (!isCJK(k)) return { ru: k, err: "" };
  try {
    const r = await apiPostJson("/api/translate/zh-ru", { text: k });
    if (r.ok && r.data && r.data.ok && r.data.ru) {
      return { ru: r.data.ru, err: "" };
    }
    const err = (r.data && r.data.error) || `HTTP ${r.status}`;
    return { ru: "", err };
  } catch (e) {
    return { ru: "", err: String(e && e.message ? e.message : e) };
  }
}

/**
 * 入队：可接受 { keyword } 或 { page_url }。
 * 不在这里做翻译；列表阶段时由 worker 走后端 list-only（后端能翻译且我们已经登录）
 * 或扩展直接拉 v18（仅当俄文/英文/纯 URL，能跳过翻译）。
 */
export async function enqueueTask({ keyword, page_url, max_pages }) {
  const kwRaw = (keyword || "").trim();
  const url = (page_url || "").trim();
  if (!kwRaw && !url) return { ok: false, error: "缺关键词或 URL" };
  const mp = Math.max(1, Math.min(20, parseInt(max_pages, 10) || 2));
  const tid = genTaskId();
  await mutate(async (s) => {
    s.queue.push({
      id: tid,
      keyword: kwRaw || (url || "").slice(0, 60),
      kw_ru: "",
      page_url: url,
      max_pages: mp,
      nm_ids: [],
      processed: 0,
      saved: 0,
      status: "queued",
      created_at: nowMs(),
    });
    pushLog(s, `加入列队：「${(kwRaw || url || "").slice(0, 40)}」 · 页数 ${mp} · 等待点「开始采集」`);
  });
  // 不自动启动 worker — 由用户点「开始采集」触发
  return { ok: true, task_id: tid };
}

/**
 * 直接以 nm_ids 列表入队（跳过列表阶段，只走详情）。
 * 给「第三方选品」用：把搜索结果的 nm_id 批量加入采集列队。
 */
export async function enqueueNmListTask({ nm_ids, label }) {
  const list = [];
  const seen = new Set();
  for (const x of nm_ids || []) {
    const n = parseInt(x, 10);
    if (Number.isFinite(n) && n > 0 && !seen.has(n)) {
      seen.add(n);
      list.push(n);
    }
  }
  if (!list.length) return { ok: false, error: "nm_ids 为空" };
  const tid = genTaskId();
  const kw = (label || `nm_list (${list.length})`).slice(0, 60);
  await mutate(async (s) => {
    s.queue.push({
      id: tid,
      keyword: kw,
      kw_ru: "",
      page_url: "",
      max_pages: 0,
      nm_ids: list,
      processed: 0,
      saved: 0,
      status: "queued",
      created_at: nowMs(),
      kind: "nm_list",
    });
    pushLog(s, `加入列队：${kw}（${list.length} 个 nm）· 等待点「开始采集」`);
  });
  return { ok: true, task_id: tid, count: list.length };
}

export async function getQueueAndLog(sinceSeq) {
  const s = await getState();
  const since = parseInt(sinceSeq, 10) || 0;
  const lines = s.log.filter((x) => x.seq > since);
  return {
    paused: !!s.paused,
    running: !!s.running,
    currentTaskId: s.currentTaskId,
    queue: s.queue,
    lines,
    latest_seq: s.log_seq,
  };
}

export async function clearQueued() {
  let removed = 0;
  await mutate(async (s) => {
    const keep = [];
    for (const t of s.queue) {
      if (t.status === "queued") {
        removed += 1;
      } else {
        keep.push(t);
      }
    }
    s.queue = keep;
    pushLog(s, `清空待执行任务 ${removed} 条`);
  });
  return { ok: true, removed };
}

export async function setPaused(paused) {
  await mutate(async (s) => {
    s.paused = !!paused;
    pushLog(s, paused ? "已暂停（当前 nm 完成后停住）" : "已恢复采集");
  });
  if (!paused) startWorkerIfNeeded();
  return { ok: true };
}

export async function clearLog() {
  await mutate(async (s) => {
    s.log = [];
    // 不重置 seq，前端 since 仍可接续
  });
  return { ok: true };
}

// ─────── worker ───────

let workerActive = false;

async function pickNextTask(s) {
  for (const t of s.queue) {
    if (t.status === "queued" || t.status === "running") return t;
  }
  return null;
}

/**
 * 列表阶段：始终在扩展里直拉 v18/search（用浏览器自身 wildberries.ru Cookie）。
 * 中文关键词先调后端 /api/translate/zh-ru 翻译成俄文（DeepSeek key 仅在后端），
 * 再由扩展构造俄文 search URL 并抓 v18 — 列表请求不经过后端，IP 全是用户的。
 */
async function runListPhase(task) {
  const log = (m) => appendLog(m);
  const url = task.page_url || "";
  const kw = task.keyword || "";
  let kwRu = "";
  let pageUrl = url;

  // 1) 解析关键词：URL 直接用；中文转俄文；俄文/英文原样
  if (!pageUrl) {
    if (isCJK(kw)) {
      await appendLog(`关键词「${kw}」含中文，调后端 /api/translate/zh-ru 翻译…`);
      const tr = await translateZhToRuViaServer(kw);
      if (!tr.ru) {
        await appendLog(`翻译失败：${tr.err}`);
        return { nmIds: [], err: `翻译失败：${tr.err}`, kw_ru: "", page_url: "" };
      }
      kwRu = tr.ru;
      await appendLog(`翻译完成：「${kw}」 → 「${kwRu}」`);
      pageUrl = `https://www.wildberries.ru/catalog/0/search.aspx?search=${encodeURIComponent(kwRu)}`;
    } else if (kw) {
      pageUrl = `https://www.wildberries.ru/catalog/0/search.aspx?search=${encodeURIComponent(kw)}`;
    } else {
      return { nmIds: [], err: "缺关键词或 URL", kw_ru: "", page_url: "" };
    }
  }

  // 2) 扩展自己拉 v18/search（浏览器自身 wb 域 Cookie 自动带）
  await appendLog(`列表阶段：扩展直拉 v18/search（浏览器自身 wildberries.ru Cookie，无需后端中转）`);
  const { nmIds, errors } = await collectSearchNmIdsPages(pageUrl, task.max_pages, log);
  if (!nmIds.length) {
    const err = errors.join("；") || "未取到任何 nmID";
    await appendLog(`列表阶段未拿到 nm：${err}`);
    return { nmIds: [], err, kw_ru: kwRu, page_url: pageUrl };
  }
  return { nmIds, err: "", kw_ru: kwRu, page_url: pageUrl };
}

async function processOneNm(task, nm) {
  try {
    const { card } = await fetchBasketCardJson(nm);
    const r = await apiPostJson("/api/chajian/collect-card", {
      nm_id: parseInt(nm, 10),
      card_json: card,
      collect_entry_type: "chajian_queue",
      collect_entry_value: (task.keyword || "").slice(0, 120),
    });
    if (r.ok && r.data && r.data.ok) {
      const title = (r.data.title || "").slice(0, 50);
      await appendLog(`nm=${nm} 入库：${title}`);
      return { saved: true };
    }
    const action = r.data && r.data.action;
    if (action === "skip_no_price") {
      await appendLog(`nm=${nm} 跳过：无可用价格`);
      return { saved: false };
    }
    const err = (r.data && r.data.error) || `HTTP ${r.status}`;
    await appendLog(`nm=${nm} ❌ 入库失败：${err}`);
    return { saved: false };
  } catch (e) {
    await appendLog(`nm=${nm} ❌ 异常：${e && e.message ? e.message : e}`);
    return { saved: false };
  }
}

async function processTask(task) {
  await mutate(async (s) => {
    const t = s.queue.find((x) => x.id === task.id);
    if (t) {
      t.status = "running";
      s.currentTaskId = task.id;
    }
  });
  const isNmList = task.kind === "nm_list" || (Array.isArray(task.nm_ids) && task.nm_ids.length > 0 && !task.page_url);
  await appendLog(
    `── 任务开始：「${(task.keyword || "").slice(0, 40)}」 · ${
      isNmList ? `nm 直采 ${task.nm_ids.length} 个` : `页数 ${task.max_pages}`
    } ──`
  );

  let list;
  if (isNmList) {
    list = { nmIds: task.nm_ids.slice(0), err: "", kw_ru: "", page_url: "" };
  } else {
    list = await runListPhase(task);
    if (list.err && (!list.nmIds || !list.nmIds.length)) {
      await mutate(async (s) => {
        const t = s.queue.find((x) => x.id === task.id);
        if (t) {
          t.status = "error";
          t.nm_ids = [];
        }
      });
      await appendLog(`列表阶段失败：${list.err}`);
      return;
    }
    await mutate(async (s) => {
      const t = s.queue.find((x) => x.id === task.id);
      if (t) {
        t.nm_ids = list.nmIds.slice(0);
        if (list.kw_ru) t.kw_ru = list.kw_ru;
        if (list.page_url) t.page_url = list.page_url;
      }
    });
    await appendLog(`列表完成：拿到 ${list.nmIds.length} 个 nm`);
  }

  // 详情阶段：rolling 6 并发（一个完成立刻起下一个，不等批）
  const total = list.nmIds.length;
  let cursor = 0;
  let processedCnt = 0;
  let savedCnt = 0;
  let stopped = false;
  let inflight = 0;
  let lastFlushAt = 0;

  function flushIfNeeded(force) {
    const now = Date.now();
    if (force || processedCnt - (flushIfNeeded._last || 0) >= 5 || now - lastFlushAt > 1500) {
      flushIfNeeded._last = processedCnt;
      lastFlushAt = now;
      mutate(async (s) => {
        const t = s.queue.find((x) => x.id === task.id);
        if (t) {
          t.processed = processedCnt;
          t.saved = savedCnt;
        }
      });
    }
  }

  await new Promise((resolveAll) => {
    const launch = async () => {
      if (stopped) {
        if (inflight === 0) resolveAll();
        return;
      }
      if (await isPausedOrCancelled(task.id)) {
        stopped = true;
        if (inflight === 0) resolveAll();
        return;
      }
      if (cursor >= total) {
        if (inflight === 0) resolveAll();
        return;
      }
      const nm = list.nmIds[cursor++];
      inflight += 1;
      processOneNm(task, nm)
        .then((r) => {
          if (r && r.saved) savedCnt += 1;
        })
        .catch(() => {})
        .finally(() => {
          processedCnt += 1;
          inflight -= 1;
          flushIfNeeded(false);
          launch(); // 一个完成 → 立刻起下一个
        });
      // 启动初始 N 个并发
      if (inflight < DETAIL_CONCURRENCY && cursor < total) {
        launch();
      }
    };
    // 初始 fan-out
    for (let i = 0; i < Math.min(DETAIL_CONCURRENCY, total); i++) launch();
    if (total === 0) resolveAll();
  });
  flushIfNeeded(true);

  await mutate(async (s) => {
    const t = s.queue.find((x) => x.id === task.id);
    if (t) {
      const cancelled = s.paused;
      t.status = cancelled && t.processed < total ? "cancelled" : "done";
    }
    s.currentTaskId = null;
  });
  await appendLog(`── 任务结束：「${(task.keyword || "").slice(0, 40)}」 · 入库 ${task.saved || 0} / ${total} ──`);
}

async function isPausedOrCancelled(taskId) {
  const s = await getState();
  if (s.paused) return true;
  const t = s.queue.find((x) => x.id === taskId);
  if (!t) return true;
  if (t.status === "cancelled") return true;
  return false;
}

export function startWorkerIfNeeded() {
  if (workerActive) return false;
  workerActive = true;
  (async () => {
    try {
      await mutate(async (s) => {
        s.running = true;
      });
      let idle = 0;
      while (true) {
        const s = await getState();
        if (s.paused) {
          await sleep(500);
          continue;
        }
        let next = null;
        for (const t of s.queue) {
          if (t.status === "queued" || t.status === "running") {
            next = t;
            break;
          }
        }
        if (!next) {
          idle += 1;
          if (idle >= 6) break; // 连续 ~6 秒空队列 → 退出
          await sleep(1000);
          continue;
        }
        idle = 0;
        try {
          await processTask(next);
        } catch (e) {
          await appendLog(`任务异常：${e && e.message ? e.message : e}`);
          await mutate(async (st) => {
            const t = st.queue.find((x) => x.id === next.id);
            if (t) t.status = "error";
            st.currentTaskId = null;
          });
        }
      }
    } finally {
      workerActive = false;
      await mutate(async (s) => {
        s.running = false;
      });
      await appendLog("worker 退出（队列空）");
    }
  })();
  return true;
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

export const __test = { getState, setState, emptyState };
