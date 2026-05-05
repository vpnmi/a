/**
 * 「发布失败」列表跨页同步（与 collected-products.js 中 publishFailedByNm 结构一致）
 * 供采集列表与编辑页共用 sessionStorage，避免编辑页「保存并发布」失败后回到列表看不到记录。
 */
(function (global) {
  "use strict";

  var KEY = "wb_publish_failed_session_v1";

  function normalizeFailReason(raw) {
    if (raw == null) return "发布失败";
    if (typeof raw === "string") {
      var s = raw.trim();
      return s || "发布失败";
    }
    if (typeof raw === "object") {
      try {
        if (raw.error) return String(raw.error).trim() || "发布失败";
        if (raw.message) return String(raw.message).trim() || "发布失败";
        return JSON.stringify(raw);
      } catch (e) {
        return "发布失败";
      }
    }
    return String(raw);
  }

  function readAll() {
    try {
      var raw = sessionStorage.getItem(KEY);
      if (!raw) return {};
      var o = JSON.parse(raw);
      return o && typeof o === "object" ? o : {};
    } catch (e) {
      return {};
    }
  }

  function writeAll(map) {
    try {
      sessionStorage.setItem(KEY, JSON.stringify(map && typeof map === "object" ? map : {}));
    } catch (e) {}
  }

  /**
   * @param {Object} map nm_id 字符串键 -> 行对象
   * @param {Array} nmIds
   * @param {*} reason
   * @param {Object=} rowHint 合并到每条（如 title、thumb）
   */
  function mergeIntoMap(map, nmIds, reason, rowHint) {
    var reasonText = normalizeFailReason(reason);
    var m = map && typeof map === "object" ? map : {};
    (nmIds || []).forEach(function (x) {
      var n = parseInt(String(x), 10);
      if (isNaN(n) || n <= 0) return;
      var key = String(n);
      var base = m[key] || { nm_id: n, title: "nm_id " + n };
      m[key] = Object.assign({}, base, rowHint || {}, {
        nm_id: n,
        fail_reason: reasonText,
        failed_at: new Date().toLocaleString(),
      });
    });
    return m;
  }

  function recordFailure(nmIds, reason, rowHint) {
    var map = readAll();
    mergeIntoMap(map, nmIds, reason, rowHint);
    writeAll(map);
  }

  function removeNmIds(nmIds) {
    var map = readAll();
    (nmIds || []).forEach(function (x) {
      var n = parseInt(String(x), 10);
      if (isNaN(n) || n <= 0) return;
      delete map[String(n)];
    });
    writeAll(map);
  }

  global.WbPublishFailedSession = {
    readAll: readAll,
    writeAll: writeAll,
    normalizeFailReason: normalizeFailReason,
    recordFailure: recordFailure,
    removeNmIds: removeNmIds,
    mergeIntoMap: mergeIntoMap,
  };
})(typeof window !== "undefined" ? window : this);
