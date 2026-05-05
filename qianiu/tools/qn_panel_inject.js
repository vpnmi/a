// === 千牛"客服信息面板" inject v1 ===
// 粘到客服面板 webview F12 console (URL ≠ recent.html,通常是 web_panel*)
// 配合: tools/qn_ws_bridge.py / sidebar bridge_listener
//
// 推送的事件:
//   panelUpdate { buyer_nick, credit_score, credit_stars, good_rate, vip_level,
//                 shop_identity, shop_consume, coupons, remark, footprint, orders, ... }
//
// 触发时机:
//   - 连接成功后立刻推一次
//   - DOM mutation (买家切换 / 数据加载完) → debounce 200ms 推
//   - 5s 心跳 + 连不上自动重连
//
// 跟 chat inject 共用 ws://127.0.0.1:18888/qn,Python 端按 event name 分发

(function () {
  // 清理旧版
  try {
    if (window.__qnPanel_runtime) {
      try { window.__qnPanel_runtime.heartbeatTimer && clearInterval(window.__qnPanel_runtime.heartbeatTimer); } catch(e){}
      try { window.__qnPanel_runtime.ws && window.__qnPanel_runtime.ws.close(1000, 'v1 takeover'); } catch(e){}
      try { window.__qnPanel_runtime.observer && window.__qnPanel_runtime.observer.disconnect(); } catch(e){}
    }
  } catch (e) {}

  const STATE = {
    ws: null, observer: null, heartbeatTimer: null, reconnectTimer: null,
    bornAt: Date.now(), lastPushedHash: '', pushDebounceTimer: null,
  };
  window.__qnPanel_runtime = STATE;

  function VERSION() { return 'panel-v1'; }

  // ---------- DOM scrape(同 panel_test.js 的逻辑)----------
  function txt(sel, root = document) {
    const e = root.querySelector(sel);
    return e ? (e.innerText || e.textContent || '').trim() : '';
  }
  function all(sel, root = document) { return [...root.querySelectorAll(sel)]; }

  function scrape() {
    const buyerNick = txt('.MemberName--memberName--k1HYNly');
    if (!buyerNick) return null;        // 面板还没渲染好

    let creditScore = null;
    const ci = document.querySelector('img[alt^="买家信用分"]');
    if (ci) {
      const m = (ci.alt || '').match(/(\d+)/);
      if (m) creditScore = +m[1];
    }
    const creditStars = all('.CreditLevel--memberCredit--mIL83Rg img').length;
    const goodRate = txt('.GoodRate--memberEvaluate--ZQAiVnV span');

    let vipLevel = '';
    if (document.querySelector('.VipLevel--superVip--iq7TQzB')) vipLevel = '超级';
    else if (document.querySelector('[class*="seniorVip"]')) vipLevel = '高级';
    else if (document.querySelector('[class*="VipLevel"]'))   vipLevel = '普通';

    const shopIdentity = {
      member_label:  txt('[class*="MemberLevel--"] span'),
      fans_label:    txt('[class*="Fans--"] span'),
      customer_type: txt('[class*="OldCustomer--"] span'),
    };

    const shopConsume = all('.MemberDesc--descItem--Z7LI1Qo').map(e => e.innerText.trim());
    const cm = (txt('.MemberDesc--couponNum--SpokCdY') || '').match(/(\d+)/);
    const coupons = cm ? +cm[1] : null;

    const footprint = all('.GoodsList--goods--a7isgmf').map(g => {
      const img = g.querySelector('img');
      const src = img ? img.src : '';
      const m = src.match(/!!(\d{10,})-/);
      return {
        item_id: m ? m[1] : null,
        price: txt('.GoodsList--price--HPIXtH3', g),
        when:  txt('.GoodsList--extra--D5yvaxr', g),
      };
    });

    const ordersEmpty = !!document.querySelector('.OrderHandle--empty--tVevFep');
    const orders = ordersEmpty ? [] :
      all('[class*="OrderItem--"], [class*="orderItem"]').map(o => ({
        raw: (o.innerText || '').slice(0, 200),
      }));

    const remark = txt('[class*="Remark--remarkContent--"]') || '';

    return {
      buyer_nick: buyerNick,
      credit_score: creditScore,
      credit_stars: creditStars,
      good_rate: goodRate,
      vip_level: vipLevel,
      shop_identity: shopIdentity,
      shop_consume: shopConsume,
      coupons: coupons,
      remark: remark,
      footprint: footprint,
      orders_empty: ordersEmpty,
      orders: orders,
      scraped_at: Date.now(),
    };
  }

  // ---------- 推送(去重 + ws send)----------
  function pushPanel(reason) {
    const data = scrape();
    if (!data) return;
    // hash 简易去重(scraped_at 不进 hash,免每次都不同)
    const stable = JSON.stringify({...data, scraped_at: undefined});
    if (stable === STATE.lastPushedHash) return;
    STATE.lastPushedHash = stable;

    if (STATE.ws && STATE.ws.readyState === 1) {
      try {
        STATE.ws.send(JSON.stringify({
          type: 'event', name: 'panelUpdate',
          data: data, reason: reason,
        }));
        const fp = (data.footprint || []).map(f => `${f.item_id}@${f.price}`).join(', ');
        console.log(`%c[panel ${reason}] ${data.buyer_nick} | ${data.vip_level} | 信用 ${data.credit_score} | 足迹: ${fp || '无'}`,
                    'color:#08c');
      } catch (e) { console.warn('[panel] ws send 失败:', e); }
    }
  }

  function pushPanelDebounced(reason) {
    if (STATE.pushDebounceTimer) clearTimeout(STATE.pushDebounceTimer);
    STATE.pushDebounceTimer = setTimeout(() => pushPanel(reason), 200);
  }

  // ---------- DOM observer ----------
  function startObserver() {
    if (STATE.observer) try { STATE.observer.disconnect(); } catch (e) {}
    // 从 #ice-container 整体观察(面板根节点),买家切换会重 render 整个 container
    const root = document.getElementById('ice-container') || document.body;
    STATE.observer = new MutationObserver(() => pushPanelDebounced('mutation'));
    STATE.observer.observe(root, { childList: true, subtree: true });
    console.log('[panel] observer 起跑 root=', root.id || root.tagName);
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
              ts: Date.now(), source: 'panel',
              uptime: Date.now() - STATE.bornAt,
              hasObserver: !!STATE.observer,
            },
          }));
        } catch (e) {}
      }
    }, 5000);
  }

  // ---------- WS 连接 ----------
  function connect() {
    let ws;
    try { ws = new WebSocket('ws://127.0.0.1:18888/qn'); }
    catch (e) {
      console.warn('[panel] WebSocket ctor failed:', e);
      STATE.reconnectTimer = setTimeout(connect, 5000);
      return;
    }
    STATE.ws = ws;
    ws.onopen = () => {
      console.log('%c[panel ' + VERSION() + '] ✓ connected to py', 'color:#0a0;font-weight:bold');
      try {
        ws.send(JSON.stringify({
          type: 'event', name: 'hello',
          data: { version: VERSION(), source: 'panel', loc: location.href, ts: Date.now() },
        }));
      } catch (e) {}
      startObserver();
      startHeartbeat();
      // 立即推一次
      setTimeout(() => pushPanel('initial'), 500);
    };
    ws.onmessage = () => {};   // panel 不响应 request
    ws.onclose = () => {
      STATE.ws = null;
      if (STATE.heartbeatTimer) { clearInterval(STATE.heartbeatTimer); STATE.heartbeatTimer = null; }
      STATE.reconnectTimer = setTimeout(connect, 5000);
    };
    ws.onerror = () => {};
  }

  window.addEventListener('beforeunload', () => {
    try {
      STATE.ws && STATE.ws.readyState === 1 && STATE.ws.send(JSON.stringify({
        type: 'event', name: 'bye',
        data: { source: 'panel', reason: 'beforeunload', ts: Date.now() },
      }));
    } catch (e) {}
  });

  connect();
  console.log('%c[panel ' + VERSION() + '] installed; ws://127.0.0.1:18888/qn', 'color:#08c;font-weight:bold');
})();
