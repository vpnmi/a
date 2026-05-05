/**
 * 注入到 OpenWebUI /auth 页面的脚本.
 * v2: 更激进 + 更多 console 日志便于调试.
 */
(function () {
  if (window.__tj_auth_inject_loaded) return;
  window.__tj_auth_inject_loaded = true;

  // 主动清理任何残留的旧 banner (防御: 早期版本注入过)
  function killBanner() {
    const b = document.getElementById('__tj_loaded_marker');
    if (b) b.remove();
  }
  killBanner();
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', killBanner);
  }
  // SPA 路由变化或 DOM 重建后再清一次
  new MutationObserver(killBanner).observe(document.documentElement, { childList: true, subtree: true });

  const STYLE = `
    .__tj_codefield { margin-top: 1rem; padding: 0; }
    .__tj_codefield label { display: block; margin-bottom: 0.5rem; font-weight: 600; font-size: 0.875rem; }
    .__tj_codefield input { width: 100%; padding: 0.625rem 0.875rem; border: 1px solid #d1d5db; border-radius: 0.5rem;
      font-family: ui-monospace, monospace; text-transform: uppercase; font-size: 0.875rem; background: #f3f4f6; color: #111; }
    .__tj_codefield input:focus { outline: none; border-color: #4f46e5; background: #fff; }
    .__tj_codefield .hint { font-size: 0.75rem; color: #6b7280; margin-top: 0.4rem; }
    .__tj_codefield .err { color: #dc2626; font-size: 0.875rem; margin-top: 0.5rem; padding: 0.5rem; background: #fee2e2; border-radius: 0.5rem; }
    .__tj_codefield .ok { color: #065f46; background: #d1fae5; padding: 0.5rem 0.75rem; border-radius: 0.5rem; margin-top: 0.5rem; font-size: 0.875rem; }
  `;
  const styleEl = document.createElement('style');
  styleEl.textContent = STYLE;
  (document.head || document.documentElement).appendChild(styleEl);

  function isSignupForm(form) {
    const inputs = form.querySelectorAll('input');
    if (inputs.length < 3) return false;
    let hasEmail = false, hasPwd = false, hasName = false;
    for (const i of inputs) {
      const type = (i.type || '').toLowerCase();
      const autoc = (i.autocomplete || '').toLowerCase();
      const name = (i.name || '').toLowerCase();
      const ph = (i.placeholder || '').toLowerCase();
      if (type === 'email' || autoc === 'email' || name === 'email' || ph.includes('邮箱') || ph.includes('email')) hasEmail = true;
      if (type === 'password') hasPwd = true;
      if (autoc === 'name' || name === 'name' || ph.includes('名称') || ph.includes('name') || ph.includes('用户名')) hasName = true;
    }
    return hasEmail && hasPwd && hasName;
  }

  function getInputs(form) {
    let email = null, password = null, nameI = null;
    for (const i of form.querySelectorAll('input')) {
      const type = (i.type || '').toLowerCase();
      const autoc = (i.autocomplete || '').toLowerCase();
      const ph = (i.placeholder || '').toLowerCase();
      if (type === 'email' && !email) email = i;
      else if (type === 'password' && !password) password = i;
      else if ((autoc === 'name' || ph.includes('名称') || ph.includes('用户名') || ph.includes('name')) && !nameI) nameI = i;
    }
    return { email, password, nameI };
  }

  function injectField(form) {
    if (form.querySelector('.__tj_codefield')) return false;
    const { email, password, nameI } = getInputs(form);
    if (!password) return false;

    console.log('[tj-inject] injecting code field after password');

    const wrapper = document.createElement('div');
    wrapper.className = '__tj_codefield';
    wrapper.innerHTML = `
      <label>激活码 *</label>
      <input type="text" autocomplete="off" placeholder="GROK-XXXX-XXXX-XXXX-XXXX" required>
      <div class="hint">在淘宝 / 爱发电购买后, 输入这里直接激活</div>
      <div class="err" style="display:none;"></div>
    `;

    // 找密码所在的最近的 div, 在它后面插
    const pwdContainer = password.closest('.flex, .w-full, div') || password.parentElement;
    if (pwdContainer && pwdContainer.parentElement) {
      pwdContainer.parentElement.insertBefore(wrapper, pwdContainer.nextSibling);
    } else {
      form.appendChild(wrapper);
    }

    // 拦截提交
    form.addEventListener('submit', async (e) => {
      const codeInput = wrapper.querySelector('input');
      const errBox = wrapper.querySelector('.err');
      const code = (codeInput.value || '').trim().toUpperCase();
      codeInput.value = code;

      // 如果不是注册模式 (动态切换到登录), 不拦截
      if (!isSignupForm(form)) return;

      e.preventDefault();
      e.stopImmediatePropagation();
      errBox.style.display = 'none';

      if (!code) {
        errBox.textContent = '请输入激活码';
        errBox.style.display = 'block';
        return;
      }

      const { email, password, nameI } = getInputs(form);
      const eVal = email ? email.value.trim().toLowerCase() : '';
      const pVal = password ? password.value : '';
      const nVal = nameI ? nameI.value.trim() : '';

      if (!eVal || !pVal || !nVal) {
        errBox.textContent = '请填写邮箱/姓名/密码';
        errBox.style.display = 'block';
        return;
      }

      const submitBtn = form.querySelector('button[type=submit]') || form.querySelector('button');
      const ot = submitBtn ? submitBtn.textContent : '';
      if (submitBtn) { submitBtn.disabled = true; submitBtn.textContent = '注册中...'; }

      try {
        const resp = await fetch('/user/signup', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ email: eVal, password: pVal, name: nVal, code }),
        });
        const text = await resp.text();
        let data; try { data = JSON.parse(text); } catch (_) { data = { detail: text }; }
        if (!resp.ok) {
          errBox.textContent = '注册失败: ' + (data.detail || `HTTP ${resp.status}`);
          errBox.style.display = 'block';
          if (submitBtn) { submitBtn.disabled = false; submitBtn.textContent = ot; }
          return;
        }

        localStorage.setItem('token', data.token);
        document.cookie = `token=${data.token}; path=/; max-age=2592000; SameSite=Lax`;

        const okMsg = document.createElement('div');
        okMsg.className = 'ok';
        okMsg.innerHTML = `✓ 注册成功! ${data.redeemed.platform} 充值 ¥${(data.redeemed.amount_cents/100).toFixed(2)}, 即将进入聊天...`;
        wrapper.appendChild(okMsg);

        setTimeout(() => { location.href = '/'; }, 1200);
      } catch (err) {
        errBox.textContent = '网络错误: ' + err.message;
        errBox.style.display = 'block';
        if (submitBtn) { submitBtn.disabled = false; submitBtn.textContent = ot; }
      }
    }, true);
    return true;
  }

  function tryInject() {
    const forms = document.querySelectorAll('form');
    let injected = 0;
    for (const form of forms) {
      if (form.__tj_done) continue;
      if (isSignupForm(form)) {
        if (injectField(form)) {
          form.__tj_done = true;
          injected++;
          console.log('[tj-inject] injected into form', form);
        }
      }
    }
    return injected > 0;
  }

  function shouldRun() {
    return location.pathname === '/auth' || location.pathname.startsWith('/auth/');
  }

  function start() {
    if (!shouldRun()) {
      console.log('[tj-inject] not on /auth, skipping');
      return;
    }
    console.log('[tj-inject] starting MutationObserver on body');
    tryInject();
    const obs = new MutationObserver(() => { tryInject(); });
    obs.observe(document.body, { childList: true, subtree: true });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }

  // SPA 路由变化时重试
  window.addEventListener('popstate', () => setTimeout(tryInject, 200));
  const _push = history.pushState;
  history.pushState = function () { _push.apply(this, arguments); setTimeout(start, 200); };

  // ============================================================
  // 模型 dropdown 过滤 — 按当前 OpenWebUI 用户激活的平台隐藏其他平台模型.
  // 工作方式: monkey-patch fetch, 拦截 OpenWebUI 拉模型的响应, 按 model id 平台前缀过滤.
  // 安全: 前端能伪造 → 但 chat_completions 时 gateway 仍按 user_id 鉴权, 没激活的平台调用会 "余额不足"
  // ============================================================
  (function setupModelFilter() {
    const GATEWAY_BASE = 'https://api.tejiaapi.com';   // gateway 公网入口 (CORS 允许 *)
    // 已知平台 → model id 前缀映射. 新增平台时加这里.
    const PLATFORM_PREFIXES = {
      gemini: ['gemini-', 'gemini'],
      grok:   ['grok-', 'grok'],
      claude: ['claude-', 'claude'],
      openai: ['gpt-', 'o1-', 'o3-', 'o4-', 'chatgpt-', 'openai-'],
    };
    function modelToPlatform(modelId) {
      const id = String(modelId || '').toLowerCase();
      for (const [plat, prefixes] of Object.entries(PLATFORM_PREFIXES)) {
        if (prefixes.some(p => id.startsWith(p))) return plat;
      }
      return null;   // 不能识别的 → 默认放行 (避免误隐藏自定义模型)
    }

    // 缓存 + 异步取激活平台 (5min TTL, 防每次请求都打 gateway)
    let _platCache = null;
    let _platCacheAt = 0;
    async function getActivatedPlatforms() {
      const now = Date.now();
      if (_platCache && (now - _platCacheAt) < 5 * 60 * 1000) return _platCache;
      // 从 OpenWebUI 全局拿当前 user id (Svelte store 在 window.__SVELTE_STORE__... 不一定可见,
      // 退路: 调 OpenWebUI /api/v1/auths/ 拿)
      let userId = null;
      try {
        const r = await fetch('/api/v1/auths/', { credentials: 'include' });
        if (r.ok) {
          const u = await r.json();
          userId = u?.id || null;
        }
      } catch {}
      if (!userId) {
        console.log('[tj-filter] no user_id, skip filter');
        _platCache = null;
        return null;          // 没 user → 不过滤 (匿名访问 / 调试场景)
      }
      try {
        const r2 = await fetch(`${GATEWAY_BASE}/user/activated-platforms?user_id=${encodeURIComponent(userId)}`);
        const data = await r2.json();
        _platCache = new Set(data.activated || []);
        _platCacheAt = now;
        console.log(`[tj-filter] user=${userId.slice(0, 8)} activated=`, [..._platCache]);
        return _platCache;
      } catch (e) {
        console.warn('[tj-filter] gateway /user/platforms failed:', e);
        return null;
      }
    }

    // monkey-patch fetch — 拦截 /api/models* 响应做过滤
    const origFetch = window.fetch;
    window.fetch = async function (...args) {
      const resp = await origFetch.apply(this, args);
      try {
        const url = typeof args[0] === 'string' ? args[0] : args[0]?.url || '';
        // OpenWebUI 拉模型列表的端点: /api/models, /openai/models, /api/models/base 等
        if (!/\/(api|openai)\/models(\?|$|\/)/.test(url)) return resp;
        const ct = resp.headers.get('content-type') || '';
        if (!ct.includes('application/json')) return resp;
        const cloned = resp.clone();
        const body = await cloned.json();
        // body 可能是 {data:[...]} (OpenAI 风格) 或 [...] (OpenWebUI 自己风格)
        const list = Array.isArray(body) ? body : (Array.isArray(body?.data) ? body.data : null);
        if (!list || list.length === 0) return resp;
        const activated = await getActivatedPlatforms();
        if (activated === null) return resp;    // 拿不到激活信息 → 不过滤兜底
        const before = list.length;
        const filtered = list.filter(m => {
          const id = m?.id || m?.model || '';
          const plat = modelToPlatform(id);
          if (plat === null) return true;       // 不能识别平台 → 默认显示
          return activated.has(plat);            // 平台激活了 → 显示
        });
        if (filtered.length === before) return resp;   // 没变化, 直接返原 resp
        console.log(`[tj-filter] ${url}: ${before} → ${filtered.length} models (hidden: ${before - filtered.length})`);
        const newBody = Array.isArray(body) ? filtered : { ...body, data: filtered };
        return new Response(JSON.stringify(newBody), {
          status: resp.status, statusText: resp.statusText, headers: resp.headers,
        });
      } catch (e) {
        console.warn('[tj-filter] patch fetch error:', e);
        return resp;
      }
    };
    console.log('[tj-filter] model dropdown filter installed');
  })();
})();
