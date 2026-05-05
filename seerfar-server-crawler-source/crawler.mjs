/**
 * crawler.mjs — Puppeteer 爬虫（多维度搜索 + 翻页重试 + 24h 不间断）
 * 通过模拟操作 seerfar 网页，从 XHR 拦截数据
 */
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import puppeteer from 'puppeteer-core';

const __crawlerDir = path.dirname(fileURLToPath(import.meta.url));

const SITE_CONFIG = {
  seerfar: {
    loginUrl: 'https://www.seerfar.cn/admin/sign-in.html',
    homeUrl: 'https://www.seerfar.cn/admin/index.html',
    searchUrl: 'https://www.seerfar.cn/admin/product-search.html',
    loginPathHint: 'sign-in',
    hostHints: ['seerfar.cn', 'seerfar.com'],
  },
  yemeidata: {
    loginUrl: 'https://yemeidata.com/workbench/login',
    homeUrl: 'https://yemeidata.com/workbench/selection/hot',
    searchUrl: 'https://yemeidata.com/workbench/selection/hot',
    loginPathHint: '/workbench/login',
    hostHints: ['yemeidata.com'],
  },
};

let crawlerSource = 'seerfar';

function getSiteConfig() {
  return SITE_CONFIG[crawlerSource] || SITE_CONFIG.seerfar;
}

export function setCrawlerSource(source = 'seerfar') {
  const normalized = String(source || 'seerfar').toLowerCase();
  crawlerSource = SITE_CONFIG[normalized] ? normalized : 'seerfar';
  log(`抓取源切换: ${crawlerSource}`);
}

export function getCrawlerSource() {
  return crawlerSource;
}

/**
 * 解析本机 Chrome/Chromium 路径（支持 Windows / macOS / Linux）。
 * 可通过环境变量 CHROME_PATH 或 PUPPETEER_EXECUTABLE_PATH 覆盖。
 */
function resolveChromeExecutable() {
  const env = process.env.CHROME_PATH || process.env.PUPPETEER_EXECUTABLE_PATH;
  if (env && fs.existsSync(env)) return env;

  const candidates = [];
  if (process.platform === 'win32') {
    const local = process.env.LOCALAPPDATA || '';
    const pf = process.env.PROGRAMFILES || 'C:\\Program Files';
    const pf86 = process.env['PROGRAMFILES(X86)'] || 'C:\\Program Files (x86)';
    candidates.push(
      path.join(pf, 'Google/Chrome/Application/chrome.exe'),
      path.join(pf86, 'Google/Chrome/Application/chrome.exe'),
      path.join(local, 'Google/Chrome/Application/chrome.exe'),
      path.join(pf, 'Microsoft/Edge/Application/msedge.exe'),
      path.join(pf, 'Chromium/Application/chrome.exe'),
    );
  } else if (process.platform === 'darwin') {
    candidates.push(
      '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
      '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
      '/Applications/Chromium.app/Contents/MacOS/Chromium',
    );
  } else {
    candidates.push(
      '/usr/lib64/chromium-browser/headless_shell',
      '/usr/bin/chromium-browser',
      '/usr/bin/chromium',
      '/usr/bin/google-chrome-stable',
      '/usr/bin/google-chrome',
    );
  }

  for (const c of candidates) {
    if (c && fs.existsSync(c)) return c;
  }

  const fallback = process.platform === 'win32'
    ? 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'
    : '/usr/lib64/chromium-browser/headless_shell';
  console.log(`[crawler] 未在常见路径找到浏览器，将尝试: ${fallback}。请安装 Chrome 或设置环境变量 CHROME_PATH`);
  return fallback;
}

let browser = null;
let page = null;
let browserStartedAt = 0;
let _requestInterceptionSetUp = false;

const CRAWLER_DEBUG = process.env.CRAWLER_DEBUG === '1' || process.env.CRAWLER_DEBUG === 'true';
/** 设为 1 时不拦截图片/字体，避免少数 SPA 因资源未加载而不发列表接口 */
const CRAWLER_NO_BLOCK_RESOURCES = process.env.CRAWLER_NO_BLOCK_RESOURCES === '1' || process.env.CRAWLER_NO_BLOCK_RESOURCES === 'true';

/** 每次 sleep 附加的随机毫秒上界；设为 0 可关闭抖动（更快，略易被识别为机器） */
const CRAWLER_SLEEP_JITTER_MS = Math.max(0, Number.parseInt(String(process.env.CRAWLER_SLEEP_JITTER_MS ?? '200'), 10) || 0);

/** page.goto / waitForNavigation 的 waitUntil；默认 networkidle2；可设 load 或 domcontentloaded 显著加快导航（若页面偶发未就绪可改回） */
const GOTO_WAIT_ALLOWED = new Set(['networkidle0', 'networkidle2', 'load', 'domcontentloaded', 'commit']);
function getGotoWaitUntil() {
  const w = String(process.env.CRAWLER_GOTO_WAIT_UNTIL || 'networkidle2').trim();
  return GOTO_WAIT_ALLOWED.has(w) ? w : 'networkidle2';
}
const GOTO_WAIT_UNTIL = getGotoWaitUntil();

function sleep(ms) {
  const jitter = CRAWLER_SLEEP_JITTER_MS > 0 ? Math.random() * CRAWLER_SLEEP_JITTER_MS : 0;
  return new Promise((r) => setTimeout(r, ms + jitter));
}
function withTimeout(promise, ms, timeoutMsg) {
  let t = null;
  return Promise.race([
    promise,
    new Promise((_, reject) => {
      t = setTimeout(() => reject(new Error(timeoutMsg)), ms);
    }),
  ]).finally(() => { if (t) clearTimeout(t); });
}

let _externalLogFn = null;
export function setLogFunction(fn) { _externalLogFn = fn; }
function log(msg) {
  const line = `[${new Date().toISOString()}] [crawler] ${msg}`;
  try { console.log(line); } catch {}
  if (typeof _externalLogFn === 'function') { try { _externalLogFn(msg); } catch {} }
}

// ─── 浏览器管理 ───

async function applyStealthToPage(p) {
  await p.evaluateOnNewDocument(() => {
    Object.defineProperty(navigator, 'webdriver', { get: () => false });
    Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN', 'zh', 'en-US', 'en'] });
    Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
    const origQuery = window.navigator.permissions.query;
    window.navigator.permissions.query = (parameters) =>
      parameters.name === 'notifications'
        ? Promise.resolve({ state: Notification.permission })
        : origQuery(parameters);
    window.chrome = { runtime: {}, loadTimes: () => {}, csi: () => {} };
  });
}

