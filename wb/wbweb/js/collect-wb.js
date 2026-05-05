/**
 * 采集wb tab：列队 + 日志 + 运行时控制。
 * 与 wbweb/api_server.py 路由 /api/wb-collect/*  +  /api/config/wb-cookie 配合。
 *
 * 公共入口：
 *   WbCollectWb.activate()   — tab 进入时调用：拉一次队列 + 启动轮询
 *   WbCollectWb.deactivate() — tab 离开时调用：停止轮询
 */
(function (w) {
  "use strict";

  var POLL_MS = 2500;
  var HYBRID_DETAIL_CONCURRENCY = 6;
  var state = {
    inited: false,
    pollTimer: 0,
    logSince: 0,
    autoScroll: true,
    busy: false,
    /** "qt" | "extension" | "hybrid"  采集模式（自动检测） */
    mode: "hybrid",
    /** 混合模式 worker 队列：[{taskId, keyword, nmIds, processed, saved}] */
    hybridJobs: [],
    hybridRunning: false,
    hybridPaused: false,
  };

  // ──────── 能力探测 ────────

  function detectMode() {
    try {
      // Qt 桌面端内嵌：sessionStorage（顶层 + iframe 都能读到）由 auth-guard.js 在 ?wb_embed=1 时置上；
      // 顶层文档还会同时被加 .wb-embed-shell class（仅顶层）。iframe 子页只有 sessionStorage 信号。
      try {
        if (sessionStorage.getItem("wb_embed_shell") === "1") return "qt";
      } catch (e) {}
      if (document.documentElement.classList.contains("wb-embed-shell")) return "qt";
      // 浏览器扩展（chajian）：扩展可在 127.0.0.1 页面注入 content_script 置 window.__wb_chajian_active = true
      if (w.__wb_chajian_active === true) return "extension";
    } catch (e) {}
    return "hybrid";
  }

  function modeBadgeText() {
    if (state.mode === "qt") return "采集模式：Qt 内嵌（后端列表 + 后端详情，IP=本机）";
    if (state.mode === "extension") return "采集模式：浏览器扩展（前端列表 + 前端详情，绕 CORS）";
    return "采集模式：混合（后端列表 + 浏览器详情，零安装）";
  }

  function updateModeBadge() {
    var el = $("wb-cwb-mode-badge");
    if (!el) return;
    el.textContent = modeBadgeText();
    el.classList.toggle("text-primary", state.mode === "qt");
    el.classList.toggle("text-success", state.mode === "extension");
    el.classList.toggle("text-warning", state.mode === "hybrid");
  }

  // ──────── basket card.json 候选 URL（与 services/card_fetch.py 保持一致） ────────

  function basketCandidateUrls(nm) {
    var n = parseInt(nm, 10);
    if (!isFinite(n) || n <= 0) return [];
    var vol = Math.floor(n / 100000);
    var part = Math.floor(n / 1000);
    var path = "/vol" + vol + "/part" + part + "/" + n + "/info/ru/card.json";
    var maxB = 48;
    var est = Math.min(maxB, Math.max(1, Math.floor(vol / 170) + 1));
    var img = Math.min(18, Math.floor(vol / 144) + 1);
    var seen = {};
    var order = [];
    function add(b) {
      b = parseInt(b, 10);
      if (!isFinite(b) || b < 1 || b > maxB) return;
      if (seen[b]) return;
      seen[b] = 1;
      order.push(b);
    }
    [est, est + 1, est - 1, est + 2, est - 2, img + 3, img + 2, img + 1, img].forEach(add);
    for (var b = 1; b <= maxB; b++) add(b);
    var urls = [];
    order.forEach(function (bb) {
      var s = bb < 10 ? "0" + bb : String(bb);
      urls.push("https://basket-" + s + ".wbcontent.net" + path);
      urls.push("https://basket-" + s + ".wbbasket.ru" + path);
    });
    return urls;
  }

  function fetchCardJsonFromCdn(nm) {
    var urls = basketCandidateUrls(nm);
    var idx = 0;
    return new Promise(function (resolve) {
      function tryNext() {
        if (idx >= urls.length) {
          resolve({ ok: false, error: "全部候选 URL 失败" });
          return;
        }
        var u = urls[idx++];
        fetch(u, { method: "GET", mode: "cors" })
          .then(function (r) {
            if (!r.ok) return tryNext();
            return r.text().then(function (txt) {
              if (!txt || txt.indexOf("{") !== 0) return tryNext();
              var data = null;
              try { data = JSON.parse(txt); } catch (e) { return tryNext(); }
              if (!data || typeof data !== "object") return tryNext();
              var nmIn = data.nm_id || data.nmId ||
                (data.data && (data.data.nm_id || data.data.nmId));
              if (nmIn != null && parseInt(nmIn, 10) !== parseInt(nm, 10)) return tryNext();
              resolve({ ok: true, card: data, source_url: u });
            });
          })
          .catch(function () {
            tryNext();
          });
      }
      tryNext();
    });
  }

  function $(id) {
    return document.getElementById(id);
  }

  function setText(el, txt) {
    if (el) el.textContent = String(txt == null ? "" : txt);
  }

  function fmtStatus(s) {
    s = String(s || "");
    var map = {
      queued: "待执行",
      running: "采集中",
      done: "已完成",
      error: "失败",
      cancelled: "已取消",
    };
    return map[s] || s;
  }

  function escapeHtml(s) {
    s = String(s == null ? "" : s);
    return s
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function api(method, path, body) {
    var opts = { method: method };
    if (body != null) {
      opts.headers = { "Content-Type": "application/json; charset=utf-8" };
      opts.body = JSON.stringify(body);
    }
    return w.WbHttp.json(path, opts, { silent: true });
  }

  // ──────── Cookie 状态 ────────

  function refreshCookieStatus() {
    var lab = $("wb-cwb-cookie-status");
    if (!lab) return;
    api("GET", "/api/config/wb-cookie").then(function (res) {
      if (!res.ok) {
        lab.textContent = "Cookie：未知（接口失败）";
        lab.className = "text-muted small ms-3 wb-cwb-cookie-warn";
        return;
      }
      var meta = (res.data && res.data.meta) || {};
      if (!meta.has) {
        lab.textContent = "Cookie：未推送（请在桌面端打开 wildberries.ru 等 Cookie 自动同步）";
        lab.className = "text-muted small ms-3 wb-cwb-cookie-bad";
        return;
      }
      var ts = meta.updated_at || "";
      lab.textContent =
        "Cookie：已就绪（" + (meta.length || 0) + " 字节 · " + (meta.source || "") +
        (ts ? " · " + ts.replace("T", " ").replace(/\.[0-9]+/, "") : "") + "）";
      lab.className = "text-muted small ms-3 wb-cwb-cookie-ok";
    });
  }

  // ──────── 列队 ────────

  function renderQueue(tasks, runtime) {
    var tbody = $("wb-cwb-task-tbody");
    var cnt = $("wb-cwb-task-count");
    if (!tbody) return;
    setText(cnt, "共 " + (tasks ? tasks.length : 0) + " 条");
    if (!tasks || !tasks.length) {
      tbody.innerHTML = '<tr><td class="text-center text-muted" colspan="8">暂无任务</td></tr>';
    } else {
      var rows = tasks
        .map(function (t, i) {
          var st = String(t.status || "");
          var stCls = "wb-cwb-status-" + st;
          var canCancel = st === "queued";
          var act = canCancel
            ? '<button type="button" class="btn btn-link btn-sm p-0 wb-cwb-cancel" data-tid="' +
              t.id +
              '">取消</button>'
            : "";
          return (
            "<tr>" +
            "<td>" + (i + 1) + "</td>" +
            "<td>" + escapeHtml((t.keyword || "").slice(0, 40)) + "</td>" +
            "<td>" + (t.max_pages || 0) + "</td>" +
            "<td>" + (t.nm_count || 0) + "</td>" +
            "<td>" + (t.processed_count || 0) + " / " + (t.saved_count || 0) + "</td>" +
            '<td class="url-cell" title="' + escapeHtml(t.page_url || "") + '">' +
            escapeHtml((t.page_url || "").slice(0, 80)) +
            "</td>" +
            '<td class="' + stCls + '">' + fmtStatus(st) +
            (t.error ? ' <span class="text-danger small" title="' + escapeHtml(t.error) + '">[err]</span>' : "") +
            "</td>" +
            "<td>" + act + "</td>" +
            "</tr>"
          );
        })
        .join("");
      tbody.innerHTML = rows;
      var btns = tbody.querySelectorAll(".wb-cwb-cancel");
      for (var i = 0; i < btns.length; i++) {
        btns[i].addEventListener("click", onCancelClick);
      }
    }

    var rs = $("wb-cwb-runtime-status");
    if (rs) {
      runtime = runtime || {};
      var s;
      if (runtime.running && runtime.paused) s = "已暂停（当前 nm 完成后停住）";
      else if (runtime.running) s = "运行中" + (runtime.current_task_id ? "（任务 #" + runtime.current_task_id + "）" : "");
      else s = "未启动";
      rs.textContent = s;
    }
    var btnPause = $("wb-cwb-pause");
    var btnResume = $("wb-cwb-resume");
    if (btnPause && btnResume) {
      var paused = !!(runtime && runtime.paused);
      btnPause.classList.toggle("d-none", paused);
      btnResume.classList.toggle("d-none", !paused);
    }
  }

  function refreshQueue() {
    if (state.mode === "hybrid") {
      hybridRenderJobs();
      return Promise.resolve();
    }
    return api("GET", "/api/wb-collect/queue?limit=100").then(function (res) {
      if (!res.ok) return;
      renderQueue(res.data && res.data.tasks, res.data && res.data.runtime);
    });
  }

  // ──────── 日志 ────────

  function appendLogLines(lines) {
    if (!lines || !lines.length) return;
    var pre = $("wb-cwb-log");
    if (!pre) return;
    if (pre.dataset.placeholder !== "0") {
      pre.textContent = "";
      pre.dataset.placeholder = "0";
    }
    var buf = "";
    for (var i = 0; i < lines.length; i++) {
      var ln = lines[i];
      var ts = new Date((ln.ts || 0) * 1000);
      var hh = String(ts.getHours()).padStart(2, "0");
      var mm = String(ts.getMinutes()).padStart(2, "0");
      var ss = String(ts.getSeconds()).padStart(2, "0");
      buf += "[" + hh + ":" + mm + ":" + ss + "] " + (ln.msg || "") + "\n";
      if (ln.seq && ln.seq > state.logSince) state.logSince = ln.seq;
    }
    pre.textContent += buf;
    if (state.autoScroll) pre.scrollTop = pre.scrollHeight;
  }

  function pollLog() {
    return api("GET", "/api/wb-collect/log?since=" + state.logSince).then(function (res) {
      if (!res.ok) return;
      var d = res.data || {};
      appendLogLines(d.lines || []);
      if (typeof d.latest_seq === "number" && d.latest_seq > state.logSince) {
        state.logSince = d.latest_seq;
      }
      if (d.runtime) {
        var rs = $("wb-cwb-runtime-status");
        if (rs) {
          var s;
          if (d.runtime.running && d.runtime.paused) s = "已暂停（当前 nm 完成后停住）";
          else if (d.runtime.running) s = "运行中" + (d.runtime.current_task_id ? "（任务 #" + d.runtime.current_task_id + "）" : "");
          else s = "未启动";
          rs.textContent = s;
        }
      }
    });
  }

  function clearLog() {
    api("POST", "/api/wb-collect/log/clear").then(function () {
      var pre = $("wb-cwb-log");
      if (pre) {
        pre.textContent = "（已清空，新日志将出现在此）";
        pre.dataset.placeholder = "1";
      }
    });
  }

  function copyLog() {
    var pre = $("wb-cwb-log");
    if (!pre) return;
    var t = pre.textContent || "";
    if (!t.trim()) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(t).catch(function () {});
    } else {
      var ta = document.createElement("textarea");
      ta.value = t;
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); } catch (e) {}
      document.body.removeChild(ta);
    }
  }

  // ──────── 操作按钮 ────────

  function onEnqueueClick() {
    if (state.busy) return;
    var inEl = $("wb-cwb-keyword");
    var raw = ((inEl && inEl.value) || "").trim();
    var pages = parseInt($("wb-cwb-pages").value || "2", 10) || 2;
    if (!raw) {
      window.alert("请输入采集关键词（中文/俄文/英文）或粘贴 WB 搜索 URL");
      return;
    }
    var lc = raw.toLowerCase();
    var looksLikeUrl =
      lc.indexOf("http://") === 0 ||
      lc.indexOf("https://") === 0 ||
      lc.indexOf("//") === 0 ||
      lc.indexOf("wildberries.ru") >= 0;
    if (state.mode === "hybrid") {
      enqueueHybrid(raw, pages, looksLikeUrl);
      return;
    }

    var body = { kind: "search", max_pages: pages };
    if (looksLikeUrl) body.page_url = raw;
    else body.keyword = raw;

    state.busy = true;
    var btn = $("wb-cwb-enqueue");
    if (btn) {
      btn.disabled = true;
      btn.textContent = looksLikeUrl ? "加入中…" : "翻译并加入…";
    }
    api("POST", "/api/wb-collect/enqueue", body)
      .then(function (res) {
        state.busy = false;
        if (btn) {
          btn.disabled = false;
          btn.textContent = "加入列队";
        }
        if (!res.ok) {
          window.alert("加入列队失败：" + (res.error || "未知错误"));
          return;
        }
        if (inEl) inEl.value = "";
        var ru = res.data && res.data.keyword_ru;
        if (ru) {
          // 在日志面板里追加一行翻译结果，给用户即时反馈
          var pre = $("wb-cwb-log");
          if (pre) {
            if (pre.dataset.placeholder !== "0") {
              pre.textContent = "";
              pre.dataset.placeholder = "0";
            }
            var d = new Date();
            var hh = String(d.getHours()).padStart(2, "0");
            var mm = String(d.getMinutes()).padStart(2, "0");
            var ss = String(d.getSeconds()).padStart(2, "0");
            pre.textContent +=
              "[" + hh + ":" + mm + ":" + ss + "] (本地) DeepSeek 翻译俄文：" + ru + "\n";
            if (state.autoScroll) pre.scrollTop = pre.scrollHeight;
          }
        }
        refreshQueue();
        pollLog();
      })
      .catch(function () {
        state.busy = false;
        if (btn) {
          btn.disabled = false;
          btn.textContent = "加入列队";
        }
      });
  }

  // ──────── 手动导入 Cookie ────────

  function getBootstrapModal(el) {
    if (!el) return null;
    var bs = window.bootstrap;
    if (bs && bs.Modal) {
      return bs.Modal.getOrCreateInstance(el);
    }
    return null;
  }

  function openCookieModal() {
    var modal = $("wb-cwb-cookie-modal");
    var ta = $("wb-cwb-cookie-text");
    var msg = $("wb-cwb-cookie-modal-msg");
    if (msg) msg.textContent = "";
    if (ta) ta.value = "";
    var inst = getBootstrapModal(modal);
    if (inst) {
      inst.show();
    } else if (modal) {
      // bootstrap 未加载兜底
      modal.classList.add("show");
      modal.style.display = "block";
      modal.removeAttribute("aria-hidden");
    }
  }

  function closeCookieModal() {
    var modal = $("wb-cwb-cookie-modal");
    var inst = getBootstrapModal(modal);
    if (inst) {
      inst.hide();
    } else if (modal) {
      modal.classList.remove("show");
      modal.style.display = "none";
      modal.setAttribute("aria-hidden", "true");
    }
  }

  function normalizeCookieHeader(raw) {
    var s = String(raw || "").trim();
    if (!s) return "";
    // 容忍多行 / 「Cookie:」前缀 / 引号
    s = s.replace(/^\s*cookie\s*:\s*/i, "").trim();
    s = s.replace(/\r?\n/g, "; ");
    s = s.replace(/^\s*"|"\s*$/g, "");
    s = s.replace(/\s*;\s*/g, "; ").trim();
    return s;
  }

  function onCookieSaveClick() {
    var msg = $("wb-cwb-cookie-modal-msg");
    var ta = $("wb-cwb-cookie-text");
    if (!ta) return;
    var ck = normalizeCookieHeader(ta.value);
    if (!ck) {
      if (msg) {
        msg.textContent = "内容为空，未提交。";
        msg.className = "small mt-2 text-danger";
      }
      return;
    }
    var nPairs = ck.split(";").filter(function (x) {
      return x.indexOf("=") > 0;
    }).length;
    if (msg) {
      msg.textContent = "正在保存…";
      msg.className = "small mt-2 text-muted";
    }
    api("POST", "/api/config/wb-cookie", { cookie: ck, source: "manual" }).then(function (res) {
      if (!res.ok) {
        if (msg) {
          msg.textContent = "保存失败：" + (res.error || "未知错误");
          msg.className = "small mt-2 text-danger";
        }
        return;
      }
      if (msg) {
        msg.textContent = "已保存（" + nPairs + " 个 Cookie 键）。";
        msg.className = "small mt-2 text-success";
      }
      refreshCookieStatus();
      setTimeout(closeCookieModal, 600);
    });
  }

  function onStartClick() {
    if (state.mode === "hybrid") {
      if (!state.hybridRunning) hybridRunWorker();
      else state.hybridPaused = false;
      hybridRenderJobs();
      return;
    }
    api("POST", "/api/wb-collect/start").then(refreshQueue);
  }

  function onPauseClick() {
    if (state.mode === "hybrid") {
      state.hybridPaused = true;
      hybridRenderJobs();
      logLocal("混合模式：已暂停（当前 nm 完成后停住）");
      return;
    }
    api("POST", "/api/wb-collect/pause").then(refreshQueue);
  }

  function onResumeClick() {
    if (state.mode === "hybrid") {
      state.hybridPaused = false;
      if (!state.hybridRunning) hybridRunWorker();
      hybridRenderJobs();
      logLocal("混合模式：已恢复");
      return;
    }
    api("POST", "/api/wb-collect/resume").then(refreshQueue);
  }

  function onClearQueueClick() {
    if (state.mode === "hybrid") {
      onClearQueueClickHybrid();
      return;
    }
    if (!window.confirm("确认删除全部「待执行」任务？正在跑的不受影响。")) return;
    api("POST", "/api/wb-collect/clear").then(refreshQueue);
  }

  function onCancelClick(e) {
    var tid = parseInt(e.currentTarget.getAttribute("data-tid") || "0", 10);
    if (!tid) return;
    api("POST", "/api/wb-collect/cancel", { task_id: tid }).then(refreshQueue);
  }

  // ──────── 混合模式：前端 worker（后端列表 + 前端详情）────────

  function pushServerLog(msg) {
    api("POST", "/api/wb-collect/log/append", { msg: String(msg).slice(0, 500) });
  }

  function hybridRenderJobs() {
    var tbody = $("wb-cwb-task-tbody");
    var cnt = $("wb-cwb-task-count");
    if (!tbody) return;
    setText(cnt, "共 " + state.hybridJobs.length + " 条（混合模式 · 浏览器跑详情）");
    if (!state.hybridJobs.length) {
      tbody.innerHTML = '<tr><td class="text-center text-muted" colspan="8">暂无任务</td></tr>';
      return;
    }
    var rows = state.hybridJobs.map(function (t, i) {
      var st = String(t.status || "queued");
      var stCls = "wb-cwb-status-" + st;
      var nm = t.nmIds ? t.nmIds.length : 0;
      var url = t.pageUrl || "";
      return (
        "<tr>" +
        "<td>" + (i + 1) + "</td>" +
        "<td>" + escapeHtml((t.keyword || "").slice(0, 40)) + "</td>" +
        "<td>" + (t.maxPages || 0) + "</td>" +
        "<td>" + nm + "</td>" +
        "<td>" + (t.processed || 0) + " / " + (t.saved || 0) + "</td>" +
        '<td class="url-cell" title="' + escapeHtml(url) + '">' +
        escapeHtml(url.slice(0, 80)) +
        "</td>" +
        '<td class="' + stCls + '">' + fmtStatus(st) + "</td>" +
        "<td></td>" +
        "</tr>"
      );
    }).join("");
    tbody.innerHTML = rows;

    var rs = $("wb-cwb-runtime-status");
    if (rs) {
      if (state.hybridRunning && state.hybridPaused) rs.textContent = "已暂停（当前 nm 完成后停住）";
      else if (state.hybridRunning) rs.textContent = "运行中（混合模式）";
      else rs.textContent = "未启动（混合模式）";
    }
    var bp = $("wb-cwb-pause"), br = $("wb-cwb-resume");
    if (bp && br) {
      bp.classList.toggle("d-none", state.hybridPaused);
      br.classList.toggle("d-none", !state.hybridPaused);
    }
  }

  function enqueueHybrid(raw, pages, looksLikeUrl) {
    state.busy = true;
    var btn = $("wb-cwb-enqueue");
    if (btn) {
      btn.disabled = true;
      btn.textContent = looksLikeUrl ? "拉列表中…" : "翻译 + 拉列表中…";
    }
    var body = { max_pages: pages };
    if (looksLikeUrl) body.page_url = raw;
    else body.keyword = raw;

    api("POST", "/api/wb-collect/list-only", body).then(function (res) {
      state.busy = false;
      if (btn) {
        btn.disabled = false;
        btn.textContent = "加入列队";
      }
      if (!res.ok) {
        window.alert("列表阶段失败：" + (res.error || "未知"));
        return;
      }
      var d = res.data || {};
      var nmIds = (d.nm_ids || []).slice(0);
      var displayKw = looksLikeUrl ? raw : raw + (d.keyword_ru ? " → " + d.keyword_ru : "");
      var job = {
        id: Date.now() + "-" + Math.floor(Math.random() * 9999),
        keyword: displayKw,
        pageUrl: d.page_url || raw,
        maxPages: pages,
        nmIds: nmIds,
        processed: 0,
        saved: 0,
        cursor: 0,
        status: "queued",
      };
      state.hybridJobs.push(job);
      logLocal("混合模式 · 列表完成：「" + displayKw.slice(0, 40) + "」拿到 " + nmIds.length + " 个 nm");
      if (d.note) logLocal("  说明：" + d.note);
      pushServerLog("[hybrid] 列表完成 → " + nmIds.length + " nm");
      var inEl = $("wb-cwb-keyword");
      if (inEl) inEl.value = "";
      hybridRenderJobs();
      if (!state.hybridRunning) hybridRunWorker();
    });
  }

  function hybridRunWorker() {
    if (state.hybridRunning) return;
    state.hybridRunning = true;
    state.hybridPaused = false;
    hybridRenderJobs();

    function pickNextJob() {
      for (var i = 0; i < state.hybridJobs.length; i++) {
        var j = state.hybridJobs[i];
        if ((j.status === "queued" || j.status === "running") && j.cursor < j.nmIds.length) {
          return j;
        }
      }
      return null;
    }

    function processOneNm(job, nm) {
      return fetchCardJsonFromCdn(nm).then(function (r) {
        if (!r.ok) {
          logLocal("nm=" + nm + " ❌ basket 候选全失败");
          pushServerLog("[hybrid] nm=" + nm + " basket 失败");
          return;
        }
        return api("POST", "/api/chajian/collect-card", {
          nm_id: parseInt(nm, 10),
          card_json: r.card,
          collect_entry_type: "web_collect_wb_hybrid",
          collect_entry_value: (job.keyword || "").slice(0, 120),
        }).then(function (resp) {
          if (resp.ok) {
            job.saved += 1;
            var t = resp.data && resp.data.title ? String(resp.data.title).slice(0, 50) : "";
            logLocal("nm=" + nm + " 入库：" + t);
          } else {
            var err = resp.error || "未知";
            if (/skip_no_price/.test(err) || (resp.data && resp.data.action === "skip_no_price")) {
              logLocal("nm=" + nm + " 跳过：无可用价格");
            } else {
              logLocal("nm=" + nm + " ❌ 入库失败：" + err);
              pushServerLog("[hybrid] nm=" + nm + " 入库失败：" + err.slice(0, 100));
            }
          }
        });
      });
    }

    function pump() {
      if (!state.hybridRunning) return;
      if (state.hybridPaused) {
        setTimeout(pump, 500);
        return;
      }
      var job = pickNextJob();
      if (!job) {
        state.hybridRunning = false;
        hybridRenderJobs();
        logLocal("混合模式 worker 退出（队列已空）");
        pushServerLog("[hybrid] worker 退出");
        return;
      }
      if (job.status === "queued") {
        job.status = "running";
        hybridRenderJobs();
      }
      // 一次抓 N 个并发
      var batch = [];
      while (batch.length < HYBRID_DETAIL_CONCURRENCY && job.cursor < job.nmIds.length) {
        batch.push(job.nmIds[job.cursor++]);
      }
      if (!batch.length) {
        // 这个 job 完了，标记并继续下一个
        job.status = "done";
        hybridRenderJobs();
        logLocal("任务完成：「" + (job.keyword || "").slice(0, 40) + "」入库 " + job.saved + " / " + job.nmIds.length);
        pushServerLog("[hybrid] 任务完成 入库 " + job.saved + "/" + job.nmIds.length);
        setTimeout(pump, 0);
        return;
      }
      Promise.all(batch.map(function (nm) {
        return processOneNm(job, nm).then(function () {
          job.processed += 1;
          if (job.processed % 5 === 0) hybridRenderJobs();
        });
      })).then(function () {
        hybridRenderJobs();
        // 给 CDN 一点节奏感，避免同源大量并发
        setTimeout(pump, 100);
      });
    }
    setTimeout(pump, 0);
  }

  function onClearQueueClickHybrid() {
    if (!window.confirm("确认清空全部「待执行」任务？正在跑的不受影响。")) return;
    var keep = [];
    state.hybridJobs.forEach(function (j) {
      if (j.status === "running" || j.status === "done") keep.push(j);
    });
    state.hybridJobs = keep;
    hybridRenderJobs();
  }

  // ──────── 浏览器直采可行性测试（v18/search + basket card.json）────

  function logLocal(msg) {
    var pre = $("wb-cwb-log");
    if (!pre) return;
    if (pre.dataset.placeholder !== "0") {
      pre.textContent = "";
      pre.dataset.placeholder = "0";
    }
    var d = new Date();
    var hh = String(d.getHours()).padStart(2, "0");
    var mm = String(d.getMinutes()).padStart(2, "0");
    var ss = String(d.getSeconds()).padStart(2, "0");
    pre.textContent += "[" + hh + ":" + mm + ":" + ss + "] " + msg + "\n";
    if (state.autoScroll) pre.scrollTop = pre.scrollHeight;
  }

  function runFrontendCorsTest() {
    logLocal("══════════ 浏览器直采可行性测试 开始 ══════════");
    logLocal("当前页面 origin: " + location.origin);
    logLocal("Cookie 机制：浏览器禁止 JS 通过 headers:{Cookie:...} 设置 Cookie 头（会被静默丢弃）");
    logLocal("            唯一方式是 credentials:'include'，让浏览器自动带上它已存的 wb 域 Cookie");
    logLocal("            前提：你在【这个浏览器】登录过 wildberries.ru（不是桌面端 Qt 那个）");
    logLocal("");

    // 测试 1：basket card.json（公开 CDN）
    var sampleNm = 158874904; // 任选一个 nm，实际值 不重要
    var vol = Math.floor(sampleNm / 100000);
    var part = Math.floor(sampleNm / 1000);
    var basketUrl =
      "https://basket-15.wbbasket.ru/vol" + vol + "/part" + part + "/" +
      sampleNm + "/info/ru/card.json";
    logLocal("【测试 1】GET basket card.json （公开 CDN，不需 Cookie）");
    logLocal("  URL: " + basketUrl);
    var t0 = Date.now();
    fetch(basketUrl, { method: "GET", mode: "cors" })
      .then(function (r) {
        logLocal("  ← HTTP " + r.status + " · " + (Date.now() - t0) + "ms");
        return r.text().then(function (txt) {
          var snippet = (txt || "").slice(0, 120).replace(/\s+/g, " ");
          logLocal("  body 前 120 字: " + snippet);
          if (r.ok && txt && txt.indexOf("{") === 0) {
            logLocal("  ✅ 详情阶段 可以纯前端 fetch（CORS 通过 + 拿到 JSON）");
          } else {
            logLocal("  ❌ 详情阶段 异常（HTTP 非 2xx 或返回非 JSON）");
          }
        });
      })
      .catch(function (e) {
        logLocal("  ❌ 详情阶段 fetch 抛错: " + (e && e.message ? e.message : e));
        logLocal("     （多半是 CORS 拦截；按浏览器 DevTools Network 面板可见红色 CORS error）");
      })
      .then(function () {
        // 测试 2：v18/search （买家端 internal API）
        logLocal("");
        var v18Url =
          "https://www.wildberries.ru/__internal/u-search/exactmatch/ru/common/v18/search?" +
          "ab_testid=dis_cb&appType=1&curr=rub&dest=-1257786&hide_vflags=4294967296" +
          "&inheritFilters=false&lang=ru&query=платье&resultset=catalog&sort=popular&spp=30&suppressSpellcheck=false";
        logLocal("【测试 2】GET v18/search （买家端 internal，需 Cookie）");
        logLocal("  URL: " + v18Url.slice(0, 120) + "…");
        logLocal("  credentials: 'include'（尝试携带 wildberries.ru Cookie 跨域）");
        var t1 = Date.now();
        return fetch(v18Url, { method: "GET", mode: "cors", credentials: "include" })
          .then(function (r) {
            logLocal("  ← HTTP " + r.status + " · " + (Date.now() - t1) + "ms");
            return r.text().then(function (txt) {
              var snip = (txt || "").slice(0, 200).replace(/\s+/g, " ");
              logLocal("  body 前 200 字: " + snip);
              if (r.ok && txt && (txt.indexOf("{") === 0 || txt.indexOf("[") === 0)) {
                logLocal("  ✅ 列表阶段 可以纯前端 fetch（你的浏览器在跨域 + 携带 Cookie 上都通了！意外）");
              } else {
                logLocal("  ⚠️ 列表阶段 HTTP 通了但内容可疑（可能 antibot HTML / 重定向）");
              }
            });
          })
          .catch(function (e) {
            logLocal("  ❌ 列表阶段 fetch 抛错: " + (e && e.message ? e.message : e));
            logLocal("     这是 CORS 拦截 — WB 的 __internal 没给 127.0.0.1 origin 开 Access-Control-Allow-Origin");
            logLocal("     Cookie 也没法跨域发（即使设了 credentials:'include' 也得 WB 同意）");
          });
      })
      .then(function () {
        // 测试 3：v18/search no-cors 模式（只能拿到 opaque 响应）
        logLocal("");
        var v18Url2 =
          "https://www.wildberries.ru/__internal/u-search/exactmatch/ru/common/v18/search?" +
          "ab_testid=dis_cb&appType=1&curr=rub&dest=-1257786&hide_vflags=4294967296" +
          "&inheritFilters=false&lang=ru&query=платье&resultset=catalog&sort=popular&spp=30&suppressSpellcheck=false";
        logLocal("【测试 3】GET v18/search （no-cors 兜底）");
        logLocal("  mode: 'no-cors' — 浏览器允许发出，但 JS 完全读不到响应（opaque）");
        var t2 = Date.now();
        return fetch(v18Url2, { method: "GET", mode: "no-cors", credentials: "include" })
          .then(function (r) {
            logLocal("  ← type=" + r.type + " · status=" + r.status + " · " + (Date.now() - t2) + "ms");
            logLocal("  ❌ 这是 opaque response，r.status 永远是 0，body 永远读不到");
            logLocal("     no-cors 在「采集要拿数据」的场景下完全没用");
          })
          .catch(function (e) {
            logLocal("  ❌ no-cors 也失败: " + (e && e.message ? e.message : e));
          });
      })
      .then(function () {
        // 测试 4：尝试显式设 Cookie 头（浏览器会丢弃）
        logLocal("");
        logLocal("【测试 4】尝试显式设 headers:{Cookie:'...'} 让 fetch 带上服务端存的用户 Cookie");
        logLocal("  目的：证实浏览器会丢弃这个头（forbidden header）— 即 wb_user_cookies 表里的 Cookie 不能从前端发");
        // 先从后端拿当前用户 Cookie 元信息（不返回明文，但可证明后端有）
        return WbHttp.json("/api/config/wb-cookie", { method: "GET" }, { silent: true })
          .then(function (mres) {
            var meta = mres && mres.data && mres.data.meta;
            if (meta && meta.has) {
              logLocal("  · 后端 wb_user_cookies 已就绪（" + meta.length + " 字节，但 API 不返明文，前端无法拿到）");
            } else {
              logLocal("  · 后端 wb_user_cookies 没数据（先去推一次 Cookie 再做这个测试更直观）");
            }
            // 即便没有明文，也用占位字符串证明 Cookie 头会被丢弃
            var fakeCookie = "_wbauid=test123; __zzatw-wb=test456";
            logLocal("  · 尝试 fetch v18 时强塞 headers.Cookie='" + fakeCookie + "'");
            var v18Url3 =
              "https://www.wildberries.ru/__internal/u-search/exactmatch/ru/common/v18/search?" +
              "ab_testid=dis_cb&appType=1&curr=rub&dest=-1257786&hide_vflags=4294967296" +
              "&inheritFilters=false&lang=ru&query=платье&resultset=catalog&sort=popular&spp=30&suppressSpellcheck=false";
            var t3 = Date.now();
            return fetch(v18Url3, {
              method: "GET",
              mode: "cors",
              headers: { Cookie: fakeCookie },
            })
              .then(function (r) {
                logLocal("  ← HTTP " + r.status + " · " + (Date.now() - t3) + "ms");
                logLocal("  ❌ 即便不被 CORS 拦，Cookie 头也不会被发出去（DevTools Network 看请求头无 Cookie 字段）");
              })
              .catch(function (e) {
                logLocal("  ❌ 抛错: " + (e && e.message ? e.message : e));
                logLocal("  说明：浏览器先丢弃 Cookie 头，再发请求，再被 CORS 拦 — 三重失败");
              });
          });
      })
      .then(function () {
        logLocal("");
        logLocal("══════════ 测试 结论 ══════════");
        logLocal("• 详情 card.json：✅ 浏览器可纯前端 fetch（CDN 开放 CORS，不需 Cookie）");
        logLocal("• 列表 v18/search：");
        logLocal("    1) credentials:'include' 自动带 wb 域 Cookie ── 仅当你这个浏览器登录过 wildberries.ru 才有 Cookie 可发");
        logLocal("    2) headers:{Cookie:'...'} 想带后端那串 Cookie ── ❌ 浏览器禁止，必丢弃");
        logLocal("    3) 即便 Cookie 发出去了，CORS 还会把响应拦下，JS 读不到 ── ❌ 双重墙");
        logLocal("→ 结论：不装插件 + 用户没在【这个浏览器】登录过 wildberries.ru → 列表前端采集 100% 不可行");
        logLocal("→ 即便用户登录过：响应仍被 CORS 拦，仍然不可行");
        logLocal("→ 想纯前端：必须装 chajian 扩展（绕开 CORS + 能读 wb 域 Cookie 池）");
      });
  }

  // ──────── 生命周期 ────────

  function bindOnce() {
    if (state.inited) return;
    state.inited = true;
    var f = function (id, ev, fn) {
      var el = $(id);
      if (el) el.addEventListener(ev, fn);
    };
    f("wb-cwb-enqueue", "click", onEnqueueClick);
    f("wb-cwb-start", "click", onStartClick);
    f("wb-cwb-pause", "click", onPauseClick);
    f("wb-cwb-resume", "click", onResumeClick);
    f("wb-cwb-clear-queue", "click", onClearQueueClick);
    f("wb-cwb-refresh-queue", "click", refreshQueue);
    f("wb-cwb-log-clear", "click", clearLog);
    f("wb-cwb-log-copy", "click", copyLog);
    f("wb-cwb-import-cookie", "click", openCookieModal);
    f("wb-cwb-cookie-save", "click", onCookieSaveClick);
    f("wb-cwb-test-cors", "click", runFrontendCorsTest);
    var inKw = $("wb-cwb-keyword");
    if (inKw) {
      inKw.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter") {
          ev.preventDefault();
          onEnqueueClick();
        }
      });
    }
    var pre = $("wb-cwb-log");
    if (pre) pre.dataset.placeholder = "1";
  }

  function startPolling() {
    if (state.pollTimer) return;
    state.pollTimer = setInterval(function () {
      refreshQueue();
      pollLog();
    }, POLL_MS);
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = 0;
    }
  }

  w.WbCollectWb = {
    activate: function () {
      bindOnce();
      state.mode = detectMode();
      updateModeBadge();
      refreshCookieStatus();
      if (state.mode === "hybrid") {
        hybridRenderJobs();
      } else {
        refreshQueue();
        pollLog();
        startPolling();
      }
    },
    deactivate: function () {
      stopPolling();
    },
  };
})(typeof window !== "undefined" ? window : this);
