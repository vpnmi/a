/**
 * FBS 订单 / 供货单 / 补发 — 对接 /api/wb/fbs/*
 */
(function () {
  "use strict";

  var state = {
    ordersPage: 1,
    ordersTotal: 0,
    suppliesPage: 1,
    suppliesTotal: 0,
    currentSupplyId: "",
    syncPollTimer: null,
  };

  function redirectLogin() {
    if (typeof WbSession !== "undefined") WbSession.clear();
    location.href = "login.html?next=" + encodeURIComponent("fbs-orders.html");
  }

  function authFetch(url, options) {
    return fetch(url, typeof WbSession !== "undefined" ? WbSession.withAuth(options || {}) : options || {});
  }

  function sellerSid() {
    if (typeof WbGlobalShop !== "undefined" && typeof WbGlobalShop.getSellerSid === "function") {
      return (WbGlobalShop.getSellerSid() || "").trim();
    }
    var h = document.getElementById("wb-global-shop-sid");
    return h && h.value ? String(h.value).trim() : "";
  }

  function showMsg(kind, text) {
    var el = document.getElementById("wb-fbs-msg");
    if (!el) return;
    el.className =
      "alert py-2 px-3 small " + (kind === "ok" ? "alert-success" : "alert-danger");
    el.textContent = text || "";
    el.classList.toggle("d-none", !text);
  }

  function esc(s) {
    return typeof WbWebUtils !== "undefined" && WbWebUtils.esc ? WbWebUtils.esc(s) : String(s == null ? "" : s);
  }

  /** WB supplierStatus 枚举 → 界面展示（value 仍为英文） */
  function supplierStatusZh(code) {
    var c = code == null ? "" : String(code).trim();
    var map = {
      new: "新单",
      confirm: "分拣中",
      complete: "配送中",
      cancel: "已取消",
    };
    if (!c) return "—";
    return map[c] ? map[c] + "（" + c + "）" : c;
  }

  /** WB wbStatus 常见值 → 中文简述（未知则原样） */
  function wbStatusZh(code) {
    var c = code == null ? "" : String(code).trim();
    var map = {
      waiting: "待 WB 收货",
      sorted: "WB 已分拣",
      sold: "已售出",
      canceled: "已取消",
      canceled_by_client: "买家拒收取消",
      declined_by_client: "买家限时取消",
      defect: "缺陷取消",
      ready_for_pickup: "待买家自提",
      postponed_delivery: "配送推迟",
      accepted_by_carrier: "承运商已收",
      sent_to_carrier: "已交承运商",
    };
    if (!c) return "—";
    return map[c] ? map[c] + "（" + c + "）" : c;
  }

  function dateStrToUnixStart(dstr) {
    if (!dstr || !String(dstr).trim()) return null;
    var d = new Date(String(dstr) + "T00:00:00");
    var t = Math.floor(d.getTime() / 1000);
    return isNaN(t) ? null : t;
  }

  function dateStrToUnixEnd(dstr) {
    if (!dstr || !String(dstr).trim()) return null;
    var d = new Date(String(dstr) + "T23:59:59");
    var t = Math.floor(d.getTime() / 1000);
    return isNaN(t) ? null : t;
  }

  function downloadBase64File(filename, base64, mime) {
    try {
      var bin = atob(base64);
      var bytes = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      var blob = new Blob([bytes], { type: mime || "application/octet-stream" });
      var url = URL.createObjectURL(blob);
      var a = document.createElement("a");
      a.href = url;
      a.download = filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      showMsg("err", "下载失败: " + (e.message || String(e)));
    }
  }

  function getStickerDims() {
    var v = document.getElementById("wb-fbs-sticker-wh");
    var s = v && v.value ? v.value : "58_40";
    if (s === "40_30") return { width: 40, height: 30 };
    return { width: 58, height: 40 };
  }

  /** 新标签打开 PDF（运单），供用户在浏览器/阅读器里打印 */
  function openPdfInTabForPrint(base64) {
    try {
      var bin = atob(base64);
      var bytes = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      var blob = new Blob([bytes], { type: "application/pdf" });
      var url = URL.createObjectURL(blob);
      var w = window.open(url, "_blank");
      if (!w) {
        URL.revokeObjectURL(url);
        showMsg("err", "请允许弹窗后重试");
        return false;
      }
      return true;
    } catch (e) {
      showMsg("err", "打开 PDF 失败: " + (e.message || String(e)));
      return false;
    }
  }

  /** 新窗口内嵌 PNG 面单并唤起 print（与下载同一贴纸接口数据） */
  function openStickerPngPrintPreview(stickers) {
    var parts = [];
    for (var i = 0; i < stickers.length; i++) {
      var st = stickers[i];
      if (!st || !st.file) continue;
      var oid = st.orderId != null ? st.orderId : i;
      parts.push(
        '<div style="page-break-after:always;text-align:center;padding:8px"><p style="margin:0 0 8px">订单 ' +
          esc(String(oid)) +
          '</p><img src="data:image/png;base64,' +
          st.file +
          '" alt="" style="max-width:100%;height:auto"/></div>'
      );
    }
    if (!parts.length) {
      showMsg("err", "没有可打印的 PNG 面单");
      return;
    }
    var html =
      "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>面单打印</title></head><body>" +
      parts.join("") +
      "<script>window.addEventListener(\"load\",function(){setTimeout(function(){window.print();},200);});<\/script></body></html>";
    var w = window.open("", "_blank");
    if (!w) {
      showMsg("err", "请允许弹窗后重试");
      return;
    }
    w.document.open();
    w.document.write(html);
    w.document.close();
  }

  function getCheckedOrderIds() {
    var tb = document.getElementById("wb-fbs-orders-tbody");
    if (!tb) return [];
    var cbs = tb.querySelectorAll("input.wb-fbs-oid-cb:checked");
    var ids = [];
    for (var i = 0; i < cbs.length; i++) {
      var id = parseInt(String(cbs[i].getAttribute("data-oid") || ""), 10);
      if (!isNaN(id)) ids.push(id);
    }
    return ids;
  }

  function loadOrders() {
    var sid = sellerSid();
    if (!sid) {
      showMsg("err", "请先在侧栏选择店铺");
      return;
    }
    var ps = parseInt(document.getElementById("wb-fbs-page-size").value || "20", 10);
    var st = (document.getElementById("wb-fbs-filter-status").value || "").trim();
    var nm = (document.getElementById("wb-fbs-filter-nm").value || "").trim();
    var sup = (document.getElementById("wb-fbs-filter-supply").value || "").trim();
    var oid = (document.getElementById("wb-fbs-filter-oid").value || "").trim();
    var q =
      "?seller_sid=" +
      encodeURIComponent(sid) +
      "&page=" +
      encodeURIComponent(String(state.ordersPage)) +
      "&page_size=" +
      encodeURIComponent(String(ps));
    if (st) q += "&supplier_status=" + encodeURIComponent(st);
    if (nm) q += "&nm_id=" + encodeURIComponent(nm);
    if (sup) q += "&supply_id=" + encodeURIComponent(sup);
    if (oid) q += "&wb_order_id=" + encodeURIComponent(oid);

    authFetch("/api/wb/fbs/orders/db" + q, {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (!data.ok) {
          showMsg("err", data.error || "加载失败");
          var emptyOrders = document.getElementById("wb-fbs-orders-tbody");
          if (emptyOrders) {
            emptyOrders.innerHTML =
              '<tr><td colspan="5" class="p-0">' +
              '<div class="wb-state wb-state--error wb-state--compact">' +
              '<div class="wb-state__icon" aria-hidden="true">!</div>' +
              '<div class="wb-state__title">加载失败</div>' +
              '<div class="wb-state__desc">' + esc(data.error || "加载失败") + '</div>' +
              '</div></td></tr>';
          }
          return;
        }
        showMsg("", "");
        state.ordersTotal = data.total || 0;
        var sum = document.getElementById("wb-fbs-orders-summary");
        if (sum)
          sum.textContent =
            "本地库 " + state.ordersTotal + " 条 · 第 " + state.ordersPage + " 页";
        var hint = document.getElementById("wb-fbs-orders-page-hint");
        if (hint) {
          var totalP = Math.max(1, Math.ceil(state.ordersTotal / ps));
          hint.textContent = "第 " + state.ordersPage + " / " + totalP + " 页";
        }
        renderOrdersTable(data.items || []);
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showMsg("err", e.message || String(e));
      });
  }

  function renderOrdersTable(items) {
    var tb = document.getElementById("wb-fbs-orders-tbody");
    if (!tb) return;
    if (!items || !items.length) {
      tb.innerHTML =
        '<tr><td colspan="5" class="p-0">' +
        '<div class="wb-state wb-state--empty wb-state--compact">' +
        '<div class="wb-state__icon" aria-hidden="true">○</div>' +
        '<div class="wb-state__title">暂无订单</div>' +
        '<div class="wb-state__desc">当前筛选条件下没有 FBS 订单</div>' +
        '</div></td></tr>';
      var allEmpty = document.getElementById("wb-fbs-orders-check-all");
      if (allEmpty) allEmpty.checked = false;
      return;
    }
    tb.innerHTML = "";
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      var oid = it.wb_order_id;
      var tr = document.createElement("tr");
      var metaStr = "";
      if (it.required_meta != null) {
        try {
          metaStr = JSON.stringify(it.required_meta);
        } catch (e) {
          metaStr = String(it.required_meta);
        }
      }
      var img = it.product_main_image
        ? '<img src="' + esc(it.product_main_image) + '" alt="" class="rounded me-2" style="width:40px;height:40px;object-fit:cover"/>'
        : "";
      var titlePlain = it.product_title
        ? String(it.product_title)
        : String(it.article || "—");
      var title = WbWebUtils.productTitleLinkHtml(titlePlain, it.nm_id);
      tr.innerHTML =
        "<td><input type='checkbox' class='wb-fbs-oid-cb' data-oid='" +
        esc(String(oid)) +
        "'/></td>" +
        "<td>" +
        img +
        "<div class='d-inline-block align-middle'><strong>#" +
        esc(String(oid)) +
        "</strong><br/><span class='text-muted small'>nm " +
        esc(String(it.nm_id != null ? it.nm_id : "—")) +
        " · chrt " +
        esc(String(it.chrt_id != null ? it.chrt_id : "—")) +
        "</span><br/>" +
        title +
        "</div></td>" +
        "<td><span class='small' title='supplierStatus'>卖家: " +
        esc(supplierStatusZh(it.supplier_status)) +
        "</span><br/><span class='small text-muted' title='wbStatus'>WB: " +
        esc(wbStatusZh(it.wb_status)) +
        "</span></td>" +
        "<td class='small'>仓库 " +
        esc(String(it.warehouse_id != null ? it.warehouse_id : "—")) +
        "<br/>" +
        esc(it.supply_id || "—") +
        "</td>" +
        "<td class='small text-break'>" +
        esc(metaStr.slice(0, 200)) +
        (metaStr.length > 200 ? "…" : "") +
        "</td>";
      tb.appendChild(tr);
    }
    var all = document.getElementById("wb-fbs-orders-check-all");
    if (all) all.checked = false;
  }

  function loadSupplies() {
    var sid = sellerSid();
    if (!sid) {
      showMsg("err", "请先在侧栏选择店铺");
      return;
    }
    var openOnly = document.getElementById("wb-fbs-supplies-open-only").checked;
    var ps = 50;
    var q =
      "?seller_sid=" +
      encodeURIComponent(sid) +
      "&page=" +
      state.suppliesPage +
      "&page_size=" +
      ps +
      "&open_only=" +
      (openOnly ? "1" : "0");
    authFetch("/api/wb/fbs/supplies/db" + q, {})
      .then(function (r) {
        if (r.status === 401) {
          redirectLogin();
          return Promise.reject(new Error("401"));
        }
        return r.json();
      })
      .then(function (data) {
        if (!data.ok) {
          showMsg("err", data.error || "加载供货单失败");
          var tbErr = document.getElementById("wb-fbs-supplies-tbody");
          if (tbErr) {
            tbErr.innerHTML =
              '<tr><td colspan="3" class="p-0">' +
              '<div class="wb-state wb-state--error wb-state--compact">' +
              '<div class="wb-state__icon" aria-hidden="true">!</div>' +
              '<div class="wb-state__title">加载失败</div>' +
              '<div class="wb-state__desc">' + esc(data.error || "加载供货单失败") + '</div>' +
              '</div></td></tr>';
          }
          return;
        }
        showMsg("", "");
        state.suppliesTotal = data.total || 0;
        var tb = document.getElementById("wb-fbs-supplies-tbody");
        if (!tb) return;
        if (!(data.items || []).length) {
          tb.innerHTML =
            '<tr><td colspan="3" class="p-0">' +
            '<div class="wb-state wb-state--empty wb-state--compact">' +
            '<div class="wb-state__icon" aria-hidden="true">○</div>' +
            '<div class="wb-state__title">暂无供货单</div>' +
            '<div class="wb-state__desc">当前筛选条件下没有可用供货单</div>' +
            '</div></td></tr>';
          return;
        }
        tb.innerHTML = "";
        var items = data.items || [];
        for (var i = 0; i < items.length; i++) {
          var s = items[i];
          var tr = document.createElement("tr");
          tr.style.cursor = "pointer";
          tr.setAttribute("data-sid", s.supply_id || "");
          tr.innerHTML =
            "<td class='small'>" +
            esc(s.supply_id || "") +
            "</td><td>" +
            esc(s.name || "") +
            "</td><td>" +
            (s.done ? "是" : "否") +
            "</td>";
          tr.addEventListener("click", function () {
            var id = this.getAttribute("data-sid") || "";
            selectSupply(id);
          });
          tb.appendChild(tr);
        }
      })
      .catch(function (e) {
        if (e && e.message === "401") return;
        showMsg("err", e.message || String(e));
      });
  }

  function selectSupply(supplyId) {
    state.currentSupplyId = supplyId || "";
    var cur = document.getElementById("wb-fbs-supply-cur");
    if (cur) cur.textContent = supplyId || "（未选）";
    var sid = sellerSid();
    if (!sid || !supplyId) return;
    authFetch(
      "/api/wb/fbs/supplies/detail?seller_sid=" +
        encodeURIComponent(sid) +
        "&supply_id=" +
        encodeURIComponent(supplyId),
      {}
    )
      .then(function (r) {
        return r.json();
      })
      .then(function (data) {
        var pre = document.getElementById("wb-fbs-supply-detail-pre");
        var oidSpan = document.getElementById("wb-fbs-supply-order-ids");
        if (pre) {
          pre.textContent = data.ok && data.detail ? JSON.stringify(data.detail, null, 1) : data.error || "";
        }
        if (oidSpan) {
          oidSpan.textContent = data.ok && data.order_ids ? data.order_ids.join(", ") : data.order_ids_error || "";
        }
      });
  }

  function stopSyncPoll() {
    if (state.syncPollTimer) {
      clearInterval(state.syncPollTimer);
      state.syncPollTimer = null;
    }
  }

  function pollSyncOnce(runId) {
    authFetch("/api/wb/fbs/sync-status?run_id=" + encodeURIComponent(String(runId)), {})
      .then(function (r) {
        return r.json();
      })
      .then(function (data) {
        if (!data.ok) {
          showMsg("err", data.error || "查询失败");
          stopSyncPoll();
          return;
        }
        var note =
          "任务 " +
          runId +
          " · 运行中=" +
          data.running +
          " · 拉取=" +
          data.fetched_count +
          " · 写入=" +
          data.upsert_count +
          " · 状态=" +
          data.status +
          " " +
          (data.note || "");
        showMsg(data.running ? "ok" : data.status === "done" ? "ok" : "err", note);
        if (!data.running) {
          stopSyncPoll();
          loadOrders();
        }
      });
  }

  function postJson(path, body) {
    return authFetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).then(function (r) {
      if (r.status === 401) {
        redirectLogin();
        return Promise.reject(new Error("401"));
      }
      return r.json();
    });
  }

  function bind() {
    document.getElementById("wb-fbs-orders-reload").addEventListener("click", function () {
      loadOrders();
    });
    document.getElementById("wb-fbs-sync-new").addEventListener("click", function () {
      var sid = sellerSid();
      if (!sid) return showMsg("err", "请选择店铺");
      postJson("/api/wb/fbs/orders/sync-new", { seller_sid: sid }).then(function (data) {
        if (!data.ok) showMsg("err", data.error || "失败");
        else {
          showMsg("ok", "同步新单完成，写入 " + (data.upserted || 0) + " 条");
          loadOrders();
        }
      });
    });
    document.getElementById("wb-fbs-sync-range").addEventListener("click", function () {
      var sid = sellerSid();
      if (!sid) return showMsg("err", "请选择店铺");
      var df = dateStrToUnixStart(document.getElementById("wb-fbs-range-from").value);
      var dt = dateStrToUnixEnd(document.getElementById("wb-fbs-range-to").value);
      var body = { seller_sid: sid };
      if (df != null) body.date_from_ts = df;
      if (dt != null) body.date_to_ts = dt;
      postJson("/api/wb/fbs/orders/sync-range", body).then(function (data) {
        if (!data.ok) showMsg("err", data.error || "失败");
        else {
          document.getElementById("wb-fbs-sync-run-id").value = String(data.run_id || "");
          showMsg("ok", "区间同步已启动，任务编号=" + data.run_id);
          stopSyncPoll();
          state.syncPollTimer = setInterval(function () {
            pollSyncOnce(data.run_id);
          }, 2500);
          pollSyncOnce(data.run_id);
        }
      });
    });
    document.getElementById("wb-fbs-sync-poll").addEventListener("click", function () {
      var runId = parseInt(document.getElementById("wb-fbs-sync-run-id").value.trim(), 10);
      if (isNaN(runId)) return showMsg("err", "请填写同步任务编号");
      pollSyncOnce(runId);
    });
    document.getElementById("wb-fbs-status-refresh").addEventListener("click", function () {
      var ids = getCheckedOrderIds();
      if (!ids.length) return showMsg("err", "请勾选订单");
      var sid = sellerSid();
      if (!sid) return;
      postJson("/api/wb/fbs/orders/status-refresh", { seller_sid: sid, order_ids: ids }).then(function (data) {
        if (!data.ok) showMsg("err", data.error || "失败");
        else {
          showMsg("ok", "已更新 " + (data.updated || 0) + " 条本地状态");
          loadOrders();
        }
      });
    });
    document.getElementById("wb-fbs-cancel-sel").addEventListener("click", function () {
      var ids = getCheckedOrderIds();
      if (!ids.length) return showMsg("err", "请勾选订单");
      var sid = sellerSid();
      if (!sid) return;
      if (!confirm("确认取消订单 " + ids.join(", ") + " ?")) return;
      var p = Promise.resolve();
      ids.forEach(function (oid) {
        p = p.then(function () {
          return postJson("/api/wb/fbs/orders/cancel", { seller_sid: sid, order_id: oid }).then(
            function (data) {
              if (!data.ok) throw new Error(data.error || "取消失败");
            }
          );
        });
      });
      p.then(function () {
        showMsg("ok", "已提交取消请求");
        loadOrders();
      }).catch(function (e) {
        showMsg("err", e.message || String(e));
      });
    });
    document.getElementById("wb-fbs-stickers-png").addEventListener("click", function () {
      var ids = getCheckedOrderIds();
      if (!ids.length) return showMsg("err", "请勾选订单");
      var sid = sellerSid();
      if (!sid) return;
      var dim = getStickerDims();
      postJson("/api/wb/fbs/orders/stickers", {
        seller_sid: sid,
        order_ids: ids,
        type: "png",
        width: dim.width,
        height: dim.height,
      }).then(function (data) {
        if (!data.ok) return showMsg("err", data.error || "失败");
        var stickers = data.stickers || [];
        for (var i = 0; i < stickers.length; i++) {
          var st = stickers[i];
          var fid = st.orderId != null ? st.orderId : i;
          if (st.file) downloadBase64File("fbs_order_" + fid + ".png", st.file, "image/png");
        }
        if (!stickers.length)
          showMsg("err", "未返回贴纸（订单可能未到「分拣中/配送中」状态，接口要求 confirm 或 complete）");
        else showMsg("ok", "已尝试下载 " + stickers.length + " 张 PNG 图片");
      });
    });
    document.getElementById("wb-fbs-stickers-png-print").addEventListener("click", function () {
      var ids = getCheckedOrderIds();
      if (!ids.length) return showMsg("err", "请勾选订单");
      var sid = sellerSid();
      if (!sid) return;
      var dim = getStickerDims();
      postJson("/api/wb/fbs/orders/stickers", {
        seller_sid: sid,
        order_ids: ids,
        type: "png",
        width: dim.width,
        height: dim.height,
      }).then(function (data) {
        if (!data.ok) return showMsg("err", data.error || "失败");
        var stickers = data.stickers || [];
        if (!stickers.length) {
          showMsg("err", "未返回贴纸（订单可能未到「分拣中/配送中」状态，接口要求 confirm 或 complete）");
          return;
        }
        openStickerPngPrintPreview(stickers);
        showMsg("ok", "已打开打印预览窗口");
      });
    });
    document.getElementById("wb-fbs-stickers-cb").addEventListener("click", function () {
      var ids = getCheckedOrderIds();
      if (!ids.length) return showMsg("err", "请勾选订单");
      var sid = sellerSid();
      if (!sid) return;
      postJson("/api/wb/fbs/orders/stickers-cross-border", { seller_sid: sid, order_ids: ids }).then(
        function (data) {
          if (!data.ok) return showMsg("err", data.error || "失败");
          var stickers = data.stickers || [];
          var n = 0;
          for (var i = 0; i < stickers.length; i++) {
            var st = stickers[i];
            if (st.status === "ready" && st.file) {
              var fid = st.orderId != null ? st.orderId : i;
              downloadBase64File("fbs_cb_" + fid + ".pdf", st.file, "application/pdf");
              n++;
            }
          }
          showMsg(
            n ? "ok" : "err",
            n ? "已下载 " + n + " 个 PDF" : "贴纸未生成（状态：待运单号 awaitingTrackNumber），请稍后再试"
          );
        }
      );
    });
    document.getElementById("wb-fbs-stickers-cb-open").addEventListener("click", function () {
      var ids = getCheckedOrderIds();
      if (!ids.length) return showMsg("err", "请勾选订单");
      var sid = sellerSid();
      if (!sid) return;
      postJson("/api/wb/fbs/orders/stickers-cross-border", { seller_sid: sid, order_ids: ids }).then(
        function (data) {
          if (!data.ok) return showMsg("err", data.error || "失败");
          var stickers = data.stickers || [];
          var toOpen = [];
          for (var i = 0; i < stickers.length; i++) {
            var st = stickers[i];
            if (st.status === "ready" && st.file) toOpen.push(st.file);
          }
          if (!toOpen.length) {
            showMsg("err", "贴纸未生成（状态：待运单号 awaitingTrackNumber），请稍后再试");
            return;
          }
          toOpen.forEach(function (b64, idx) {
            setTimeout(function () {
              openPdfInTabForPrint(b64);
            }, idx * 400);
          });
          showMsg(
            "ok",
            "正在打开 " +
              toOpen.length +
              " 个 PDF… 若只弹出一张，请在浏览器设置里允许本站多标签弹窗，或对订单分批操作"
          );
        }
      );
    });
    document.getElementById("wb-fbs-meta-sel").addEventListener("click", function () {
      var ids = getCheckedOrderIds();
      if (!ids.length) return showMsg("err", "请勾选订单");
      var sid = sellerSid();
      if (!sid) return;
      postJson("/api/wb/fbs/orders/meta", { seller_sid: sid, order_ids: ids }).then(function (data) {
        var dump = document.getElementById("wb-fbs-meta-dump");
        if (!data.ok) {
          if (dump) dump.classList.add("d-none");
          showMsg("err", data.error || "失败");
          return;
        }
        if (dump) {
          dump.textContent = JSON.stringify(data.orders || [], null, 2);
          dump.classList.remove("d-none");
        }
        showMsg("ok", "元数据见下方");
      });
    });
    document.getElementById("wb-fbs-orders-check-all").addEventListener("change", function () {
      var c = this.checked;
      var tb = document.getElementById("wb-fbs-orders-tbody");
      if (!tb) return;
      var boxes = tb.querySelectorAll("input.wb-fbs-oid-cb");
      for (var i = 0; i < boxes.length; i++) boxes[i].checked = c;
    });
    document.getElementById("wb-fbs-orders-prev").addEventListener("click", function () {
      if (state.ordersPage > 1) {
        state.ordersPage--;
        loadOrders();
      }
    });
    document.getElementById("wb-fbs-orders-next").addEventListener("click", function () {
      var ps = parseInt(document.getElementById("wb-fbs-page-size").value || "20", 10);
      var totalP = Math.max(1, Math.ceil(state.ordersTotal / ps));
      if (state.ordersPage < totalP) {
        state.ordersPage++;
        loadOrders();
      }
    });

    document.getElementById("wb-fbs-supplies-reload").addEventListener("click", loadSupplies);
    document.getElementById("wb-fbs-supplies-open-only").addEventListener("change", function () {
      state.suppliesPage = 1;
      loadSupplies();
    });
    document.getElementById("wb-fbs-supplies-sync").addEventListener("click", function () {
      var sid = sellerSid();
      if (!sid) return;
      postJson("/api/wb/fbs/supplies/sync", { seller_sid: sid }).then(function (data) {
        if (!data.ok) showMsg("err", data.error || "失败");
        else {
          showMsg("ok", "供货单已同步 " + (data.upserted || 0) + " 条");
          loadSupplies();
        }
      });
    });
    document.getElementById("wb-fbs-supply-create").addEventListener("click", function () {
      var name = prompt("供货单名称", "供货单 " + new Date().toISOString().slice(0, 16).replace("T", " "));
      if (!name) return;
      var sid = sellerSid();
      if (!sid) return;
      postJson("/api/wb/fbs/supplies/create", { seller_sid: sid, name: name }).then(function (data) {
        if (!data.ok) showMsg("err", data.error || "失败");
        else {
          showMsg("ok", "已创建 " + (data.supply_id || ""));
          state.currentSupplyId = data.supply_id || "";
          var cur = document.getElementById("wb-fbs-supply-cur");
          if (cur) cur.textContent = state.currentSupplyId;
          loadSupplies();
        }
      });
    });
    document.getElementById("wb-fbs-supply-add-checked").addEventListener("click", function () {
      var ids = getCheckedOrderIds();
      if (!ids.length) return showMsg("err", "请先在「订单」页勾选订单");
      var sup = state.currentSupplyId;
      if (!sup) return showMsg("err", "请先选择供货单");
      var sid = sellerSid();
      if (!sid) return;
      postJson("/api/wb/fbs/supplies/add-orders", {
        seller_sid: sid,
        supply_id: sup,
        order_ids: ids,
      }).then(function (data) {
        if (!data.ok) showMsg("err", data.error || "失败");
        else {
          showMsg("ok", "已提交加单（若 409 请查看错误信息）");
          selectSupply(sup);
          loadOrders();
        }
      });
    });
    document.getElementById("wb-fbs-supply-deliver").addEventListener("click", function () {
      var sup = state.currentSupplyId;
      if (!sup) return showMsg("err", "请选择供货单");
      var sid = sellerSid();
      if (!sid) return;
      if (!confirm("确认对本供货单提交交货？关闭后无法再向其中加单。\n" + sup)) return;
      postJson("/api/wb/fbs/supplies/deliver", { seller_sid: sid, supply_id: sup }).then(function (data) {
        if (!data.ok) showMsg("err", data.error || "失败");
        else {
          showMsg("ok", "已交货");
          loadSupplies();
          selectSupply(sup);
        }
      });
    });
    document.getElementById("wb-fbs-supply-barcode").addEventListener("click", function () {
      var sup = state.currentSupplyId;
      if (!sup) return showMsg("err", "请选择供货单");
      var sid = sellerSid();
      if (!sid) return;
      authFetch(
        "/api/wb/fbs/supplies/barcode?seller_sid=" +
          encodeURIComponent(sid) +
          "&supply_id=" +
          encodeURIComponent(sup) +
          "&type=png",
        {}
      )
        .then(function (r) {
          return r.json();
        })
        .then(function (data) {
          if (!data.ok) showMsg("err", data.error || "失败");
          else if (data.file) {
            downloadBase64File("supply_" + sup + "_barcode.png", data.file, "image/png");
            showMsg("ok", "已下载条码图");
          } else showMsg("err", "无条码数据（一般需在提交交货后才可获取）");
        });
    });
    document.getElementById("wb-fbs-trbx-reload").addEventListener("click", function () {
      var sup = state.currentSupplyId;
      if (!sup) return showMsg("err", "请选择供货单");
      var sid = sellerSid();
      if (!sid) return;
      authFetch(
        "/api/wb/fbs/supplies/trbx?seller_sid=" +
          encodeURIComponent(sid) +
          "&supply_id=" +
          encodeURIComponent(sup),
        {}
      )
        .then(function (r) {
          return r.json();
        })
        .then(function (data) {
          var host = document.getElementById("wb-fbs-trbx-list");
          if (!data.ok || !host) return showMsg("err", data.error || "失败");
          host.innerHTML = "";
          var rows = data.trbxes || [];
          for (var i = 0; i < rows.length; i++) {
            var id = rows[i].id || rows[i].trbxId || "";
            var lab = document.createElement("label");
            lab.className = "d-block small";
            lab.innerHTML =
              "<input type='checkbox' class='wb-fbs-trbx-cb me-1' data-tid='" +
              esc(String(id)) +
              "'/>" +
              esc(String(id));
            host.appendChild(lab);
          }
          showMsg("ok", "共 " + rows.length + " 个包装箱");
        });
    });
    document.getElementById("wb-fbs-trbx-add").addEventListener("click", function () {
      var sup = state.currentSupplyId;
      if (!sup) return showMsg("err", "请选择供货单");
      var sid = sellerSid();
      if (!sid) return;
      var am = parseInt(document.getElementById("wb-fbs-trbx-amount").value || "1", 10);
      postJson("/api/wb/fbs/supplies/trbx/add", {
        seller_sid: sid,
        supply_id: sup,
        amount: am,
      }).then(function (data) {
        if (!data.ok) showMsg("err", data.error || "失败");
        else showMsg("ok", "已添加 " + (data.trbx_ids || []).join(", "));
      });
    });
    document.getElementById("wb-fbs-trbx-stickers").addEventListener("click", function () {
      var sup = state.currentSupplyId;
      if (!sup) return showMsg("err", "请选择供货单");
      var sid = sellerSid();
      if (!sid) return;
      var cbs = document.querySelectorAll(".wb-fbs-trbx-cb:checked");
      var tids = [];
      for (var i = 0; i < cbs.length; i++) {
        var t = cbs[i].getAttribute("data-tid");
        if (t) tids.push(t);
      }
      if (!tids.length) return showMsg("err", "请列出箱子并勾选");
      postJson("/api/wb/fbs/supplies/trbx/stickers", {
        seller_sid: sid,
        supply_id: sup,
        trbx_ids: tids,
        type: "png",
      }).then(function (data) {
        if (!data.ok) return showMsg("err", data.error || "失败");
        var stickers = data.stickers || [];
        for (var j = 0; j < stickers.length; j++) {
          if (stickers[j].file)
            downloadBase64File("trbx_" + j + ".png", stickers[j].file, "image/png");
        }
        showMsg("ok", "共生成 " + stickers.length + " 张箱贴");
      });
    });

    document.getElementById("wb-fbs-sup-prev").addEventListener("click", function () {
      if (state.suppliesPage > 1) {
        state.suppliesPage--;
        loadSupplies();
      }
    });
    document.getElementById("wb-fbs-sup-next").addEventListener("click", function () {
      state.suppliesPage++;
      loadSupplies();
    });

    document.getElementById("wb-fbs-reship-load").addEventListener("click", function () {
      var sid = sellerSid();
      if (!sid) return;
      authFetch("/api/wb/fbs/reshipment?seller_sid=" + encodeURIComponent(sid), {})
        .then(function (r) {
          return r.json();
        })
        .then(function (data) {
          var tb = document.getElementById("wb-fbs-reship-tbody");
          if (!tb) return;
          tb.innerHTML = "";
          if (!data.ok) return showMsg("err", data.error || "失败");
          var rows = data.orders || [];
          for (var i = 0; i < rows.length; i++) {
            var rr = rows[i];
            var tr = document.createElement("tr");
            tr.innerHTML =
              "<td>" +
              esc(String(rr.supplyID != null ? rr.supplyID : rr.supplyId || "")) +
              "</td><td>" +
              esc(String(rr.orderID != null ? rr.orderID : rr.orderId || "")) +
              "</td>";
            tb.appendChild(tr);
          }
          showMsg("ok", "共 " + rows.length + " 条");
        });
    });

    document.addEventListener("wb-global-shop-change", function () {
      state.ordersPage = 1;
      state.suppliesPage = 1;
      loadOrders();
      loadSupplies();
    });
  }

  function start() {
    bind();
    if (typeof WbGlobalShop !== "undefined" && typeof WbGlobalShop.whenReady === "function") {
      WbGlobalShop.whenReady(function () {
        loadOrders();
        loadSupplies();
      });
    } else {
      setTimeout(function () {
        loadOrders();
        loadSupplies();
      }, 500);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();