function setupRequestInterception(p) {
  if (_requestInterceptionSetUp) return;
  if (CRAWLER_NO_BLOCK_RESOURCES) {
    log('CRAWLER_NO_BLOCK_RESOURCES: 不拦截图片/字体');
    return;
  }
  p.setRequestInterception(true).then(() => {
    _requestInterceptionSetUp = true;
    p.on('request', (req) => {
      if (req.isInterceptResolutionHandled?.()) return;
      const type = req.resourceType();
      if (type === 'image' || type === 'font' || type === 'media') {
        req.abort().catch(() => {});
      } else {
        req.continue().catch(() => {});
      }
    });
  }).catch(() => {});
}

export async function initBrowser() {
  if (browser) {
    const age = Date.now() - browserStartedAt;
    if (age > 2 * 60 * 60 * 1000) {
      log('浏览器运行超过2小时，重启...');
      await closeBrowser();
    } else {
      return;
    }
  }
  const executablePath = resolveChromeExecutable();
  log(`启动浏览器: ${executablePath}`);
  if (GOTO_WAIT_UNTIL !== 'networkidle2') {
    log(`page.goto / waitForNavigation 使用 waitUntil=${GOTO_WAIT_UNTIL}（默认 networkidle2；不稳时可 unset CRAWLER_GOTO_WAIT_UNTIL）`);
  }
  _requestInterceptionSetUp = false;
  browser = await puppeteer.launch({
    executablePath, headless: 'new',
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage', '--disable-gpu',
      '--disable-extensions', '--disable-background-networking', '--disable-default-apps',
      '--disable-sync', '--disable-translate', '--disable-component-update',
      '--disable-blink-features=AutomationControlled',
      '--disable-features=IsolateOrigins,site-per-process'],
  });
  browserStartedAt = Date.now();
  page = await browser.newPage();
  await page.setViewport({ width: 1920, height: 1080 });
  await page.setUserAgent('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36');
  await page.setExtraHTTPHeaders({
    'Accept-Language': 'zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7',
  });
  await applyStealthToPage(page);
  setupRequestInterception(page);
  log('浏览器已启动（含反检测）');
}

export async function closeBrowser() {
  if (browser) {
    try { await browser.close(); } catch {}
    browser = null; page = null;
    _requestInterceptionSetUp = false;
  }
}

// ─── 登录 ───

async function refreshPage() {
  if (!browser) return;
  _requestInterceptionSetUp = false;
  let newPage = false;
  try {
    const pages = await browser.pages();
    if (pages.length > 0) {
      page = pages[pages.length - 1];
    } else {
      page = await browser.newPage();
      newPage = true;
    }
  } catch {
    page = await browser.newPage();
    newPage = true;
  }
  await page.setViewport({ width: 1920, height: 1080 });
  await page.setUserAgent('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36');
  await page.setExtraHTTPHeaders({ 'Accept-Language': 'zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7' });
  if (newPage) await applyStealthToPage(page);
  setupRequestInterception(page);
}

export async function loginSeerfar(email, password) {
  if (!page) await initBrowser();
  const site = getSiteConfig();
  log(`登录(${crawlerSource}): ${email}`);
  try {
    await page.goto(site.loginUrl, { waitUntil: GOTO_WAIT_UNTIL, timeout: 30000 });
  } catch (e) {
    if (/detached|destroyed|closed/i.test(e.message)) {
      log('页面 frame 已分离，重新获取...');
      await refreshPage();
      await page.goto(site.loginUrl, { waitUntil: GOTO_WAIT_UNTIL, timeout: 30000 });
    } else throw e;
  }
  await sleep(2000);

  let emailInput = await page.$('input[name=email]');
  let pwdInput = await page.$('input[name=password]');
  if (!emailInput || !pwdInput) {
    emailInput = await page.$('input[type=email], input[type=text], input[name=username], input[name=phone]');
    pwdInput = await page.$('input[type=password]');
  }
  if (!emailInput || !pwdInput) { log('登录页面加载失败'); return null; }
  await emailInput.click({ clickCount: 3 });
  await emailInput.type(email, { delay: 30 });
  await pwdInput.click({ clickCount: 3 });
  await pwdInput.type(password, { delay: 30 });
  await sleep(300);

  const loginBtn = await page.$('button.btn-primary') || await page.$('button[type=submit]') || await page.$('.login-btn, .submit-btn');
  if (loginBtn) await loginBtn.click();
  else await page.keyboard.press('Enter');

  try { await page.waitForNavigation({ waitUntil: GOTO_WAIT_UNTIL, timeout: 15000 }); } catch {}
  await sleep(3000);

  try {
    const url = await page.url();
    if (!url.includes(site.loginPathHint)) {
      log('登录成功');
      return 'ok';
    }
    log('登录可能失败: ' + url);
  } catch (e) {
    if (/detached|destroyed|closed/i.test(e.message)) {
      log('登录后页面跳转，重新获取 page...');
      await refreshPage();
      const url = await page.url();
      log(`登录后 URL: ${url}`);
      if (!url.includes(site.loginPathHint)) { log('登录成功（重定向后）'); return 'ok'; }
    } else throw e;
  }
  return null;
}

export async function ensureLoggedIn(email, password) {
  if (!page || !browser) await initBrowser();
  const site = getSiteConfig();
  try {
    let url = '';
    try {
      url = await page.url();
    } catch {
      await refreshPage();
      url = await page.url();
    }

    const onLoginPage = url.includes(site.loginPathHint);
    const outOfSite = !url || !site.hostHints.some((h) => url.includes(h));

    if (onLoginPage || outOfSite) {
      log('需要登录...');
      await loginSeerfar(email, password);
      await sleep(2000);

      try {
        await page.goto(site.homeUrl, { waitUntil: GOTO_WAIT_UNTIL, timeout: 20000 });
      } catch (e2) {
        if (/detached|destroyed|closed/i.test(e2.message)) {
          await refreshPage();
          await page.goto(site.homeUrl, { waitUntil: GOTO_WAIT_UNTIL, timeout: 20000 });
        } else {
          throw e2;
        }
      }

      await sleep(2000);
      const afterUrl = await page.url();
      if (afterUrl.includes(site.loginPathHint)) {
        await closeBrowser();
        await initBrowser();
        await loginSeerfar(email, password);
        await sleep(2000);
      }
    }
  } catch (e) {
    log('登录状态检查异常，重新初始化: ' + e.message);
    await closeBrowser();
    await initBrowser();
    await loginSeerfar(email, password);
  }
}

// ─── XHR 拦截 ───

