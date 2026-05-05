// ==UserScript==
// @name         闲鱼 IM 整页显示
// @namespace    http://tampermonkey.net/
// @version      1.7
// @description  整页铺满；保留官方消息头，自有搜索框做小做短并保留筛选功能。
// @match        https://www.goofish.com/im*
// @match        https://goofish.com/im*
// @grant        none
// @run-at       document-end
// ==/UserScript==

(function () {
  'use strict';

  // 隐藏：顶部 header、右侧悬浮栏、满意度调研
  var hideCSS = [
    '#header, .header-container--aDXdJ7le { display: none !important; }',
    '.sidebar-item-container--v4xAR42T { display: none !important; }',
    '.surveyWrap--AIOCv3Ld { display: none !important; }'
  ].join('\n');

  // 整页铺满
  var fullwidthCSS = [
    'html, body { margin: 0 !important; padding: 0 !important; width: 100% !important; min-width: 100vw !important; min-height: 100vh !important; background: #f5f5f5 !important; }',
    'body > * { margin-left: 0 !important; margin-right: 0 !important; max-width: none !important; }',
    '#ice-container, #content, .content-container--gIWgkNkm, [class*="im-main"] {',
    '  width: 100% !important; min-width: 0 !important; max-width: none !important;',
    '  min-height: 100vh !important; margin: 0 !important; padding: 0 !important;',
    '  background: #f5f5f5 !important; box-sizing: border-box !important;',
    '}',
    '.ant-layout.ant-layout-has-sider { max-width: none !important; width: 100% !important; min-width: 0 !important; margin-left: 0 !important; }',
    '.ant-layout-sider, [class*="conversation-list"], [class*="conv-header"], [class*="conv-list-scroll"], .ant-layout-sider-children { padding-left: 0 !important; margin-left: 0 !important; }',
    '.ant-layout-content { padding-left: 0 !important; margin-left: 0 !important; }'
  ].join('\n');

  // 仅自有搜索框样式（官方消息头已移除）
  var searchBoxCSS = [
    '.goofish-conv-search-wrap { width: calc(75% + 100% / 6) !important; padding: 12px 12px 0 !important; box-sizing: border-box !important; min-height: 48px !important; }',
    '.goofish-conv-search-box { display: flex !important; align-items: center !important; width: 100% !important; min-height: 36px !important; height: 36px !important; background: #fff !important; border-radius: 8px !important; border: 1px solid rgba(0,0,0,0.06) !important; padding: 0 12px !important; box-sizing: border-box !important; }',
    '.goofish-conv-search-box .goofish-search-icon-wrap { flex-shrink: 0 !important; width: 18px !important; height: 18px !important; margin-right: 8px !important; color: #999 !important; display: flex !important; align-items: center !important; justify-content: center !important; }',
    '.goofish-conv-search-box .goofish-search-icon { width: 18px !important; height: 18px !important; display: block !important; }',
    '.goofish-conv-search-box input { flex: 1 !important; min-width: 0 !important; border: none !important; outline: none !important; font-size: 14px !important; color: #1f1f1f !important; background: transparent !important; }',
    '.goofish-conv-search-box input::placeholder { color: #a3a3a3 !important; }',
    '.goofish-conv-search-box .goofish-search-actions { display: flex !important; align-items: center !important; gap: 8px !important; flex-shrink: 0 !important; margin-left: 8px !important; }',
    '.goofish-conv-search-box .goofish-search-actions span { width: 18px !important; height: 18px !important; cursor: pointer !important; color: #999 !important; }',
    '.goofish-conv-search-box .goofish-search-actions span:hover { color: #1f1f1f !important; }',
    '[class*="conv-header"] > span[class*="ant-badge"] { display: none !important; }'
  ].join('\n');

  // 右侧面板：折叠钮在「中间与右侧连接处」（先折叠钮，后面板）；有打开/关闭两种状态；占满高度避免自定义区只显示一半
  var rightPanelTabCSS = [
    '.ant-layout.ant-layout-has-sider { min-height: 100vh !important; display: flex !important; align-items: stretch !important; }',
    '.goofish-right-panel-wrap { display: flex !important; flex-direction: row !important; align-items: stretch !important; flex-shrink: 0 !important; min-height: 100vh !important; align-self: stretch !important; }',
    '.goofish-right-panel-wrap.collapsed { width: 16px !important; min-width: 16px !important; }',
    '.goofish-right-panel-wrap.collapsed .goofish-right-panel { width: 0 !important; min-width: 0 !important; overflow: hidden !important; border: none !important; }',
    '.goofish-right-panel-fold-btn { width: 16px !important; min-width: 16px !important; background: #f0f0f0 !important; border: none !important; border-right: 1px solid rgba(0,0,0,0.06) !important; cursor: pointer !important; display: flex !important; align-items: center !important; justify-content: center !important; flex-shrink: 0 !important; }',
    '.goofish-right-panel-fold-btn:hover { background: #e8e8e8 !important; }',
    '.goofish-right-panel-fold-btn .arrow { width: 0 !important; height: 0 !important; border: 4px solid transparent !important; }',
    '.goofish-right-panel-fold-btn .arrow-right { border-left-color: #666 !important; border-right: none !important; margin-left: 2px !important; }',
    '.goofish-right-panel-fold-btn .arrow-left { border-right-color: #666 !important; border-left: none !important; margin-right: 2px !important; display: none !important; }',
    '.goofish-right-panel-wrap.collapsed .goofish-right-panel-fold-btn .arrow-right { display: none !important; }',
    '.goofish-right-panel-wrap.collapsed .goofish-right-panel-fold-btn .arrow-left { display: block !important; }',
    '.goofish-right-panel { flex: 0 0 280px !important; width: 280px !important; min-width: 280px !important; min-height: 0 !important; background: #fff !important; border-left: 1px solid rgba(0,0,0,0.06) !important; display: flex !important; flex-direction: column !important; overflow: hidden !important; transition: width 0.2s ease, min-width 0.2s ease !important; }',
    '.goofish-right-panel-tabs { display: flex !important; flex-wrap: nowrap !important; padding: 12px 12px 0 !important; gap: 4px !important; border-bottom: 1px solid rgba(0,0,0,0.06) !important; min-height: 44px !important; align-items: center !important; }',
    '.goofish-right-panel-tab { display: inline-flex !important; visibility: visible !important; align-items: center !important; justify-content: center !important; padding: 8px 12px !important; font-size: 14px !important; color: rgba(0,0,0,0.65) !important; cursor: pointer !important; border: none !important; background: transparent !important; border-radius: 4px !important; white-space: nowrap !important; opacity: 1 !important; }',
    '.goofish-right-panel-tab:hover { color: rgba(0,0,0,0.88) !important; }',
    '.goofish-right-panel-tab.active { color: #ffcc00 !important; font-weight: 500 !important; }',
    '.goofish-right-panel-body { flex: 1 1 0 !important; min-height: 0 !important; overflow: auto !important; padding: 16px !important; }'
  ].join('\n');

  function injectStyle(css) {
    var s = document.createElement('style');
    s.textContent = css;
    (document.head || document.documentElement).appendChild(s);
  }

  injectStyle(hideCSS);
  injectStyle(fullwidthCSS);
  injectStyle(searchBoxCSS);
  injectStyle(rightPanelTabCSS);
  // 屏蔽聊天列表中的「闲小蜜」
  injectStyle('.goofish-hide-xianxiaomi { display: none !important; }');

  // 聊天顶栏「来自XX城市」气泡：在 text-container 与 right-container 之间显示
  var peerCityCSS = [
    '.goofish-peer-city-wrap { display: inline-flex !important; align-items: center !important; margin-left: 8px !important; padding: 2px 8px !important; border: 1px solid #ff4d4f !important; border-radius: 4px !important; font-size: 12px !important; color: #ff4d4f !important; background: #fff1f0 !important; white-space: nowrap !important; }',
    '.goofish-peer-city-wrap.empty { display: none !important; }',
    '.goofish-ai-placeholder-wrap { display: inline-flex !important; align-items: center !important; margin-left: 8px !important; font-size: 12px !important; color: #666 !important; gap: 12px !important; }',
    '.goofish-ai-placeholder-wrap .goofish-ai-link { color: #ff6700 !important; cursor: pointer !important; text-decoration: none !important; }',
    '.goofish-ai-placeholder-wrap .goofish-ai-link:hover { text-decoration: underline !important; }',
    '#goofish-relay-1688-display { margin-left: 8px; padding: 2px 8px; font-size: 12px; color: #1890ff; background: #e6f7ff; border-radius: 4px; border: 1px solid #91d5ff; max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }',
    '#goofish-relay-1688-display.empty { display: none !important; }',
    '#goofish-relay-1688-display a { color: #1890ff !important; text-decoration: none !important; cursor: pointer !important; }',
    '#goofish-relay-1688-display a:hover { text-decoration: underline !important; }'
  ].join('\n');
  injectStyle(peerCityCSS);

  // 找到聊天列表与主聊天区的共同父容器（div.ant-layout.ant-layout-has-sider）
  function getChatContainer() {
    var candidates = document.querySelectorAll('.ant-layout.ant-layout-has-sider');
    for (var i = 0; i < candidates.length; i++) {
      var c = candidates[i];
      var ch = c.children;
      var hasAside = false, hasMain = false;
      for (var j = 0; j < ch.length; j++) {
        if (ch[j].tagName === 'ASIDE') hasAside = true;
        if (ch[j].tagName === 'MAIN') hasMain = true;
      }
      if (hasAside && hasMain) return c;
    }
    return null;
  }

  // 搜索图标 SVG（放大镜）
  var searchIconSvg = '<svg class="goofish-search-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="M20 20l-4.35-4.35"/></svg>';
  // 垃圾桶用简单 SVG（时钟图标已移除）
  var trashIconSvg = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="width:100%;height:100%"><path d="M3 6h18M8 6V4a2 2 0 012-2h4a2 2 0 012 2v2m3 0v14a2 2 0 01-2 2H7a2 2 0 01-2-2V6h14z"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/></svg>';

  // 只替换 conv-header 左侧（消息+角标），保留右侧官方「清除未读」「设置提示音」
  function injectConvHeaderSearch() {
    var header = document.querySelector('[class*="conv-header"]');
    if (!header) return;
    if (header.querySelector('.goofish-conv-search-wrap')) return;
    var wrap = document.createElement('div');
    wrap.className = 'goofish-conv-search-wrap';
    wrap.innerHTML =
      '<div class="goofish-conv-search-box">' +
        '<span class="goofish-search-icon-wrap">' + searchIconSvg + '</span>' +
        '<input type="text" placeholder="搜索联系人/订单/物流/备注" class="goofish-conv-search-input" />' +
        '<div class="goofish-search-actions">' +
          '<span class="goofish-search-clear" title="清除">' + trashIconSvg + '</span>' +
        '</div>' +
      '</div>';
    header.style.setProperty('display', 'flex', 'important');
    header.style.setProperty('padding', '0', 'important');
    var first = header.firstElementChild;
    var badgeEl = first ? (first.querySelector('span.ant-badge.ant-badge-not-a-wrapper') || first.querySelector('span[class*="ant-badge"]')) : null;
    if (badgeEl && badgeEl.parentNode) badgeEl.parentNode.removeChild(badgeEl);
    if (first) {
      header.replaceChild(wrap, first);
    } else {
      header.appendChild(wrap);
    }
    if (badgeEl) header.insertBefore(badgeEl, header.children[1] || null);
    var input = wrap.querySelector('input');
    var clearBtn = wrap.querySelector('.goofish-search-clear');
    if (clearBtn) clearBtn.addEventListener('click', function () {
      if (input) input.value = '';
      input && input.focus();
      filterConversationListByKeyword('');
    });
    if (input) {
      input.addEventListener('input', function () { filterConversationListByKeyword((input.value || '').trim()); });
      input.addEventListener('keyup', function () { filterConversationListByKeyword((input.value || '').trim()); });
    }
  }

  // 在图中的右侧面板 Tab 列「最后一个」加入自定义板块；若无现成面板则在 chat-container 末尾加一整块
  function injectRightPanelTab() {
    if (document.getElementById('goofish-right-panel-tab')) return;
    var tabContainer = null;
    var root = document.querySelector('[class*="im-main"]') || document.body;
    var navList = root.querySelector('.ant-tabs-nav-list') || root.querySelector('[class*="tabs-nav"]');
    if (navList) tabContainer = navList;
    if (!tabContainer) {
      var walk = function (el, scope) {
        if (!el || tabContainer) return;
        if (el.nodeType === 1) {
          var t = (el.textContent || '').trim();
          if (t === '快捷回复') {
            var par = el.parentElement;
            while (par && par !== scope) {
              var ch = par.children;
              if (ch && ch.length >= 4) {
                var texts = [];
                for (var i = 0; i < ch.length; i++) texts.push((ch[i].textContent || '').trim());
                if (texts.indexOf('客服') !== -1 && texts.indexOf('客户') !== -1) { tabContainer = par; return; }
              }
              par = par.parentElement;
            }
          }
          for (var i = 0; i < el.childNodes.length; i++) { walk(el.childNodes[i], scope); if (tabContainer) return; }
        }
      };
      walk(root, root);
    }
    if (!tabContainer) {
      var all = root.querySelectorAll('*');
      for (var j = 0; j < all.length; j++) {
        var node = all[j];
        if ((node.textContent || '').trim() !== '客户') continue;
        var rect = node.getBoundingClientRect();
        if (rect.left < window.innerWidth / 2) continue;
        var p = node.parentElement;
        if (p && p.children && p.children.length >= 4) { tabContainer = p; break; }
      }
    }
    if (tabContainer) {
      var tab = document.createElement('button');
      tab.type = 'button';
      tab.id = 'goofish-right-panel-tab';
      tab.className = 'goofish-right-panel-tab';
      tab.textContent = '自定义';
      tab.title = '自定义板块（占位）';
      tab.setAttribute('role', 'tab');
      tab.style.cssText = 'display: inline-flex !important; align-items: center !important; justify-content: center !important; padding: 8px 16px !important; font-size: 14px !important; color: rgba(0,0,0,0.65) !important; cursor: pointer !important; border: none !important; background: transparent !important; border-radius: 4px !important; white-space: nowrap !important;';
      tab.addEventListener('click', function () { tab.classList.toggle('active'); });
      tabContainer.appendChild(tab);
      return;
    }
    // 无现成右侧面板时：在 chat-container 末尾加整块（含折叠钮，与图一致）
    var container = getChatContainer();
    if (!container || document.getElementById('goofish-right-panel-wrap')) return;
    var wrap = document.createElement('div');
    wrap.id = 'goofish-right-panel-wrap';
    wrap.className = 'goofish-right-panel-wrap';
    var panel = document.createElement('div');
    panel.className = 'goofish-right-panel';
    panel.innerHTML =
      '<div class="goofish-right-panel-tabs">' +
        '<button type="button" class="goofish-right-panel-tab active" id="goofish-right-panel-tab">自定义</button>' +
      '</div>' +
      '<div class="goofish-right-panel-body">' +
        '<div style="margin-bottom:12px;"><input type="text" placeholder="搜索关键词" style="width:100%;padding:8px 12px;border:1px solid rgba(0,0,0,0.06);border-radius:6px;font-size:14px;box-sizing:border-box;" /></div>' +
        '<div id="goofish-custom-relay-display" style="background:#fafafa;border-radius:8px;padding:24px;color:#666;font-size:14px;">自定义板块占位，可按需扩展。</div>' +
      '</div>';
    var foldBtn = document.createElement('button');
    foldBtn.type = 'button';
    foldBtn.className = 'goofish-right-panel-fold-btn';
    foldBtn.title = '收起右侧面板';
    foldBtn.setAttribute('aria-label', '收起/展开右侧面板');
    foldBtn.innerHTML = '<span class="arrow arrow-right" title="关闭"></span><span class="arrow arrow-left" title="打开"></span>';
    foldBtn.addEventListener('click', function () {
      wrap.classList.toggle('collapsed');
      foldBtn.title = wrap.classList.contains('collapsed') ? '展开右侧面板' : '收起右侧面板';
    });
    wrap.appendChild(foldBtn);
    wrap.appendChild(panel);
    container.appendChild(wrap);
    panel.querySelector('#goofish-right-panel-tab').addEventListener('click', function () { this.classList.toggle('active'); });
  }

  // 屏蔽聊天列表中的「闲小蜜」（带此 class 的项始终不显示）
  function hideXianxiaomiInConversationList() {
    var listEl = document.getElementById('conv-list-scrollable');
    if (!listEl) return;
    var items = listEl.querySelectorAll('[class*="conversation-item"]');
    for (var i = 0; i < items.length; i++) {
      var item = items[i];
      var text = (item.textContent || '').trim();
      if (text.indexOf('闲小蜜') !== -1) {
        item.classList.add('goofish-hide-xianxiaomi');
      }
    }
  }

  /** 商品卡片：从本卡片 href 提取商品 id，用 id 查 __xianyu_relay_info 显示标题、上家/商品 id（关联查库）。主文档与同源 iframe 均扫描。 */
  function injectRelayProductInfo() {
    var relayMap = (window.__xianyu_relay_info || (window.top && window.top.__xianyu_relay_info)) || {};
    var relayKeys = Object.keys(relayMap);
    try { console.log('[闲鱼-上家显示] injectRelayProductInfo relayMap keys=', relayKeys); } catch (e) {}
    function runInDoc(doc) {
      if (!doc || !doc.querySelectorAll) return;
      var links = doc.querySelectorAll('a[href*="goofish.com/item"], a[href*="itemId="], a[href*="item?id="]');
      var processed = new Set();
      for (var i = 0; i < links.length; i++) {
        var a = links[i];
        var href = (a.href || a.getAttribute('href') || '') + '';
        var m = href.match(/itemId=(\d+)/) || href.match(/[?&]id=(\d+)/);
        var itemId = m ? m[1] : '';
        if (!itemId) continue;
        var itemIdNorm = itemId.replace(/^0+/, '') || '0';
        var container = a.closest && (
          a.closest('[class*="container--"][data-spm="head"]') ||
          a.closest('[class*="container--"]') ||
          a.closest('[class*="messageHead"]') ||
          a.closest('[class*="MessageHead"]') ||
          a.closest('div[class*="container"]') ||
          a.closest('section') ||
          a.closest('article') ||
          (function () { var p = a.parentElement; for (var i = 0; i < 8 && p; i++, p = p.parentElement) { if (p.querySelector && (p.querySelector('[class*="priceTop"]') || (p.textContent || '').indexOf('含运费') !== -1)) return p; } return null; })()
        );
        var info = relayMap[itemIdNorm] || relayMap[itemId] || null;
        var hasInfo = !!info;
        var hasContainer = !!container;
        try { console.log('[闲鱼-上家显示] link itemId=%s itemIdNorm=%s hasInfo=%s hasContainer=%s', itemId, itemIdNorm, hasInfo, hasContainer); } catch (e) {}
        if (!container) continue;
        if (processed.has(container)) continue;
        processed.add(container);
        var ourTitle = (info && info.title_truncated) ? (info.title_truncated + '').trim() : '';
        if (hasInfo) { try { console.log('[闲鱼-上家显示] _applyToCard itemId=%s', itemId); } catch (e) {} }
        _applyToCard(container, ourTitle, info, itemId, doc);
      }
    }
    runInDoc(document);
    var iframes = document.querySelectorAll('iframe');
    for (var j = 0; j < iframes.length; j++) {
      try {
        var d = iframes[j].contentDocument;
        if (d) runInDoc(d);
      } catch (e) {}
    }
  }
  function _applyToCard(container, ourTitle, relayInfo, itemId, doc) {
    doc = doc || document;
    if (ourTitle) {
      var priceTop = container.querySelector('[class*="priceTop--"], [class*="priceTop"]');
      if (priceTop && !priceTop.querySelector('.goofish-our-title')) {
        var moneyEl = priceTop.querySelector('[class*="money--"], [class*="money"]') || priceTop.firstElementChild;
        var titleEl = doc.createElement('div');
        titleEl.className = 'goofish-our-title';
        titleEl.style.cssText = 'font-size:14px;color:#333;margin-left:8px;display:inline;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:20em;vertical-align:middle;';
        titleEl.textContent = ourTitle;
        if (moneyEl && moneyEl.nextSibling) {
          priceTop.insertBefore(titleEl, moneyEl.nextSibling);
        } else {
          priceTop.appendChild(titleEl);
        }
      }
    }
    if (!relayInfo || !relayInfo.source_item_id) return;
    var existingWrap = container.querySelector('.goofish-relay-info-wrap');
    var newRelayOn = relayInfo.relay_chat === 1;
    if (existingWrap) {
      var toggleSpan = existingWrap.querySelector('.goofish-relay-toggle');
      var currentRelayOn = toggleSpan ? (toggleSpan.getAttribute('data-relay') === '1') : null;
      if (currentRelayOn === newRelayOn) return;
      existingWrap.remove();
    }
    var platform = (relayInfo.platform || 'xianyu').toLowerCase();
    var is1688 = platform === '1688';
    var sourceShopId = relayInfo.source_shop_id || '';
    var sourceItemId = relayInfo.source_item_id || '';
    var nickname = (relayInfo.display_name || '').trim();
    var showText = nickname ? nickname : (is1688 ? '1688' : sourceShopId);
    var itemStatus = (relayInfo.item_status || '在售').trim();
    var isInStock = itemStatus === '在售';
    var itemLabel = isInStock ? sourceItemId : (itemStatus + sourceItemId);
    var itemLinkStyle = isInStock ? 'color:#ff6700;text-decoration:none;' : 'color:#999;text-decoration:none;';
    var relayOn = relayInfo.relay_chat === 1;
    var collectedItemId = relayInfo.collected_item_id;
    var wrap = (doc || document).createElement('div');
    wrap.className = 'goofish-relay-info-wrap';
    wrap.style.cssText = 'font-size:12px;color:#666;margin-top:6px;line-height:1.5;padding:0 8px;';
    var chatUrl = is1688 ? ('https://detail.1688.com/offer/' + sourceItemId + '.html') : ('https://www.goofish.com/im?spm=&itemId=' + sourceItemId + '&peerUserId=' + sourceShopId);
    var itemUrl = is1688 ? ('https://detail.1688.com/offer/' + sourceItemId + '.html') : ('https://www.goofish.com/item?id=' + sourceItemId);
    var relayLabel = relayOn ? '转聊开启' : '转聊关闭';
    var relayHtml = (!is1688 && collectedItemId != null && collectedItemId !== '') ? '<span class="goofish-relay-toggle" data-item-id="' + (itemId || '') + '" data-collected-id="' + collectedItemId + '" data-relay="' + (relayOn ? '1' : '0') + '" style="color:#ff6700;cursor:pointer;margin-right:8px;text-decoration:underline;">' + relayLabel + '</span>' : '';
    var chatPart = is1688 ? '' : ('<a href="' + chatUrl + '" target="_blank" style="color:#ff6700;text-decoration:none;margin-right:8px;">' + showText + '</a>');
    wrap.innerHTML = '<span>上家：</span>' + relayHtml + chatPart + '<a href="' + itemUrl + '" target="_blank" style="' + itemLinkStyle + '" title="' + (is1688 ? '打开1688商品页' : '打开闲鱼商品页') + '">' + itemLabel + '</a> <span style="color:#999;">(店铺' + sourceShopId + ')</span>';
    var btnWrap = container.querySelector('[class*="messageHeadBtnContainer"]');
    if (btnWrap) {
      container.insertBefore(wrap, btnWrap);
    } else {
      var bottomDiv = container.querySelector('[class*="bottom--"]') || container.querySelector('[class*="bottom"]');
      if (bottomDiv) {
        container.insertBefore(wrap, bottomDiv);
      } else {
        container.appendChild(wrap);
      }
    }
    // 删除入口已改到顶栏「删除商品」，卡片上不再注入按钮
  }

  /** 从卡片容器内的链接解析本店商品ID（itemId） */
  function getItemIdFromContainer(container) {
    if (!container) return '';
    var a = container.querySelector('a[href*="goofish.com/item"], a[href*="itemId="], a[href*="item?id="]');
    if (!a || !a.href) return '';
    var href = (a.href || a.getAttribute('href') || '') + '';
    var m = href.match(/itemId=(\d+)/) || href.match(/[?&]id=(\d+)/);
    return m ? m[1] : '';
  }

  /** 在「含运费/地区」的 bottom 区块「内部」加入「删除商品」按钮，点击后推送本店商品ID 给 Python 执行删除。fromRelay 为 true 表示 id 来自 __xianyu_relay_info（查上家时已有本店 id），后端不查库直接删。 */
  function injectDeleteProductButton(container, itemIdFromCard, fromRelay) {
    if (!container || container.querySelector('.goofish-delete-product-btn')) return;
    var myItemId = (itemIdFromCard || '').trim() || getItemIdFromContainer(container);
    if (typeof fromRelay !== 'boolean') fromRelay = false;
    var bottomDiv = container.querySelector('[class*="bottom--"]') || (function () {
      var divs = container.querySelectorAll('div');
      for (var i = 0; i < divs.length; i++) {
        var t = (divs[i].textContent || '').trim();
        if (t.indexOf('含运费') !== -1 && (t.indexOf('·') !== -1 || t.indexOf('元') !== -1)) return divs[i];
      }
      return null;
    })();
    if (!bottomDiv) return;
    var delSpan = document.createElement('span');
    delSpan.className = 'goofish-delete-product-btn';
    delSpan.setAttribute('data-goofish-delete-product', '1');
    delSpan.style.cssText = 'display:inline-block;margin-left:8px;margin-top:4px;font-size:12px;color:#f44336;cursor:pointer;text-decoration:none;';
    delSpan.textContent = '删除商品';
    delSpan.onclick = function (e) {
      e.preventDefault();
      e.stopPropagation();
      if (myItemId) {
        try {
          window.__xianyu_log_queue = window.__xianyu_log_queue || [];
          window.__xianyu_log_queue.push({ type: 'delete_shop_item', my_item_id: myItemId, from_relay: fromRelay });
        } catch (err) {}
      }
      // 只后台删除，不移除卡片，IM 页面无任何变化
    };
    bottomDiv.appendChild(delSpan);
  }

  /** 为页面上已有、但未经过 injectRelayProductInfo 处理的商品卡片也加上「删除商品」 */
  function injectDeleteProductForAllCards() {
    var links = document.querySelectorAll('a[href*="goofish.com/item"], a[href*="itemId="], a[href*="item?id="]');
    for (var i = 0; i < links.length; i++) {
      var a = links[i];
      var href = (a.href || a.getAttribute('href') || '') + '';
      var m = href.match(/itemId=(\d+)/) || href.match(/[?&]id=(\d+)/);
      var itemId = m ? m[1] : '';
      var container = a.closest && (a.closest('[class*="container--"][data-spm="head"]') || a.closest('[class*="container--"]'));
      if (container && !container.querySelector('.goofish-delete-product-btn')) injectDeleteProductButton(container, itemId);
    }
  }

  /** 在 message-topbar 的 text-container 与 right-container 之间插入/更新「来自XX城市」气泡，并在其后插入「删除商品」「屏蔽转聊关键字」占位符 */
  function injectPeerCityInTopbar() {
    var topbar = document.querySelector('[class*="message-topbar"]');
    if (!topbar) return;
    var link = topbar.querySelector('a[href*="personal?userId="]');
    var userId = '';
    if (link && link.href) {
      var m = link.href.match(/userId=(\d+)/);
      if (m) userId = m[1];
    }
    var cityMap = window.__xianyu_peer_city;
    var cityText = (cityMap && userId && cityMap[userId]) ? (cityMap[userId] + '') : '';
    var wrap = topbar.querySelector('.goofish-peer-city-wrap');
    if (!wrap) {
      wrap = document.createElement('div');
      wrap.className = 'goofish-peer-city-wrap';
      wrap.setAttribute('data-goofish-peer-city', '1');
      var rightContainer = topbar.querySelector('[class*="right-container"]');
      if (rightContainer) {
        topbar.insertBefore(wrap, rightContainer);
      } else if (topbar.children.length > 0) {
        topbar.appendChild(wrap);
      } else {
        return;
      }
    }
    wrap.textContent = cityText ? ('来自' + cityText) : '';
    wrap.classList.toggle('empty', !cityText);
    var rightContainer = topbar.querySelector('[class*="right-container"]');
    if (rightContainer) {
      // 避免重复显示：顶栏重渲染后可能有多块占位，只保留当前 rightContainer 内的第一块
      var allWraps = topbar.querySelectorAll('.goofish-ai-placeholder-wrap');
      var aiWrap = rightContainer.querySelector('.goofish-ai-placeholder-wrap');
      for (var i = 0; i < allWraps.length; i++) {
        if (allWraps[i] !== aiWrap && allWraps[i].parentNode) allWraps[i].parentNode.removeChild(allWraps[i]);
      }
      aiWrap = rightContainer.querySelector('.goofish-ai-placeholder-wrap');
      if (!aiWrap) {
        aiWrap = document.createElement('div');
        aiWrap.className = 'goofish-ai-placeholder-wrap';
        aiWrap.setAttribute('data-goofish-ai-placeholder', '1');
        aiWrap.innerHTML = '<span id="goofish-relay-1688-display" class="goofish-relay-1688-text empty"></span><span class="goofish-ai-link" data-action="delete_shop_item">删除商品</span><span class="goofish-ai-link" data-action="relay_block_keywords">屏蔽转聊关键字</span>';
        rightContainer.insertBefore(aiWrap, rightContainer.firstChild);
      }
    }
  }

  // 按关键词即时筛选会话列表（会员名、最近消息、备注等文本匹配）
  function filterConversationListByKeyword(keyword) {
    var listEl = document.getElementById('conv-list-scrollable');
    if (!listEl) return;
    var items = listEl.querySelectorAll('[class*="conversation-item"]');
    var lower = keyword.toLowerCase();
    for (var i = 0; i < items.length; i++) {
      var item = items[i];
      if (item.classList.contains('goofish-hide-xianxiaomi')) {
        item.style.display = 'none';
        continue;
      }
      if (!keyword) {
        item.style.display = '';
        item.removeAttribute('data-goofish-search-hidden');
        continue;
      }
      var text = (item.textContent || '').trim();
      var match = text.toLowerCase().indexOf(lower) !== -1;
      if (match) {
        item.style.display = '';
        item.removeAttribute('data-goofish-search-hidden');
      } else {
        item.style.display = 'none';
        item.setAttribute('data-goofish-search-hidden', '1');
      }
    }
  }

  function setViewport() {
    var meta = document.querySelector('meta[name="viewport"]');
    if (meta) meta.setAttribute('content', 'width=device-width, initial-scale=1');
    else {
      var m = document.createElement('meta');
      m.name = 'viewport';
      m.content = 'width=device-width, initial-scale=1';
      document.head.appendChild(m);
    }
  }

  setViewport();
  injectConvHeaderSearch();
  injectRightPanelTab();
  injectPeerCityInTopbar();
  injectRelayProductInfo();
  window.addEventListener('xianyu_relay_info_updated', function () {
    var keys = Object.keys(window.__xianyu_relay_info || (window.top && window.top.__xianyu_relay_info) || {});
    try { console.log('[闲鱼-上家显示] 收到事件 relay_info keys=', keys); } catch (e) {}
    injectRelayProductInfo();
    setTimeout(injectRelayProductInfo, 200);
    setTimeout(injectRelayProductInfo, 600);
  });
  document.addEventListener('click', function (e) {
    var listItem = (e.target && e.target.closest) ? e.target.closest('[class*="conversation-item"]') : null;
    var inList = listItem && ((e.target.closest && e.target.closest('#conv-list-scrollable')) || (e.target.closest && e.target.closest('[class*="conversation-list"]')) || (e.target.closest && e.target.closest('[class*="conv-list"]')));
    if (inList && listItem) {
      // 每次切换聊天窗口都清空 1688 上家 id 展示，避免上一窗口结果残留
      try {
        var el1688 = document.getElementById('goofish-relay-1688-display');
        if (el1688) { el1688.textContent = ''; el1688.classList.add('empty'); }
      } catch (err) {}
      // 切换会话后自动触发上家反查（DOM 收集），顶栏不再有「查询上家 id」按钮
      setTimeout(function () {
        try {
          window.__xianyu_log_queue = window.__xianyu_log_queue || [];
          window.__xianyu_log_queue.push({ type: 'request_relay_lookup' });
        } catch (err) {}
      }, 600);
    }
    var t = (e.target && e.target.closest) ? e.target.closest('.goofish-relay-toggle') : null;
    if (t) {
      e.preventDefault();
      e.stopPropagation();
      var itemId = (t.getAttribute('data-item-id') || '').trim();
      var collectedId = t.getAttribute('data-collected-id');
      var relay = t.getAttribute('data-relay') === '1';
      if (collectedId != null && collectedId !== '') {
        window.__xianyu_log_queue = window.__xianyu_log_queue || [];
        window.__xianyu_log_queue.push({ type: 'toggle_relay', collected_item_id: parseInt(collectedId, 10), item_id: itemId, relay_chat: relay ? 1 : 0 });
      }
      return;
    }
    var aiLink = (e.target && e.target.closest) ? e.target.closest('.goofish-ai-link') : null;
    if (aiLink) {
      e.preventDefault();
      e.stopPropagation();
      var action = (aiLink.getAttribute('data-action') || '').trim();
      if (action === 'relay_block_keywords') {
        window.__xianyu_log_queue = window.__xianyu_log_queue || [];
        window.__xianyu_log_queue.push({ type: 'open_relay_block_keywords' });
      } else if (action === 'delete_shop_item') {
        var relayMap = window.__xianyu_relay_info || {};
        var links = document.querySelectorAll('a[href*="itemId="], a[href*="item?id="]');
        for (var i = 0; i < links.length; i++) {
          var a = links[i];
          var href = (a.href || a.getAttribute('href') || '') + '';
          var m = href.match(/itemId=(\d+)/) || href.match(/[?&]id=(\d+)/);
          var itemId = m ? m[1] : '';
          if (!itemId) continue;
          var container = a.closest && (a.closest('[class*="container--"][data-spm="head"]') || a.closest('[class*="container--"]'));
          if (!container) continue;
          var info = relayMap[itemId] || null;
          var myItemId = (info && (info.my_item_id || '').trim()) ? (info.my_item_id || '').trim() : itemId;
          var fromRelay = !!(info && (info.my_item_id || '').trim());
          window.__xianyu_log_queue = window.__xianyu_log_queue || [];
          window.__xianyu_log_queue.push({ type: 'delete_shop_item', my_item_id: myItemId, from_relay: fromRelay });
          break;
        }
      }
    }
  }, true);
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      setViewport(); injectConvHeaderSearch(); injectRightPanelTab(); injectPeerCityInTopbar(); injectRelayProductInfo();
    });
  }
  [500, 1500, 2500, 4000, 6000].forEach(function (ms) {
    setTimeout(function () {
      setViewport(); injectConvHeaderSearch(); injectRightPanelTab(); injectPeerCityInTopbar(); injectRelayProductInfo();
    }, ms);
  });

  // 页面为 React 单页，conv-header 可能被重新挂载导致搜索框消失，监听后重新注入；同时持续屏蔽「闲小蜜」、更新顶栏「来自XX城市」
  // 防抖：DOM 频繁变化时只在一段间隔后执行一次 check，减轻卡顿
  function watchConvHeaderAndReinject() {
    var timer = null;
    var debounceTimer = null;
    var debounceMs = 400;
    function check() {
      var header = document.querySelector('[class*="conv-header"]');
      if (header && !header.querySelector('.goofish-conv-search-wrap')) {
        if (timer) clearTimeout(timer);
        timer = setTimeout(function () { injectConvHeaderSearch(); timer = null; }, 100);
      }
      if (!document.getElementById('goofish-right-panel-tab')) {
        if (timer) clearTimeout(timer);
        timer = setTimeout(function () { injectRightPanelTab(); timer = null; }, 100);
      }
      hideXianxiaomiInConversationList();
      injectPeerCityInTopbar();
      injectRelayProductInfo();
    }
    function onMutation() {
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(function () { check(); debounceTimer = null; }, debounceMs);
    }
    var observer = new MutationObserver(onMutation);
    observer.observe(document.body, { childList: true, subtree: true });
    check();
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', watchConvHeaderAndReinject);
  } else {
    setTimeout(watchConvHeaderAndReinject, 500);
  }

  // 事件驱动：检测到滑块出现时设置 cookie，供 Python 端轮询触发处理（替代 4 秒一次的全量检测）
  function isSliderPresent() {
    var href = (location.href || '').toLowerCase();
    if (href.indexOf('punish') !== -1 || href.indexOf('_____tmd_____') !== -1 || href.indexOf('/verify/') !== -1) return true;
    var iframes = document.querySelectorAll('iframe');
    for (var i = 0; i < iframes.length; i++) {
      var src = (iframes[i].src || '').toLowerCase();
      if (src.indexOf('punish') !== -1 || src.indexOf('_____tmd_____') !== -1) return true;
    }
    var doc = document;
    if (doc.querySelector('#nocaptcha') || doc.querySelector('.nc-container') || doc.querySelector('[class*="btn_slide"]') || doc.querySelector('.nc_1_n1z')) return true;
    for (var j = 0; j < iframes.length; j++) {
      try {
        var d = iframes[j].contentDocument;
        if (d && (d.querySelector('#nocaptcha') || d.querySelector('.nc-container') || d.querySelector('[class*="btn_slide"]') || d.querySelector('.nc_1_n1z'))) return true;
      } catch (e) {}
    }
    return false;
  }
  function watchSliderAndNotifyByCookie() {
    var lastSet = 0;
    var debounceMs = 800;
    function check() {
      if (!isSliderPresent()) return;
      var now = Date.now();
      if (now - lastSet < debounceMs) return;
      lastSet = now;
      document.cookie = 'xianyu_slider_seen=1; path=/; max-age=2';
    }
    var observer = new MutationObserver(check);
    observer.observe(document.body, { childList: true, subtree: true });
    check();
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', watchSliderAndNotifyByCookie);
  } else {
    setTimeout(watchSliderAndNotifyByCookie, 300);
  }

  // 凡是有网址的链接一律在新窗口打开：给所有 href 为真实 URL 的 <a> 加 target="_blank"
  function isRealUrl(href) {
    if (!href || typeof href !== 'string') return false;
    var h = href.trim();
    if (h.length < 2) return false;
    if (h.indexOf('javascript:') === 0) return false;
    if (h === '#' || h.indexOf('#') === 0) return false;
    return true;
  }
  function setAllLinksNewWindow(doc) {
    if (!doc || !doc.querySelectorAll) return;
    var list = doc.querySelectorAll('a[href]');
    for (var i = 0; i < list.length; i++) {
      var a = list[i];
      var href = (a.getAttribute && a.getAttribute('href')) || a.href || '';
      if (isRealUrl(href)) a.setAttribute('target', '_blank');
    }
  }
  setAllLinksNewWindow(document);
  function runInAllFrames() {
    setAllLinksNewWindow(document);
    injectRelayProductInfo();
    var list = document.querySelectorAll('iframe');
    for (var i = 0; i < list.length; i++) {
      try {
        var d = list[i].contentDocument;
        if (d) setAllLinksNewWindow(d);
      } catch (e) {}
    }
  }
  runInAllFrames();
  window.__xianyu_run_in_all_frames = runInAllFrames;

  /** 仅从左侧会话列表里找匹配 itemId+peerUserId 的链接或行并点击，不触发任何跳转，避免重复加载同 URL 导致无限刷新 */
  function tryOpenChatWithParams(itemId, peerUserId) {
    if (!itemId || !peerUserId) return false;
    try {
      var listRoot = document.querySelector('[class*="conversation-list"]') || document.querySelector('[class*="conv-list"]') || document.querySelector('.ant-layout-sider');
      if (!listRoot) return false;
      var links = listRoot.querySelectorAll('a[href*="itemId="], a[href*="peerUserId="], a[href*="im?"]');
      for (var i = 0; i < links.length; i++) {
        var href = (links[i].getAttribute('href') || links[i].href || '').trim();
        if (href.indexOf('itemId=' + itemId) !== -1 && href.indexOf('peerUserId=' + peerUserId) !== -1) {
          links[i].click();
          return true;
        }
      }
      var rows = listRoot.querySelectorAll('[class*="conversation-item"], [class*="conv-item"], [class*="list-item"]');
      for (var j = 0; j < rows.length; j++) {
        var rowLink = rows[j].querySelector && rows[j].querySelector('a');
        var rowHref = rowLink ? (rowLink.getAttribute('href') || rowLink.href || '') : '';
        if (rowHref && rowHref.indexOf('itemId=' + itemId) !== -1 && rowHref.indexOf('peerUserId=' + peerUserId) !== -1) {
          rows[j].click();
          return true;
        }
      }
      return false;
    } catch (e) { return false; }
  }
  function tryOpenChatFromUrlParams() {
    var search = (typeof location !== 'undefined' && location.search) || '';
    if (!search) return;
    var params = new URLSearchParams(search);
    var itemId = (params.get('itemId') || '').trim();
    var peerUserId = (params.get('peerUserId') || '').trim();
    if (itemId && peerUserId) tryOpenChatWithParams(itemId, peerUserId);
  }
  window.__xianyu_open_chat_with = tryOpenChatWithParams;
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      setTimeout(tryOpenChatFromUrlParams, 600);
      setTimeout(tryOpenChatFromUrlParams, 1500);
    });
  } else {
    setTimeout(tryOpenChatFromUrlParams, 600);
    setTimeout(tryOpenChatFromUrlParams, 1500);
  }
  setInterval(function () {
    var pending = window.__xianyu_open_chat;
    if (!pending || typeof pending.itemId === 'undefined' || typeof pending.peerUserId === 'undefined') return;
    window.__xianyu_open_chat = null;
    tryOpenChatWithParams(String(pending.itemId).trim(), String(pending.peerUserId).trim());
  }, 500);
})();
