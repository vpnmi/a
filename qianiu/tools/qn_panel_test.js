// === 千牛"客服信息面板" DOM 抓取测试 v1 ===
// 用法:
//   1. 在千牛聊天某个买家(确保右侧客服面板有数据)
//   2. 右键这个面板 → 检查(或 Ctrl+Shift+I 选中面板 webview)
//   3. F12 console → 粘进这段 → Enter
//   4. 看 console.table 输出 + 全局 window.__qnPanel 留着用
//
// 不需要 Python 端配合,纯 DOM scrape,验证选择器是否在你的环境下命中。

(function () {
  function txt(sel, root = document) {
    const e = root.querySelector(sel);
    return e ? (e.innerText || e.textContent || '').trim() : '';
  }
  function all(sel, root = document) {
    return [...root.querySelectorAll(sel)];
  }

  // ---------- 买家基础 ----------
  const buyerNick = txt('.MemberName--memberName--k1HYNly');

  // 信用分:从 <img alt="买家信用分1157分">
  let creditScore = null;
  const creditImg = document.querySelector('img[alt^="买家信用分"]');
  if (creditImg) {
    const m = (creditImg.alt || '').match(/(\d+)/);
    if (m) creditScore = +m[1];
  }
  // 信用 stars 数(可选,看几颗钻)
  const creditStars = all('.CreditLevel--memberCredit--mIL83Rg img').length;

  // 好评率
  const goodRate = txt('.GoodRate--memberEvaluate--ZQAiVnV span');

  // 会员等级(超级/高级/普通,DOM 上是不同 wrap class)
  let vipLevel = '';
  if (document.querySelector('.VipLevel--superVip--iq7TQzB')) vipLevel = '超级';
  else if (document.querySelector('.VipLevel--seniorVip--xxx, [class*="seniorVip"]')) vipLevel = '高级';
  else if (document.querySelector('[class*="VipLevel"]'))   vipLevel = '普通';

  // 店铺身份(会员/粉丝/客户标记)
  const shopIdentity = {
    member: !!document.querySelector('[class*="MemberLevel--"]'),
    member_label: txt('[class*="MemberLevel--"] span'),
    fans: !!document.querySelector('[class*="Fans--"]'),
    fans_label: txt('[class*="Fans--"] span'),
    customer_type: txt('[class*="OldCustomer--"] span'),  // 新客/老客
  };

  // 店铺消费 + 优惠券
  const consumeNodes = all('.MemberDesc--descItem--Z7LI1Qo').map(e => e.innerText.trim());
  const couponMatch = (txt('.MemberDesc--couponNum--SpokCdY') || '').match(/(\d+)/);
  const coupons = couponMatch ? +couponMatch[1] : null;

  // ---------- 足迹(实时浏览商品)----------
  const footprint = all('.GoodsList--goods--a7isgmf').map(g => {
    const img = g.querySelector('img');
    const src = img ? img.src : '';
    // 商品 ID 从 img 文件名抽:..._!!<itemId>-<idx>-item_pic.png
    const m = src.match(/!!(\d{10,})-/);
    return {
      item_id: m ? m[1] : null,
      img: src,
      price: txt('.GoodsList--price--HPIXtH3', g),
      when: txt('.GoodsList--extra--D5yvaxr', g),     // "今天"/"昨天"/具体日期
    };
  });

  // ---------- 订单 ----------
  const ordersEmpty = !!document.querySelector('.OrderHandle--empty--tVevFep');
  // 有订单时 list 节点(具体 class 暂不知,等真有订单时打印 .ws-collapse-content 里 ModuleContainer 看)
  const orders = ordersEmpty ? [] :
    all('[class*="OrderItem--"], [class*="orderItem"]').map(o => ({
      raw: (o.innerText || '').slice(0, 200),
    }));

  // ---------- 备注(已添加备注)----------
  const remark = txt('[class*="Remark--remarkContent--"], [class*="remark"]:not([class*="btn"])') || '';

  // ---------- 当前 conversation(panel webview 也可能有 globals)----------
  let conv = null;
  try { conv = window._conversationId || (window.qn && window.qn._conv) || null; } catch (e) {}

  // ---------- 结果 ----------
  const out = {
    timestamp: new Date().toISOString(),
    buyer_nick: buyerNick,
    credit_score: creditScore,
    credit_stars: creditStars,
    good_rate: goodRate,
    vip_level: vipLevel,
    shop_identity: shopIdentity,
    shop_consume: consumeNodes,
    coupons: coupons,
    remark: remark,
    footprint: footprint,
    orders_empty: ordersEmpty,
    orders: orders,
    conv_globals: conv,
  };

  console.log('%c[panel_test] 抓取完成 ↓', 'color:#08c;font-weight:bold;font-size:14px');
  console.log(out);
  console.log('%c买家信息', 'color:#0a0;font-weight:bold');
  console.table({
    昵称: out.buyer_nick,
    信用分: out.credit_score,
    钻数: out.credit_stars,
    好评率: out.good_rate,
    会员等级: out.vip_level,
    新老客: out.shop_identity.customer_type,
    优惠券: out.coupons,
    备注: out.remark || '(无)',
  });
  if (out.footprint.length) {
    console.log('%c足迹商品(实时浏览)', 'color:#f80;font-weight:bold');
    console.table(out.footprint);
  } else {
    console.log('%c足迹: 空', 'color:#888');
  }
  if (out.orders_empty) console.log('%c历史订单: 空', 'color:#888');
  else console.log('%c订单数:', 'color:#0a0', out.orders.length);

  // 留全局给 Python eval(如果后面接桥)/ 给手动检查用
  window.__qnPanel = out;
  console.log('%c→ window.__qnPanel 已存,后续可在 console 复用', 'color:#08c');
  return out;
})();