function extractRecordsAndTotal(json) {
  const j = json || {};
  const totalRaw = j?.data?.total ?? j?.data?.totalCount ?? j?.total ?? j?.data?.pagination?.total;
  const total = totalRaw === undefined ? undefined : (Number(totalRaw) || 0);

  const candidates = [
    { path: 'data.records', get: () => j?.data?.records },
    { path: 'records', get: () => j?.records },
    { path: 'data.list', get: () => j?.data?.list },
    { path: 'list', get: () => j?.list },
    { path: 'data.items', get: () => j?.data?.items },
    { path: 'items', get: () => j?.items },
    { path: 'data.rows', get: () => j?.data?.rows },
    { path: 'data.products', get: () => j?.data?.products },
    { path: 'data.productList', get: () => j?.data?.productList },
    { path: 'data.content', get: () => j?.data?.content },
    { path: 'data.result.records', get: () => j?.data?.result?.records },
    { path: 'data.result.list', get: () => j?.data?.result?.list },
    { path: 'data.result.items', get: () => j?.data?.result?.items },
    { path: 'result.records', get: () => j?.result?.records },
    { path: 'body.records', get: () => j?.body?.records },
    { path: 'data.data.records', get: () => j?.data?.data?.records },
    { path: 'data.data.list', get: () => j?.data?.data?.list },
    { path: 'data.data.items', get: () => j?.data?.data?.items },
  ];

  const found = [];
  for (const c of candidates) {
    let records;
    try { records = c.get(); } catch { records = undefined; }
    if (Array.isArray(records)) found.push({ path: c.path, records, len: records.length });
  }

  if (!found.length) {
    const signalKeys = ['nmId', 'nm_id', 'nmID', 'vendorCode', 'sku', 'productId', 'offerId',
      'monthlySales', 'monthlyRevenue', 'price', 'sales', 'revenue', 'brandName', 'sellerName',
      'categoryInfo', 'reviewRating', 'grossMargin', 'productUrl', 'imageUrl', 'fulfillment',
      'salesRate', 'revenueRate', 'reviewCount', 'originSales', 'naturalRank', 'adRank', 'categoryRank'];
    const maxDepth = 8;
    const maxArrays = 48;
    let visitedArrays = 0;
    let best = null;

    const getSignalScore = (arr) => {
      const sample = arr.slice(0, 3).filter(v => v && typeof v === 'object');
      if (!sample.length) return 0;
      let score = 0;
      for (const obj of sample) {
        for (const k of signalKeys) {
          if (obj[k] !== undefined && obj[k] !== null && obj[k] !== '') score += 1;
        }
      }
      return score;
    };

    const walk = (node, depth) => {
      if (!node || depth > maxDepth || visitedArrays >= maxArrays) return;
      if (Array.isArray(node)) {
        visitedArrays++;
        if (node.length === 0) return;
        if (node.some(v => v && typeof v === 'object')) {
          const len = node.length;
          const sig = getSignalScore(node);
          const score = (len > 0 ? 100000 : 0) + len + sig;
          if (!best || score > best.score) {
            best = { records: node, score, matchedPath: 'fallbackScan' };
          }
        }
        return;
      }
      if (typeof node === 'object') {
        for (const k of Object.keys(node)) {
          if (visitedArrays >= maxArrays) break;
          walk(node[k], depth + 1);
        }
      }
    };

    walk(j, 0);
    if (best && best.score > 100002) return { records: best.records, total, matchedPath: best.matchedPath };
    return { records: null, total, matchedPath: null };
  }

  let best = found[0];
  for (const f of found) {
    const bestNonEmpty = best.len > 0;
    const fNonEmpty = f.len > 0;
    if (fNonEmpty && !bestNonEmpty) best = f;
    else if (fNonEmpty === bestNonEmpty && f.len > best.len) best = f;
  }

  return { records: best.records, total, matchedPath: best.path };
}

let _lastSeenResponseFingerprint = '';
let _lastSearchRequestInfo = null;

function waitForSearchResponse(timeoutMs = 35000) {
  return new Promise((resolve) => {
    let done = false;
    const samples = [];
    let bestExtracted = null;
    const pushSample = (s) => { if (samples.length < 20) samples.push(s); };
    const startTs = Date.now();

    const handler = async (response) => {
      if (done) return;
      try {
        const url = response.url();
        const status = response.status();
        if (status < 200 || status >= 400) return;

        const lurl = String(url || '').toLowerCase();
        const trustedHost = lurl.includes('seerfar.cn') || lurl.includes('seerfar.com') || lurl.includes('yemeidata.com');

        const isProductSearchApi = lurl.includes('/product-report/product/search') && !lurl.includes('getdateselect');
        if (isProductSearchApi) log(`[xhr] 命中产品搜索接口: ${url.substring(0, 150)}`);
        const contentType = (response.headers()['content-type'] || '').toLowerCase();
        const looksJsonCt = contentType.includes('json') || contentType.includes('javascript')
          || contentType.includes('text/plain') || contentType.includes('application/problem')
          || contentType.includes('octet-stream');

        if (!trustedHost && !looksJsonCt) return;

        const skipPatterns = ['google-analytics', 'googletagmanager', 'doubleclick', 'facebook.net',
          'hotjar', 'sentry.io', 'browser.sentry',
          '.css', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.woff', '.woff2', 'favicon.ico',
          '/notification/', '/user-center/', '/dashboard/', '/i18n/', 'categorytree.txt'];
        if (!isProductSearchApi && skipPatterns.some(p => lurl.includes(p))) return;

        if (!trustedHost) {
          const isLikelyApi = lurl.includes('api') || lurl.includes('product') || lurl.includes('search')
            || lurl.includes('list') || lurl.includes('page') || lurl.includes('records')
            || lurl.includes('data') || lurl.includes('query') || lurl.includes('report')
            || lurl.includes('catalog') || lurl.includes('offer') || lurl.includes('goods')
            || lurl.includes('result') || lurl.includes('grid') || lurl.includes('table')
            || lurl.includes('rank') || lurl.includes('hot') || lurl.includes('spu')
            || lurl.includes('wildberries') || lurl.includes('ozon');
          if (!isLikelyApi) return;
        }

        let text;
        try {
          text = await response.text();
          if (!text || !text.trim()) return;
          if (text.length > 6_000_000) return;
          const t0 = text.trimStart();
          if (t0.startsWith('<') && !t0.includes('{')) return;
        } catch (e) {
          if (CRAWLER_DEBUG) log(`读取响应体失败: ${url?.substring(0, 100)} — ${e.message}`);
          return;
        }

        let json;
        try {
          json = JSON.parse(text);
        } catch (e) {
          if (CRAWLER_DEBUG) log(`JSON 解析跳过: ${url?.substring(0, 120)} — ${e.message}`);
          return;
        }
        const extracted = extractRecordsAndTotal(json);

        pushSample({
          url: url?.substring(0, 160),
          matchedPath: extracted.matchedPath,
          total: extracted.total,
          recordsLength: Array.isArray(extracted.records) ? extracted.records.length : null,
          topLevelKeys: json && typeof json === 'object' ? Object.keys(json).slice(0, 8) : [],
          elapsedMs: Date.now() - startTs,
        });

        if (Array.isArray(extracted.records)) {
          if (!bestExtracted) bestExtracted = extracted;
          else {
            const bestNE = bestExtracted.records.length > 0;
            const extractedNE = extracted.records.length > 0;
            if (extractedNE && !bestNE) bestExtracted = extracted;
            else if (extractedNE === bestNE && extracted.records.length > bestExtracted.records.length) bestExtracted = extracted;
          }

          if (extracted.records.length > 0) {
            const fingerprint = extracted.records.slice(0, 3).map(r => {
              const sku = r?.sku || r?.nmId || r?.nm_id || r?.id || '';
              return String(sku);
            }).join('|');
            if (fingerprint && fingerprint === _lastSeenResponseFingerprint) {
              log(`[xhr] 检测到重复数据（指纹相同），跳过本响应`);
              return;
            }
            _lastSeenResponseFingerprint = fingerprint;

            if (isProductSearchApi) {
              try {
                const req = response.request();
                const postData = req.postData();
                if (postData) {
                  _lastSearchRequestInfo = {
                    url: req.url(),
                    method: req.method(),
                    headers: req.headers(),
                    body: postData,
                  };
                }
              } catch {}
            }

            done = true;
            try { page.off('response', handler); } catch {}
            resolve({ records: extracted.records, total: extracted.total, matchedPath: extracted.matchedPath, samples });
          }
        }
      } catch (e) {
        if (CRAWLER_DEBUG || /detached|destroyed|closed|disposed/i.test(e.message)) {
          log(`response 处理异常: ${e.message}`);
        }
      }
    };

    try { page.on('response', handler); } catch (e) {
      log(`无法绑定 response 监听器: ${e.message}`);
      resolve({ records: null, total: undefined, matchedPath: null, samples });
      return;
    }

    setTimeout(() => {
      if (!done) {
        done = true;
        try { page.off('response', handler); } catch {}
        if (samples.length > 0) {
          try {
            const dump = { at: new Date().toISOString(), timeoutMs, sampleCount: samples.length, samples };
            fs.writeFileSync(path.join(__crawlerDir, 'crawler-last-samples.json'), JSON.stringify(dump, null, 2), 'utf-8');
            log(`已写入 ${samples.length} 条 XHR 样例到 crawler-last-samples.json`);
          } catch (e) {
            log(`写入 crawler-last-samples.json 失败: ${e.message}`);
          }
        } else {
          log(`[xhr] 超时 ${timeoutMs}ms 内未捕获到任何 XHR 响应`);
        }
        resolve(bestExtracted
          ? { records: bestExtracted.records, total: bestExtracted.total, matchedPath: bestExtracted.matchedPath, samples }
          : { records: null, total: undefined, matchedPath: null, samples });
      }
    }, timeoutMs);
  });
}

