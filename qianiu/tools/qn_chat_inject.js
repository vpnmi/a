// === 千牛 chat F12 桥 v3 ===
// 粘到聊天窗 console (alires-webui/web_chat*/recent.html?debug=true)
// 配套: tools/qn_ws_bridge.py / sidebar bridge_listener
//
// v3 改动(稳定性):
//   - 5s 心跳,Python 端 15s 收不到 → 判定 bridge 死
//   - imsdk.on(onReceiveNewMsg) 优先,DOM MutationObserver 兜底,**双 buffer 全推**
//   - 全消息类型(文本 / 图片 / 卡片 / 表情 / 系统)都抓,带 class 识别
//   - 全局 msgid 集合(不按 buyer 名 dedup),不同 buyer 同时来不丢
//   - JS 死亡前 best-effort 通知 Python(beforeunload)
//   - 报错/异常上报,console 看得到

(function () {
  // 清理旧版
  try {
    if (window.__qnBridge) {
      try { window.__qnBridge.heartbeatTimer && clearInterval(window.__qnBridge.heartbeatTimer); } catch (e) {}
      try { window.__qnBridge.ws && window.__qnBridge.ws.close(1000, "v3 takeover"); } catch (e) {}
      try { window.__qnBridge.observer && window.__qnBridge.observer.disconnect(); } catch (e) {}
      try { window.__qnBridge.imsdkOff && window.__qnBridge.imsdkOff(); } catch (e) {}
    }
  } catch (e) {}

  const STATE = {
    ws: null,
    observer: null,
    imsdkOff: null,
    seenMsgIds: new Set(),     // 全局 msgid,seed 时 + 后续每条都加
    reconnectTimer: null,
    receiveSubscribed: false,
    heartbeatTimer: null,
    bornAt: Date.now(),
    lastInboundAt: 0,
  };
  window.__qnBridge = STATE;

  function VERSION() { return "v3"; }

  // ---------- 消息 type 识别 ----------
  function classifyMsg(node) {
    const cls = (node.className || '') + ' ' + [...node.querySelectorAll('*')].slice(0, 8).map(e => e.className || '').join(' ');
    if (/msg-img|imui-msg-image|image-msg/i.test(cls)) return 'image';
    if (/msg-emo|emoji|imui-msg-emo/i.test(cls)) return 'emoji';
    if (/dx-card|J_dxCard|dx_/i.test(cls)) return 'card';
    if (/msg-voice|imui-msg-voice|audio/i.test(cls)) return 'voice';
    if (/msg-sys|system-msg|imui-msg-sys/i.test(cls)) return 'system';
    if (/file|attach/i.test(cls)) return 'file';
    return 'text';
  }

  // ---------- DOM 扫描 ----------
  function scanMsgs() {
    const list = document.getElementById('J_msg_list');
    if (!list) return [];
    return [...list.querySelectorAll('.J_msg')].map(m => {
      // 文本节点候选,优先级从具体到通用
      const txtEl = m.querySelector('.msg-body-text')
                 || m.querySelector('.imui-msg-content')
                 || m.querySelector('.imui-msg-text');
      const text = txtEl ? (txtEl.innerText || '').trim()
                         : (m.innerText || '').replace(/^\s*\d+:\d+\s*/, '').trim().slice(0, 500);
      // 抓图片 URL(image / emoji / 卡片 都可能带 <img>)
      const imgEl = m.querySelector('img');
      const imgUrl = imgEl ? (imgEl.currentSrc || imgEl.src || '').trim() : '';
      // 抓链接 URL — 商品 / 订单 / 任意 <a> 链接,直接读 href 属性,
      // 不依赖 innerText(避免千牛某版本只渲染部分 URL 文本时被截)
      const linkEl = m.querySelector('a.imui-msg-link, a.safe-link, a[href]');
      const linkUrl = linkEl ? (linkEl.getAttribute('href') || '').trim() : '';
      // 如果是链接消息,把完整 URL 拼回 text(防 innerText 截断)
      let outText = text;
      if (linkUrl && (!outText || outText.length < linkUrl.length || /\.\.\.$/.test(outText))) {
        outText = linkUrl;
      }
      // 提取淘宝商品 itemId(URL 里 ?id= 或 &id= 后面的数字串)
      let itemId = '';
      if (linkUrl) {
        const im = linkUrl.match(/[?&]id=(\d{8,})/);  // 至少 8 位数字过滤掉 fake id
        if (im) itemId = im[1];
      }
      return {
        id: m.dataset.messageid,
        clientId: m.dataset.clientid,
        inbound: m.classList.contains('imui-msg-l'),
        fromnick: m.dataset.fromnick,
        tonick: m.dataset.tonick,
        ts: +m.dataset.sendtime || 0,
        targetId: m.dataset.targetid,
        targetType: m.dataset.targettype,
        type: linkUrl ? 'link' : classifyMsg(m),
        text: outText,
        imgUrl: imgUrl,
        linkUrl: linkUrl,
        itemId: itemId,
      };
    });
  }

  function activeBuyer() {
    const c = window._conversationId || {};
    return {
      nick: c.nick,
      targetId: c.targetId,
      ccode: c.ccode,
      bizType: c.bizType,
      ctype: c.ctype,
      targetType: c.targetType
    };
  }

  // 推送新消息(带去重 + 日志)
  function pushFresh(reason) {
    const cur = scanMsgs();
    const fresh = cur.filter(m => m.id && !STATE.seenMsgIds.has(m.id));
    if (fresh.length === 0) return;
    fresh.forEach(m => STATE.seenMsgIds.add(m.id));
    STATE.lastInboundAt = Date.now();
    if (STATE.ws && STATE.ws.readyState === 1) {
      try {
        STATE.ws.send(JSON.stringify({ type: 'event', name: 'newMessage', data: fresh, reason }));
      } catch (e) { console.warn('[bridge] send newMessage 失败:', e); }
    }
    fresh.forEach(m => {
      const arrow = m.inbound ? '<-' : '->';
      const color = m.inbound ? '#0a0' : '#08c';
      console.log(`%c[bridge] ${reason} ${arrow} [${m.type}] ${m.fromnick}: ${(m.text || '<no-text>').slice(0, 80)}`, `color:${color}`);
    });
  }

  // 会话缓存:nick → {ccode, targetId, targetType, bizType, ctype}
  // 切对话事件触发时往里写,scanBuyer 用 nick 查 ccode 调 GetLocalHisMsg
  STATE.convCache = {};
  function _cacheConv(c) {
    try {
      if (c && c.nick && c.ccode) {
        STATE.convCache[c.nick] = {
          ccode: c.ccode, targetId: c.targetId, targetType: c.targetType,
          bizType: c.bizType, ctype: c.ctype,
        };
      }
    } catch (e) {}
  }

  // ---------- imsdk 事件订阅 ----------
  function subscribeImsdkEvents() {
    if (!window.imsdk || typeof imsdk.on !== 'function') {
      console.warn('[bridge] imsdk.on 不可用,只走 MutationObserver');
      return;
    }
    if (STATE.receiveSubscribed) return;
    try {
      const onReceive = function () { setTimeout(() => pushFresh('imsdk.onReceiveNewMsg'), 50); };
      const onSend    = function () { setTimeout(() => pushFresh('imsdk.onSendNewMsg'), 50); };
      const onConvChg = function (conv) {
        _cacheConv(conv);   // 把切到的 buyer 的 ccode 缓存起来,scanBuyer 反查用
        // 切换 buyer 后 #J_msg_list 会被销毁重建,observer 必须重连
        setTimeout(() => {
          startObserver();
          pushFresh('conv-change');
        }, 200);
      };
      imsdk.on('im.singlemsg.onReceiveNewMsg', onReceive);
      imsdk.on('im.singlemsg.onSendNewMsg', onSend);
      try { imsdk.on('im.uiutil.onConversationChange', onConvChg); } catch (e) {}
      // 当前激活买家先入 cache
      _cacheConv(activeBuyer());
      STATE.imsdkOff = function () {
        try { imsdk.off && imsdk.off('im.singlemsg.onReceiveNewMsg', onReceive); } catch (e) {}
        try { imsdk.off && imsdk.off('im.singlemsg.onSendNewMsg', onSend); } catch (e) {}
        try { imsdk.off && imsdk.off('im.uiutil.onConversationChange', onConvChg); } catch (e) {}
      };
      STATE.receiveSubscribed = true;
      console.log('%c[bridge] imsdk 事件订阅 OK (recv/send/conv-change + convCache)', 'color:#0a0');
    } catch (e) {
      console.warn('[bridge] imsdk.on 订阅失败:', e);
    }
  }

  // ---------- imsdk.invoke 包装(callback → Promise)----------
  // 千牛真实调用签名(从 hook 实证):invoke(fnString, paramObj, successCb, failureCb)
  // 第 5 个 timeout 参数会让 SDK 处理变慢甚至卡死,**不传**(超时由 Python 端 wait_for 管)
  function imsdkInvoke(fn, param) {
    return new Promise((resolve, reject) => {
      try {
        imsdk.invoke(fn, param || {}, (r) => resolve(r), (e) => reject(e));
      } catch (err) {
        reject(err);
      }
    });
  }
  // 暴露成全局 — Python eval 间接 eval 运行在 global,需要这个全局名
  window.__qnImsdkInvoke = imsdkInvoke;

  // ---------- hook imsdk.invoke 记录千牛自己调用的真实 (fn, param) ----------
  // 用于探查千牛源码用什么 param shape 调 GetLocalHisMsg / SendMsg
  // FIX: 之前 FIFO 80 条会被 GetSmartAssistantStatus spam 淘汰掉关键 fn 记录
  // 改成按 fn 名 dedup,只保留每个 fn 的 first param shape(永久保留,不淘汰)
  STATE.invokeShapesByFn = {};       // {fn: {paramJson, ts}}
  try {
    if (!imsdk.__qnHooked) {
      const origInvoke = imsdk.invoke.bind(imsdk);
      imsdk.invoke = function (...args) {
        try {
          const fn = (typeof args[0] === 'string') ? args[0]
                   : (args[0] && args[0].fn) || '<unknown>';
          const param = (typeof args[0] === 'string') ? args[1] : (args[0] && args[0].param);
          if (!STATE.invokeShapesByFn[fn]) {
            STATE.invokeShapesByFn[fn] = {
              paramJson: (() => {
                try { return JSON.stringify(param, (_, v) => typeof v === 'function' ? '[fn]' : v); }
                catch (e) { return '<unserializable>'; }
              })(),
              ts: Date.now(),
            };
          }
        } catch (e) {}
        return origInvoke.apply(imsdk, args);
      };
      imsdk.__qnHooked = true;
      console.log('%c[bridge] imsdk.invoke hooked (按 fn dedup 记录)', 'color:#0a0');
    }
  } catch (e) { console.warn('[bridge] hook invoke 失败:', e); }

  // ---------- DOM MutationObserver(兜底)----------
  function startObserver() {
    if (STATE.observer) try { STATE.observer.disconnect(); } catch (e) {}
    const list = document.getElementById('J_msg_list');
    if (!list) {
      console.warn('[bridge] 找不到 #J_msg_list (是否在 chat 历史视图?)');
      return;
    }
    // seed 把现存的所有 msgid 都装,以后只推真新的
    scanMsgs().forEach(m => m.id && STATE.seenMsgIds.add(m.id));
    STATE.observer = new MutationObserver(() => {
      try { pushFresh('dom-mutation'); }
      catch (e) { console.warn('[bridge] mutation handler err', e); }
    });
    STATE.observer.observe(list, { childList: true, subtree: true });
    console.log(`[bridge] observer 起跑 seed=${STATE.seenMsgIds.size}`);
  }

  // ---------- 心跳 ----------
  function startHeartbeat() {
    if (STATE.heartbeatTimer) clearInterval(STATE.heartbeatTimer);
    STATE.heartbeatTimer = setInterval(() => {
      if (STATE.ws && STATE.ws.readyState === 1) {
        try {
          STATE.ws.send(JSON.stringify({
            type: 'event', name: 'heartbeat',
            data: {
              ts: Date.now(),
              uptime: Date.now() - STATE.bornAt,
              seenIds: STATE.seenMsgIds.size,
              loc: location.href,
              buyer: activeBuyer(),
              observerAlive: !!STATE.observer,
              imsdkSub: STATE.receiveSubscribed,
            }
          }));
        } catch (e) {}
      }
    }, 5000);
  }

  // ---------- request handler (Python -> JS) ----------
  async function handle(req) {
    const { id, action } = req;
    try {
      let data;
      if (action === 'scan') data = scanMsgs();
      else if (action === 'buyer') data = activeBuyer();
      else if (action === 'health') data = {
        version: VERSION(),
        uptime: Date.now() - STATE.bornAt,
        seenIds: STATE.seenMsgIds.size,
        observerAlive: !!STATE.observer,
        imsdkSub: STATE.receiveSubscribed,
        lastInboundAt: STATE.lastInboundAt,
      };
      else if (action === 'eval') {
        let r = (0, eval)(req.code);
        // await Promise(让 Python 能直接调 imsdk.invoke 这种 callback→Promise 包装的 async 调用)
        if (r && typeof r.then === 'function') {
          try { r = await r; }
          catch (e) { r = { __promise_rejected: true, err: JSON.stringify(e) || String(e) }; }
        }
        try {
          data = JSON.parse(JSON.stringify(r, (_, v) => {
            if (typeof v === 'function') return '[fn ' + (v.name || 'anon') + ']';
            return v;
          }));
        } catch (e) { data = String(r); }
      }
      else if (action === 'sendMsg') {
        // 通过 imsdk.invoke 千牛底层频道发消息(免 UIA 输入框/按钮)
        // 千牛真实调用用 'cid' key(从 IsOverseaUser hook 抓到的实证)
        const content = (req.content || '').toString();
        if (!content) throw new Error('sendMsg: content required');
        const buyerNick = (req.buyer || '').toString();
        let conv = null;
        if (buyerNick && STATE.convCache[buyerNick]) {
          conv = STATE.convCache[buyerNick];
        } else {
          conv = activeBuyer();
        }
        const cid = conv && conv.ccode;     // 'ccode' from window._conversationId,等价于发出去的 'cid'
        if (!cid) throw new Error('no cid for buyer (convCache 没有该买家,先切一次对话让它入 cache)');

        // 候选频道名 — 用 cid 不是 ccode
        const fnCandidates = [
          'im.singlemsg.SendMsg',
          'im.singlemsg.SendNewMsg',
          'im.singlemsg.Send',
          'im.bizutil.SendMsg',
        ];
        const paramShapes = [
          { cid: cid, content: content, msgType: 'text' },
          { cid: cid, content: { text: content }, msgType: 'text' },
          { cid: cid, text: content },
          { cid: cid, msg: { type: 'text', content: content } },
        ];
        let lastErr = '';
        let okFn = null, okShape = null;
        outer:
        for (const fn of fnCandidates) {
          for (const param of paramShapes) {
            try {
              await imsdkInvoke(fn, param);
              okFn = fn; okShape = Object.keys(param).join(',');
              console.log(`%c[bridge] ✓ imsdk.invoke ${fn} shape=[${okShape}] sent`, 'color:#0a0', content.slice(0, 50));
              break outer;
            } catch (e) {
              lastErr = (typeof e === 'string') ? e : (JSON.stringify(e) || String(e));
            }
          }
        }
        if (!okFn) throw new Error('imsdk.invoke send 全部失败,last err: ' + lastErr);
        data = { ok: true, fn: okFn, shape: okShape, cid: cid };
      }
      else if (action === 'scanBuyer') {
        // 反查指定 buyer 最近 N 条消息(免切对话)— 用 cid
        const buyerNick = (req.buyer || '').toString();
        const count = +req.count || 10;
        if (!buyerNick) throw new Error('scanBuyer: buyer required');
        let conv = STATE.convCache[buyerNick];
        if (!conv) {
          const ab = activeBuyer();
          if (ab && ab.nick === buyerNick) conv = ab;
        }
        if (!conv || !conv.ccode) {
          data = { found: false, reason: 'no cid in convCache', cache_size: Object.keys(STATE.convCache).length };
        } else {
          try {
            const r = await imsdkInvoke('im.singlemsg.GetLocalHisMsg',
              { cid: conv.ccode, count: count });    // ← 不传 timeout
            data = { found: true, cid: conv.ccode, raw: r };
          } catch (e) {
            data = { found: false, reason: 'GetLocalHisMsg failed',
                     err: (typeof e === 'string') ? e : (JSON.stringify(e) || String(e)) };
          }
        }
      }
      else throw new Error('unknown action: ' + action);
      STATE.ws.send(JSON.stringify({ type: 'response', id, data }));
    } catch (err) {
      try { STATE.ws.send(JSON.stringify({ type: 'response', id, error: String(err) })); } catch (e) {}
    }
  }

  // ---------- WS 连接 ----------
  function connect() {
    let ws;
    try { ws = new WebSocket('ws://127.0.0.1:18888/qn'); }
    catch (e) {
      console.warn('[bridge] WebSocket ctor failed:', e);
      STATE.reconnectTimer = setTimeout(connect, 5000);
      return;
    }
    STATE.ws = ws;
    ws.onopen = () => {
      console.log('%c[bridge ' + VERSION() + '] ✓ connected to py', 'color:#0a0;font-weight:bold');
      startObserver();
      subscribeImsdkEvents();
      startHeartbeat();
      const b = activeBuyer();
      console.log('%c[bridge] active buyer:', 'color:#08c', b.nick, b.targetId);
      try {
        ws.send(JSON.stringify({
          type: 'event', name: 'hello',
          data: { version: VERSION(), loc: location.href, ts: Date.now(), buyer: b, msgCount: scanMsgs().length }
        }));
      } catch (e) {}
    };
    ws.onmessage = (e) => {
      let req; try { req = JSON.parse(e.data); } catch (er) { return; }
      handle(req);
    };
    ws.onclose = () => {
      STATE.ws = null;
      if (STATE.heartbeatTimer) { clearInterval(STATE.heartbeatTimer); STATE.heartbeatTimer = null; }
      STATE.reconnectTimer = setTimeout(connect, 5000);
    };
    ws.onerror = () => {};
  }

  // 临死前通知 Python (beforeunload / pagehide)
  window.addEventListener('beforeunload', () => {
    try {
      STATE.ws && STATE.ws.readyState === 1 && STATE.ws.send(JSON.stringify({
        type: 'event', name: 'bye', data: { reason: 'beforeunload', ts: Date.now() }
      }));
    } catch (e) {}
  });

  connect();
  console.log('%c[bridge ' + VERSION() + '] installed; ws://127.0.0.1:18888/qn', 'color:#08c;font-weight:bold');
})();