// ─── 页面操作 ───

async function navigateToSearch(platform = 'wb') {
  const site = getSiteConfig();
  log('导航到搜索页面...');

  if (crawlerSource === 'yemeidata') {
    try {
      await page.goto(site.searchUrl, { waitUntil: GOTO_WAIT_UNTIL, timeout: 45000 });
    } catch (e) {
      if (/detached|destroyed|closed/i.test(e.message)) {
        await refreshPage();
        await page.goto(site.searchUrl, { waitUntil: GOTO_WAIT_UNTIL, timeout: 45000 });
      } else throw e;
    }
    await sleep(2000);
    const url = await page.url();
    if (url.includes(site.loginPathHint)) {
      log('yemeidata 被重定向到登录页');
      return false;
    }
    try { await selectPlatform(platform); } catch {}
    await sleep(800);
    return true;
  }

  try {
    const currentUrl = await page.url();
    if (currentUrl.includes('product-search')) {
      log('已在搜索页面');
      try { await selectPlatform(platform); } catch {}
      await sleep(1500);
      return true;
    }
  } catch {
    await refreshPage();
  }

  const clicked = await page.evaluate(() => {
    const links = document.querySelectorAll('a[href*="product-search"]');
    for (const a of links) {
      if (a.href.includes('product-search')) { a.click(); return true; }
    }
    return false;
  });

  if (clicked) {
    await sleep(3000);
    const url2 = await page.url();
    if (url2.includes('product-search')) {
      log('页面内链接导航成功');
      try { await selectPlatform(platform); } catch {}
      await sleep(1500);
      return true;
    }
  }

  try {
    await page.goto(site.searchUrl, { waitUntil: GOTO_WAIT_UNTIL, timeout: 30000 });
  } catch (e) {
    if (/detached|destroyed|closed/i.test(e.message)) {
      await refreshPage();
      await page.goto(site.searchUrl, { waitUntil: GOTO_WAIT_UNTIL, timeout: 30000 });
    } else throw e;
  }
  await sleep(3000);

  const url = await page.url();
  if (url.includes(site.loginPathHint)) {
    log('被踢回登录页');
    return false;
  }

  try { await selectPlatform(platform); } catch {}
  await sleep(1500);
  return true;
}

async function selectPlatform(platform = 'wb') {
  if (crawlerSource === 'yemeidata') {
    const ok = await page.evaluate((target) => {
      const wants = String(target || 'wb').toLowerCase();
      const labels = wants === 'ozon'
        ? ['ozon', 'озон']
        : ['wildberries', 'wb', 'вайлдберриз'];
      const els = document.querySelectorAll('[role=tab], .ant-segmented-item, .ant-radio-button-wrapper, button, .tabs-item, .el-tabs__item');
      for (const el of els) {
        const txt = (el.textContent || '').trim().toLowerCase();
        if (!txt) continue;
        if (labels.some(x => txt.includes(x))) {
          el.click();
          return true;
        }
      }
      return false;
    }, platform);
    return ok;
  }

  const radios = await page.$$('input[name=platform]');
  if (!radios.length) {
    log('平台选择控件未找到，尝试其他选择器');
    // Try radio buttons, tabs, or segmented controls
    const found = await page.evaluate((target) => {
      const elements = document.querySelectorAll('[role=tab], .ant-radio-button-wrapper, .ant-segmented-item, label.radio, .platform-tab');
      for (const el of elements) {
        const text = (el.textContent || '').toLowerCase();
        if (target === 'ozon' && (text.includes('ozon') || text.includes('озон'))) {
          el.click(); return true;
        } else if (target === 'wb' && (text.includes('wild') || text.includes('wb'))) {
          el.click(); return true;
        }
      }
      return false;
    }, platform);
    return found;
  }

  const target = String(platform || '').toLowerCase();
  for (const r of radios) {
    const info = await page.evaluate((el) => {
      const value = el.getAttribute('value') || '';
      const id = el.id || '';
      const labelFor = id ? document.querySelector(`label[for="${id}"]`) : null;
      const labelWrap = el.closest('label');
      const labelText = (labelFor?.textContent || labelWrap?.textContent || '').trim();
      return { value: value.trim(), id: String(id).trim(), labelText };
    }, r);

    const combined = `${info.value} ${info.labelText} ${info.id}`.toLowerCase();
    if (target === 'ozon') {
      if (combined.includes('ozon') || combined.includes('озон')) { await r.click(); return true; }
    } else {
      if (combined.includes('wild') || combined.includes('wb') || combined.includes('berries')) { await r.click(); return true; }
    }
  }

  if (target === 'ozon' && radios[0]) { await radios[0].click(); return true; }
  if (radios[1]) { await radios[1].click(); return true; }
  await radios[0].click();
  return true;
}

async function setFilters(filters = {}) {
  const { sellerType, fulfillment, sortBy } = filters;
  if (sellerType) { try { await page.select('select[name=sellerType]', sellerType); } catch {} await sleep(300); }
  if (fulfillment) {
    try {
      const options = await page.evaluate(() => {
        const sel = document.querySelector('select[name=fulfillment]');
        return sel ? [...sel.options].map(o => ({ value: o.value, text: o.text })) : [];
      });
      const match = options.find(o => o.text.includes(fulfillment) || o.value === fulfillment);
      if (match) await page.select('select[name=fulfillment]', match.value);
    } catch {}
    await sleep(300);
  }
  if (sortBy) {
    try {
      const sortOptions = await page.evaluate(() => {
        const sel = document.querySelector('select[name=sort], select[name=orderBy], select.sort-select');
        return sel ? [...sel.options].map(o => ({ value: o.value, text: o.text })) : [];
      });
      if (sortOptions.length) {
        const match = sortOptions.find(o =>
          o.text.toLowerCase().includes(sortBy.toLowerCase()) || o.value.toLowerCase().includes(sortBy.toLowerCase())
        );
        if (match) {
          const selName = await page.evaluate(() => {
            const sel = document.querySelector('select[name=sort], select[name=orderBy], select.sort-select');
            return sel?.name || '';
          });
          if (selName) await page.select(`select[name=${selName}]`, match.value);
          log(`排序: ${match.text}`);
        }
      }
    } catch (e) { log('排序设置失败: ' + e.message); }
    await sleep(300);
  }
}

async function selectCategoryViaCascader(keyword = '') {
  if (!keyword) return false;
  const cascaderInput = await page.$('.el-cascader__search-input');
  if (!cascaderInput) { log('类目 cascader 未找到'); return false; }

  await cascaderInput.click();
  await sleep(500);
  await cascaderInput.evaluate(el => { el.value = ''; });
  await cascaderInput.type(keyword, { delay: 40 });
  await sleep(2000);

  const picked = await page.evaluate((kw) => {
    const items = document.querySelectorAll('.el-cascader__suggestion-panel .el-cascader__suggestion-item, .el-cascader-menu .el-cascader-node__label');
    for (const item of items) {
      const t = item.textContent?.trim() || '';
      if (t.includes(kw)) { item.click(); return t; }
    }
    if (items.length > 0) { items[0].click(); return items[0].textContent?.trim(); }

    const nodes = document.querySelectorAll('.el-cascader-node');
    for (const node of nodes) {
      const t = node.textContent?.trim() || '';
      if (t.includes(kw)) { node.click(); return t; }
    }
    return null;
  }, keyword);

  if (picked) {
    log(`类目选择: ${picked}`);
    await sleep(500);
    await page.keyboard.press('Escape');
    await sleep(500);
    await page.evaluate(() => {
      document.querySelectorAll('.el-cascader__dropdown, .el-popper').forEach(el => { el.style.display = 'none'; });
    });
    await sleep(500);
  } else {
    log(`类目 "${keyword}" 未在 cascader 中找到匹配`);
    await page.keyboard.press('Escape');
    await sleep(300);
  }
  return !!picked;
}

async function clickQueryButton() {
  const clicked = await page.evaluate(() => {
    const btns = [...document.querySelectorAll('button.btn-primary, button')];
    for (const btn of btns) {
      const t = btn.textContent?.trim();
      if (t === '查询' || t === 'Search' || t === 'Query') { btn.click(); return t; }
    }
    return null;
  });
  if (clicked) log(`点击: ${clicked}`);
  else log('未找到查询按钮');
  return !!clicked;
}

async function clickPresetFilter(filterName) {
  const clicked = await page.evaluate((name) => {
    const btns = [...document.querySelectorAll('button.filter-button, button')];
    for (const btn of btns) {
      const t = btn.textContent?.trim();
      if (t && t.includes(name)) { btn.click(); return t; }
    }
    return null;
  }, filterName);
  if (clicked) { log(`快捷筛选: ${clicked}`); await sleep(1000); }
  return !!clicked;
}

async function extractYemeiRecordsFromDom() {
  return page.evaluate(() => {
    const normalize = (value) => String(value || '').replace(/\s+/g, ' ').trim();
    const parseNum = (text) => {
      const cleaned = normalize(text).replace(/\u00a0/g, '').replace(/,/g, '.');
      const m = cleaned.match(/\d+(?:\.\d+)?/);
      return m ? Number(m[0]) : 0;
    };
    const pick = (root, selectors) => {
      for (const sel of selectors) {
        const node = root.querySelector(sel);
        if (node) {
          const txt = normalize(node.textContent || '');
          if (txt) return txt;
        }
      }
      return '';
    };
    const pickAttr = (root, selectors, attrs) => {
      for (const sel of selectors) {
        const node = root.querySelector(sel);
        if (!node) continue;
        for (const attr of attrs) {
          const v = normalize(node.getAttribute(attr) || '');
          if (v) return v;
        }
      }
      return '';
    };
    const getSkuFromUrl = (url) => {
      if (!url) return '';
      const fromCatalog = url.match(/\/catalog\/(\d+)/i);
      if (fromCatalog) return fromCatalog[1];
      const fromProduct = url.match(/(?:sku|id|nmId|nm_id)=([\w-]+)/i);
      if (fromProduct) return fromProduct[1];
      const digits = url.match(/(\d{6,})/);
      return digits ? digits[1] : '';
    };
    const isLikelyProductUrl = (url) => {
      if (!url) return false;
      const u = normalize(url).toLowerCase();
      if (u.includes('/workbench/') || u.includes('/dashboard') || u.includes('/selection/hot')) return false;
      if (/\/catalog\/\d{5,}/i.test(u)) return true;
      if (/\/product\//i.test(u) && /\d{5,}/.test(u)) return true;
      if (/(?:sku|nmid|nm_id|offerid|productid|id)=/.test(u) && /\d{5,}/.test(u)) return true;
      return false;
    };
    const isLikelyProductTitle = (title) => {
      const t = normalize(title);
      if (!t || t.length < 3) return false;
      const bad = ['切换ozon数据', '切换wb数据', '工作台', '仪表盘', 'dashboard', 'selection'];
      return !bad.some((k) => t.toLowerCase().includes(k.toLowerCase()));
    };
    const hashSku = (seed) => {
      const str = normalize(seed);
      if (!str) return '';
      let hash = 0;
      for (let i = 0; i < str.length; i++) {
        hash = ((hash << 5) - hash) + str.charCodeAt(i);
        hash |= 0;
      }
      return `ymd-${Math.abs(hash)}`;
    };

    const linkNodes = Array.from(document.querySelectorAll('a[href]'));
    const productLinks = linkNodes.filter((a) => {
      const href = normalize(a.getAttribute('href') || '');
      if (!href) return false;
      return /catalog|product|item|wildberries|ozon/i.test(href);
    });

    const records = [];
    const seen = new Set();

    for (const a of productLinks) {
      const hrefRaw = normalize(a.getAttribute('href') || '');
      const href = hrefRaw.startsWith('http') ? hrefRaw : new URL(hrefRaw, window.location.origin).toString();
      if (!isLikelyProductUrl(href)) continue;
      const sku = getSkuFromUrl(href);
      const card = a.closest('tr, li, .ant-card, .card, .item, .row, [class*=list], [class*=table], [class*=product]') || a.parentElement || document.body;
      const title = pick(card, ['.title', '.name', '.product-name', '.product-title', '[class*=title]', 'h1', 'h2', 'h3', 'h4']) || normalize(a.textContent || '');
      if (!isLikelyProductTitle(title)) continue;
      const imageUrl = pickAttr(card, ['img', '.ant-image-img', '[style*=background-image]'], ['src', 'data-src', 'data-original', 'data-lazy-src']);
      const priceText = pick(card, ['.price', '[class*=price]', '.amount', '[class*=amount]']);
      const salesText = pick(card, ['.sales', '[class*=sales]', '[class*=month]', '[class*=销量]']);

      const key = sku || href || title;
      if (!key || seen.has(key)) continue;
      seen.add(key);

      const fallbackSku = sku || hashSku(`${href}|${title}`);
      if (!title && !fallbackSku) continue;
      records.push({
        sku: fallbackSku,
        title,
        productUrl: href,
        imageUrl,
        price: parseNum(priceText),
        sales: Math.round(parseNum(salesText)),
        sourcePlatform: 'yemeidata',
      });
      if (records.length >= 120) break;
    }

    return records;
  });
}

async function doSearch(keyword = '') {
  if (crawlerSource === 'yemeidata') {
    if (keyword) {
      try {
        await page.evaluate((kw) => {
          const inputs = document.querySelectorAll('input[type="text"], input[placeholder], .ant-input');
          for (const inp of inputs) {
            const ph = (inp.getAttribute('placeholder') || '').toLowerCase();
            if (ph.includes('关键词') || ph.includes('搜索') || ph.includes('keyword')) {
              inp.focus();
              inp.value = '';
              inp.dispatchEvent(new Event('input', { bubbles: true }));
              inp.value = kw;
              inp.dispatchEvent(new Event('input', { bubbles: true }));
              inp.dispatchEvent(new Event('change', { bubbles: true }));
              break;
            }
          }
        }, keyword);
      } catch {}
    }

    const resultPromise = waitForSearchResponse(30000);
    await page.evaluate(() => {
      const btns = document.querySelectorAll('button, [role="button"]');
      for (const btn of btns) {
        const t = (btn.textContent || '').trim();
        if (/查询|搜索|刷新|筛选|应用/i.test(t)) {
          btn.click();
          break;
        }
      }
      window.scrollTo(0, document.body.scrollHeight * 0.4);
    });
    let first = await resultPromise;
    if (!first || !Array.isArray(first.records) || first.records.length === 0) {
      log('yemeidata 首次抓取为空，尝试 reload 后重抓...');
      const retryPromise = waitForSearchResponse(30000);
      await page.reload({ waitUntil: 'domcontentloaded', timeout: 30000 });
      first = await retryPromise;
    }
    if (!first || !Array.isArray(first.records) || first.records.length === 0) {
      const domRecords = await extractYemeiRecordsFromDom();
      if (Array.isArray(domRecords) && domRecords.length >= 5) {
        log(`yemeidata DOM 兜底命中: ${domRecords.length} 条`);
        return { records: domRecords, total: domRecords.length, matchedPath: 'dom.fallback', samples: first?.samples || [] };
      }
      if (Array.isArray(domRecords) && domRecords.length > 0) {
        log(`yemeidata DOM 兜底仅 ${domRecords.length} 条，低于阈值，判定为可疑数据，放弃入库`);
      }
    }
    return first;
  }

  if (keyword) {
    await selectCategoryViaCascader(keyword);
    await sleep(500);
  }

  _lastSeenResponseFingerprint = '';
  const resultPromise = waitForSearchResponse(35000);
  await clickQueryButton();

  let first = await resultPromise;
  if (!first || !Array.isArray(first.records) || first.records.length === 0) {
    log('首次查询未捕获到商品列表，2s 后重试...');
    if (first?.samples?.length > 0) {
      log(`  共捕获 ${first.samples.length} 条 XHR，但无有效数据。首条: ${JSON.stringify(first.samples[0]).substring(0, 200)}`);
    }
    await sleep(2000);
    _lastSeenResponseFingerprint = '';
    const retryPromise = waitForSearchResponse(25000);
    await clickQueryButton();
    const second = await retryPromise;
    if (second && Array.isArray(second.records) && second.records.length > 0) {
      log(`重试成功: ${second.records.length} 条`);
      return second;
    }
    if (!second || !Array.isArray(second?.records) || second.records.length === 0) {
      log('二次重试也无结果，尝试刷新页面后再试...');
      try {
        _lastSeenResponseFingerprint = '';
        const reloadPromise = waitForSearchResponse(35000);
        await page.reload({ waitUntil: 'domcontentloaded', timeout: 25000 });
        const reloaded = await reloadPromise;
        if (reloaded && Array.isArray(reloaded.records) && reloaded.records.length > 0) {
          log(`刷新页面后成功: ${reloaded.records.length} 条`);
          return reloaded;
        }
      } catch (e) {
        log(`刷新页面重试失败: ${e.message}`);
      }
    }
  }
  return first;
}

let _currentApiPageNum = 1;

async function goNextPageViaApi() {
  if (!_lastSearchRequestInfo?.body) return null;
  try {
    await sleep(1500);

    let bodyObj;
    try { bodyObj = JSON.parse(_lastSearchRequestInfo.body); } catch { return null; }
    bodyObj.pageNo = _currentApiPageNum;
    bodyObj.page = _currentApiPageNum;
    if (bodyObj.current != null) bodyObj.current = _currentApiPageNum;

    const freshCookies = await page.cookies();
    const cookieStr = freshCookies.map(c => `${c.name}=${c.value}`).join('; ');

    const origHeaders = _lastSearchRequestInfo.headers || {};
    const authHeaders = {};
    for (const [k, v] of Object.entries(origHeaders)) {
      const kl = k.toLowerCase();
      if (kl === 'authorization' || kl === 'token' || kl.startsWith('x-')) {
        authHeaders[k] = v;
      }
    }
    authHeaders['content-type'] = 'application/json';
    authHeaders['cookie'] = cookieStr;

    const result = await page.evaluate(async (url, body, hdrs) => {
      try {
        const resp = await fetch(url, {
          method: 'POST',
          headers: hdrs,
          body: JSON.stringify(body),
          credentials: 'include',
        });
        if (!resp.ok) return { error: resp.status };
        return await resp.json();
      } catch (e) { return { error: e.message }; }
    }, _lastSearchRequestInfo.url, bodyObj, authHeaders);

    if (result?.error) {
      log(`[api-page] 请求失败: ${result.error}`);
      return null;
    }
    const extracted = extractRecordsAndTotal(result);
    if (extracted && Array.isArray(extracted.records) && extracted.records.length > 0) {
      const fingerprint = extracted.records.slice(0, 3).map(r => String(r?.sku || r?.nmId || r?.id || '')).join('|');
      if (fingerprint && fingerprint === _lastSeenResponseFingerprint) {
        log(`[api-page] 重复数据，停止翻页`);
        return null;
      }
      _lastSeenResponseFingerprint = fingerprint;
      return { records: extracted.records, total: extracted.total, matchedPath: extracted.matchedPath };
    }
    return null;
  } catch (e) {
    log(`[api-page] 异常: ${e.message}`);
    return null;
  }
}

async function goNextPage(retries = 3) {
  let lastResult = null;
  for (let attempt = 1; attempt <= retries; attempt++) {
    _lastSeenResponseFingerprint = '';
    const resultPromise = waitForSearchResponse(28000);

    let clicked;
    try {
      clicked = await page.evaluate(() => {
        const paginationArea = document.querySelector('.pagination, .ant-pagination, [class*=pager], [class*=pagination]');
        if (paginationArea) paginationArea.scrollIntoView({ behavior: 'instant', block: 'center' });

        const next1 = document.querySelector('.page-item.page-next a.page-link');
        if (next1 && !next1.parentElement.classList.contains('disabled')) { next1.click(); return 'page-next'; }

        const activeLi = document.querySelector('.pagination li.active, .pagination .page-item.active');
        if (activeLi) {
          const nextLi = activeLi.nextElementSibling;
          if (nextLi) { const a = nextLi.querySelector('a'); if (a && !nextLi.classList.contains('disabled')) { a.click(); return 'next-sibling'; } }
        }

        const pageLinks = document.querySelectorAll('.pagination a, [class*=page] a, [class*=pager] a');
        let currentPage = 0;
        for (const a of pageLinks) {
          if (a.parentElement?.classList.contains('active') || a.classList.contains('active')) {
            currentPage = parseInt(a.textContent?.trim()) || 0;
          }
        }
        if (currentPage > 0) {
          const nextNum = String(currentPage + 1);
          for (const a of pageLinks) { if (a.textContent?.trim() === nextNum) { a.click(); return 'num:' + nextNum; } }
        }

        for (const a of pageLinks) {
          const t = a.textContent?.trim();
          if (t === '>' || t === '›' || t === '>>' || t === 'Next' || t === '下一页' || t === '»') { a.click(); return 'text:' + t; }
        }

        const ariaNext = document.querySelector('[aria-label="Next"], [aria-label="next"], [aria-label="Go to next page"]');
        if (ariaNext) { ariaNext.click(); return 'aria'; }

        const svgBtns = [...document.querySelectorAll('.pagination button, [class*=page] button')].filter(b => b.querySelector('svg') && !b.disabled);
        if (svgBtns.length >= 2) { svgBtns[svgBtns.length - 1].click(); return 'svg-btn'; }

        const elBtns = document.querySelectorAll('.el-pager li, .el-pagination button.btn-next');
        if (elBtns.length > 0) {
          const btnNext = document.querySelector('.el-pagination button.btn-next:not(:disabled)');
          if (btnNext) { btnNext.click(); return 'el-next'; }
          const activeEl = document.querySelector('.el-pager li.active, .el-pager li.is-active');
          if (activeEl?.nextElementSibling) { activeEl.nextElementSibling.click(); return 'el-pager'; }
        }

        const antBtns = document.querySelector('.ant-pagination-next:not(.ant-pagination-disabled)');
        if (antBtns) { antBtns.click(); return 'ant-next'; }

        return null;
      });
    } catch (e) {
      log(`翻页 evaluate 异常: ${e.message}`);
      if (/detached|destroyed|closed/i.test(e.message)) {
        await refreshPage();
      }
      break;
    }

    if (clicked) {
      const result = await resultPromise;
      lastResult = result;
      if (result && Array.isArray(result.records) && result.records.length > 0) return result;
      if (attempt < retries) { log(`翻页第 ${attempt} 次无数据，${attempt}s 后重试...`); await sleep(attempt * 1000); }
    } else {
      try { page.off('response', () => {}); } catch {}
      break;
    }
  }

  if (_lastSearchRequestInfo) {
    log(`[api-page] UI翻页失败，尝试直接 API 调用翻页 (page=${_currentApiPageNum + 1})`);
    const apiResult = await goNextPageViaApi();
    if (apiResult && Array.isArray(apiResult.records) && apiResult.records.length > 0) {
      log(`[api-page] API翻页成功: ${apiResult.records.length} 条`);
      return apiResult;
    }
    log(`[api-page] API翻页也无数据`);
  }
  return lastResult;
}

// ─── 搜索策略 ───

function buildSearchStrategies(topCategoryIds = []) {
  const strategies = [
    { name: 'WB-全量查询', platform: 'wb', keyword: '', filters: {}, maxPages: 500 },
    { name: 'Ozon-全量查询', platform: 'ozon', keyword: '', filters: {}, maxPages: 500 },
    { name: 'WB-销量飙升榜', platform: 'wb', keyword: '', filters: {}, maxPages: 200, preset: '销量飙升' },
    { name: 'Ozon-销量飙升榜', platform: 'ozon', keyword: '', filters: {}, maxPages: 200, preset: '销量飙升' },
    { name: 'WB-潜力市场', platform: 'wb', keyword: '', filters: {}, maxPages: 200, preset: '潜力市场' },
    { name: 'Ozon-潜力市场', platform: 'ozon', keyword: '', filters: {}, maxPages: 200, preset: '潜力市场' },
  ];

  for (const catId of topCategoryIds.slice(0, 20)) {
    const name = catId.name ? catId.name.split(' > ').pop() : '';
    if (name) {
      strategies.push({ name: `WB-类目-${name}`, platform: 'wb', keyword: name, filters: {}, maxPages: 100 });
      strategies.push({ name: `Ozon-类目-${name}`, platform: 'ozon', keyword: name, filters: {}, maxPages: 100 });
    }
  }

  return strategies;
}

const SEARCH_STRATEGIES = buildSearchStrategies();

// ─── 主爬取逻辑 ───

function markRecordsSourcePlatform(records, sourcePlatform) {
  if (!Array.isArray(records)) return records;
  return records.map((r) => {
    if (r && typeof r === 'object' && !Array.isArray(r)) {
      if (sourcePlatform === 'both') return r.sourcePlatform ? r : { ...r, sourcePlatform: 'wb' };
      return { ...r, sourcePlatform };
    }
    return r;
  });
}

export { buildSearchStrategies };

export async function crawlAll(onData, onProgress, credentials, platform = 'wb', customStrategies = null) {
  if (!page) throw new Error('浏览器未初始化');

  const strategies = customStrategies || SEARCH_STRATEGIES;
  let grandTotal = 0;
  let strategyIndex = 0;
  let lastSuccessfulStrategy = '';

  for (const strategy of strategies) {
    if (platform !== 'both' && strategy.platform && strategy.platform !== platform) continue;
    strategyIndex++;
    log(`\n=== 策略 ${strategyIndex}/${strategies.length}: ${strategy.name} ===`);
    onProgress?.(`策略 ${strategyIndex}/${strategies.length}: ${strategy.name}`, strategyIndex, strategies.length);

    try {
      const navOk = await withTimeout(navigateToSearch(strategy.platform || 'wb'), 45000, `导航超时`);
      if (!navOk) {
        log('被踢回登录页，重新登录...');
        await ensureLoggedIn(credentials.email, credentials.password);
        const retry = await withTimeout(navigateToSearch(strategy.platform || 'wb'), 45000, `重新导航超时`);
        if (!retry) { log('无法导航，跳过策略'); continue; }
      }

      await withTimeout(setFilters(strategy.filters || {}), 15000, `筛选超时`);
      await sleep(500);

      if (strategy.preset) {
        await clickPresetFilter(strategy.preset);
        await sleep(1000);
      }

      const isYemeiStrategy = String(strategy.name || '').toLowerCase().includes('yemeidata');
      const firstSearchTimeoutMs = isYemeiStrategy ? 90000 : 45000;
      let firstResult = await withTimeout(doSearch(strategy.keyword || ''), firstSearchTimeoutMs, `搜索超时`);
      if ((!firstResult || !Array.isArray(firstResult.records)) && isYemeiStrategy) {
        log(`策略 "${strategy.name}" 首次搜索未命中，等待后重试一次`);
        await sleep(2500);
        firstResult = await withTimeout(doSearch(strategy.keyword || ''), firstSearchTimeoutMs, `搜索超时`);
      }
      if (!firstResult || !Array.isArray(firstResult.records)) {
        const diag = firstResult?.samples?.length
          ? `captured ${firstResult.samples.length} XHRs, matchedPath=${firstResult.samples[0]?.matchedPath || 'none'}`
          : 'no XHRs captured';
        log(`策略 "${strategy.name}" 首次搜索无结果: ${diag}`);
        onProgress?.(`策略 "${strategy.name}" 无结果（${diag}）`, strategyIndex, strategies.length);
        continue;
      }

      log(`首次搜索: total=${firstResult.total}, 本页=${firstResult.records.length}, path=${firstResult.matchedPath}`);
      _currentApiPageNum = 1;
      onData?.(markRecordsSourcePlatform(firstResult.records, strategy.platform || 'wb'));
      let fetched = firstResult.records.length;
      grandTotal += fetched;
      if (fetched > 0) lastSuccessfulStrategy = strategy.name;

      const pageSizeGuess = firstResult.records.length || 20;
      const totalPages = (typeof firstResult.total === 'number' && firstResult.total > 0)
        ? Math.ceil(firstResult.total / pageSizeGuess) : strategy.maxPages;
      const maxPages = Math.min(totalPages, strategy.maxPages || 500);
      let pageNum = 1;
      let consecutiveFails = 0;
      let consecutiveEmpty = 0;

      while (pageNum < maxPages) {
        pageNum++;
        _currentApiPageNum = pageNum;
        if (pageNum % 50 === 0) {
          onProgress?.(`${strategy.name}: ${pageNum}/${maxPages} 页, 本轮 ${fetched}, 总 ${grandTotal}`, pageNum, maxPages);
        }

        if (pageNum > 2) await sleep(1000 + Math.random() * 500);
        const pageResult = await withTimeout(goNextPage(3), 35000, `翻页超时`);
        if (!pageResult || !Array.isArray(pageResult.records)) {
          consecutiveFails++;
          if (consecutiveFails >= 3) {
            log(`连续 ${consecutiveFails} 次翻页失败，等待 5s 后重试...`);
            await sleep(5000);
          }
          if (consecutiveFails >= 5) { log(`连续 ${consecutiveFails} 次翻页失败，结束策略`); break; }
          continue;
        }

        consecutiveFails = 0;
        if (pageResult.records.length === 0) {
          consecutiveEmpty++;
          if (fetched === 0 && consecutiveEmpty >= 10) { log('无数据，停止策略'); break; }
          if (consecutiveEmpty >= 20) { log('连续空页过多，结束策略'); break; }
        } else {
          consecutiveEmpty = 0;
          onData?.(markRecordsSourcePlatform(pageResult.records, strategy.platform || 'wb'));
          fetched += pageResult.records.length;
          grandTotal += pageResult.records.length;
        }

        if (pageNum % 100 === 0) log(`进度: ${pageNum}/${maxPages} 页, 本轮 ${fetched}, 总 ${grandTotal}`);

        // 翻页间隔：基础 1.2s + sleep 自带抖动（见 CRAWLER_SLEEP_JITTER_MS）
        await sleep(1200);
      }

      log(`策略 "${strategy.name}" 完成: ${fetched} 条, ${pageNum} 页`);
      onProgress?.(`${strategy.name} 完成: ${fetched} 条`, strategyIndex, strategies.length);

    } catch (err) {
      log(`策略 "${strategy.name}" 异常: ${err.message}`);
      onProgress?.(`异常: ${strategy.name} — ${err.message}`, strategyIndex, strategies.length);

      if (/detached|destroyed|closed|disposed|target closed|session closed/i.test(err.message)) {
        log('浏览器状态异常，尝试重新初始化...');
        try {
          await closeBrowser();
          await initBrowser();
        } catch (reinitErr) {
          log(`重新初始化浏览器失败: ${reinitErr.message}`);
        }
      }
      try { await ensureLoggedIn(credentials.email, credentials.password); } catch (e2) { log('恢复失败: ' + e2.message); }
    }

    await sleep(2200);
  }

  log(`\n=== 全部策略完成: 总计 ${grandTotal} 条, 最后成功策略: ${lastSuccessfulStrategy || '无'} ===`);
  return grandTotal;
}
