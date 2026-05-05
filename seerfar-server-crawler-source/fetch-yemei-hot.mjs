/**
 * 登录 yemeidata 热销页并抓取商品信息。
 *
 * 用法（PowerShell）:
 *   $env:YEMEI_EMAIL='18079399754'
 *   $env:YEMEI_PASSWORD='123456'
 *   node fetch-yemei-hot.mjs
 */
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import puppeteer from 'puppeteer-core';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const OUT_FILE = path.join(__dirname, 'yemei-hot-products.json');
const LOGIN_DIAG_SHOT = path.join(__dirname, 'yemei-login-debug.png');
const LOGIN_DIAG_HTML = path.join(__dirname, 'yemei-login-debug.html');
const CHROME_USER_DATA = 'C:\\Users\\Administrator\\AppData\\Local\\Google\\Chrome\\User Data';

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function resolveChromeExecutable() {
  const env = process.env.CHROME_PATH || process.env.PUPPETEER_EXECUTABLE_PATH;
  if (env && fs.existsSync(env)) return env;

  const pf = process.env.PROGRAMFILES || 'C:\\Program Files';
  const pf86 = process.env['PROGRAMFILES(X86)'] || 'C:\\Program Files (x86)';
  const local = process.env.LOCALAPPDATA || '';
  const candidates = [
    path.join(pf, 'Google/Chrome/Application/chrome.exe'),
    path.join(pf86, 'Google/Chrome/Application/chrome.exe'),
    path.join(local, 'Google/Chrome/Application/chrome.exe'),
    path.join(pf, 'Microsoft/Edge/Application/msedge.exe'),
  ];
  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  return path.join(pf, 'Google/Chrome/Application/chrome.exe');
}

function loadCredentials() {
  const envEmail = process.env.YEMEI_EMAIL || process.env.YEMEI_USER || '';
  const envPassword = process.env.YEMEI_PASSWORD || process.env.YEMEI_PASS || '';
  if (envEmail && envPassword) return { email: envEmail, password: envPassword };

  const credFile = path.join(__dirname, '.yemei-credentials.json');
  if (fs.existsSync(credFile)) {
    const raw = JSON.parse(fs.readFileSync(credFile, 'utf8'));
    return { email: raw.email || '', password: raw.password || '' };
  }
  return { email: '', password: '' };
}

function parseCookieHeader(cookieHeader) {
  const pairs = String(cookieHeader || '')
    .split(';')
    .map((x) => x.trim())
    .filter(Boolean)
    .map((kv) => {
      const idx = kv.indexOf('=');
      if (idx <= 0) return null;
      return { name: kv.slice(0, idx).trim(), value: kv.slice(idx + 1).trim() };
    })
    .filter(Boolean);

  return pairs.map((c) => ({
    name: c.name,
    value: c.value,
    domain: '.yemeidata.com',
    path: '/',
    httpOnly: false,
    secure: true,
  }));
}

function loadCookiesForYemei() {
  const fromHeader = process.env.YEMEI_COOKIE || '';
  if (fromHeader.trim()) {
    return parseCookieHeader(fromHeader);
  }

  const cookieFile = process.env.YEMEI_COOKIES_FILE || path.join(__dirname, 'yemei-cookies.json');
  if (fs.existsSync(cookieFile)) {
    try {
      const arr = JSON.parse(fs.readFileSync(cookieFile, 'utf8'));
      if (Array.isArray(arr) && arr.length > 0) {
        return arr
          .filter((c) => c && c.name && (c.domain || '').includes('yemeidata.com'))
          .map((c) => ({
            name: c.name,
            value: String(c.value || ''),
            domain: c.domain || '.yemeidata.com',
            path: c.path || '/',
            httpOnly: !!c.httpOnly,
            secure: c.secure !== false,
            expires: typeof c.expires === 'number' ? c.expires : undefined,
          }));
      }
    } catch {
    }
  }
  return [];
}

async function ensureLoggedInByCookieOrPassword(page, email, password) {
  const cookies = loadCookiesForYemei();
  if (cookies.length > 0) {
    await page.setCookie(...cookies);
    await page.goto('https://yemeidata.com/workbench/selection/hot', {
      waitUntil: 'networkidle2',
      timeout: 60000,
    });
    await sleep(2500);
    const url = page.url();
    const needLogin = await page.evaluate(() => {
      const text = document.body?.innerText || '';
      return /立即登录|去登录|登录状态已过期|需要登录才可查看更多内容/.test(text);
    });
    if (!url.includes('/login') && !needLogin) {
      console.log('[auth] cookie 登录态有效');
      return;
    }
    console.log('[auth] cookie 登录态无效，回退账号密码登录');
  }

  await tryLogin(page, email, password);
}

function extractRecordsAndTotal(json) {
  const j = json || {};
  const totalRaw = j?.data?.total ?? j?.data?.totalCount ?? j?.total ?? j?.data?.pagination?.total;
  const total = totalRaw === undefined ? undefined : (Number(totalRaw) || 0);

  const candidates = [
    j?.data?.records,
    j?.records,
    j?.data?.list,
    j?.list,
    j?.data?.items,
    j?.items,
    j?.data?.rows,
    j?.data?.products,
    j?.data?.productList,
    j?.data?.data?.records,
    j?.data?.data?.list,
    j?.data?.data?.items,
  ];
  for (const arr of candidates) {
    if (Array.isArray(arr) && arr.length > 0) {
      return { records: arr, total };
    }
  }

  let best = null;
  let visited = 0;
  function walk(node, depth = 0) {
    if (!node || depth > 7 || visited > 60) return;
    if (Array.isArray(node)) {
      visited += 1;
      if (node.length > 0 && node.some((x) => x && typeof x === 'object')) {
        const score = node.length;
        if (!best || score > best.score) best = { score, records: node };
      }
      return;
    }
    if (typeof node === 'object') {
      for (const k of Object.keys(node)) {
        walk(node[k], depth + 1);
      }
    }
  }
  walk(j, 0);

  return { records: best?.records || null, total };
}

function mapProduct(raw) {
  const sku = String(
    raw?.sku ?? raw?.nmId ?? raw?.nm_id ?? raw?.nmID ?? raw?.id ?? raw?.productId ?? raw?.offerId ?? ''
  );
  return {
    sku,
    title: raw?.title || raw?.name || raw?.productName || raw?.productTitle || '',
    price: raw?.price ?? raw?.minPrice ?? raw?.salePrice ?? 0,
    sales: raw?.sales ?? raw?.monthlySales ?? raw?.saleCount ?? 0,
    revenue: raw?.revenue ?? raw?.monthlyRevenue ?? 0,
    rating: raw?.reviewRating ?? raw?.rating ?? 0,
    reviewCount: raw?.reviewCount ?? raw?.commentCount ?? 0,
    imageUrl: raw?.imageUrl || raw?.image || raw?.img || '',
    productUrl: raw?.productUrl || raw?.url || '',
    raw,
  };
}

function parseNumericMetric(input) {
  const text = String(input || '').replace(/[,，\s]/g, '');
  if (!text) return 0;
  const m = text.match(/-?\d+(?:\.\d+)?/);
  if (!m) return 0;
  let value = Number(m[0]);
  if (Number.isNaN(value)) return 0;
  if (/w/i.test(text)) value *= 10000;
  return value;
}

function parseProductInfoCell(text) {
  const t = String(text || '').replace(/\s+/g, ' ').trim();
  const skuMatch = t.match(/商品ID[:：]\s*(\d+)/);
  const ratingMatch = t.match(/(\d(?:\.\d)?)/);
  const salesMatch = t.match(/(\d+(?:\.\d+)?w)/i);
  const storeMatch = t.match(/店铺[:：]\s*([^\s].*?)(?:\s本土产品|\s海外产品|$)/);

  const sku = skuMatch?.[1] || '';
  const rating = ratingMatch ? Number(ratingMatch[1]) : 0;
  const sales = salesMatch ? parseNumericMetric(salesMatch[1]) : 0;
  const titlePart = t
    .replace(/^\d(?:\.\d)?\s+\d+(?:\.\d+)?w\s+全网搜同款\s*/i, '')
    .replace(/\s*商品ID[:：]\s*\d+.*$/i, '')
    .trim();

  return {
    sku,
    title: titlePart,
    rating,
    sales,
    store: storeMatch?.[1] || '',
  };
}

async function tryLogin(page, email, password) {
  await page.goto('https://yemeidata.com/workbench/login', {
    waitUntil: 'domcontentloaded',
    timeout: 60000,
  });
  await sleep(2000);

  if (!email || !password) {
    throw new Error('缺少登录凭据：请设置 YEMEI_EMAIL / YEMEI_PASSWORD');
  }

  try {
    await page.evaluate(() => {
      const tabs = [...document.querySelectorAll('button, [role="tab"], .tabs-item, .ant-tabs-tab, .el-tabs__item')];
      const pwdTab = tabs.find((el) => {
        const t = (el.textContent || '').trim();
        return /密码|账号|账户|password/i.test(t);
      });
      if (pwdTab) pwdTab.click();
    });
  } catch {
  }

  await sleep(1200);

  let pwdInput = null;
  try {
    await page.waitForSelector('input[type="password"]', { timeout: 12000 });
  } catch {
  }
  pwdInput = await page.$('input[type="password"]');
  if (!pwdInput) {
    await page.screenshot({ path: LOGIN_DIAG_SHOT, fullPage: true });
    const html = await page.content();
    fs.writeFileSync(LOGIN_DIAG_HTML, html, 'utf8');
    throw new Error(`未找到密码输入框，已输出诊断文件: ${LOGIN_DIAG_SHOT} / ${LOGIN_DIAG_HTML}`);
  }

  let userInput = await page.$('input[type="email"]');
  if (!userInput) userInput = await page.$('input[name="email"]');
  if (!userInput) userInput = await page.$('input[name="username"]');
  if (!userInput) userInput = await page.$('input[name="phone"]');
  if (!userInput) userInput = await page.$('input[type="tel"]');
  if (!userInput) userInput = await page.$('input[placeholder*="手机"]');
  if (!userInput) userInput = await page.$('input[placeholder*="账号"]');
  if (!userInput) {
    const h = await page.evaluateHandle(() => {
      const all = [...document.querySelectorAll('input')];
      return all.find((el) => (el.getAttribute('type') || 'text') !== 'password') || null;
    });
    userInput = h.asElement();
  }

  if (!userInput) throw new Error('未找到账号输入框');

  await userInput.click({ clickCount: 3 });
  await userInput.type(email, { delay: 20 });
  await pwdInput.click({ clickCount: 3 });
  await pwdInput.type(password, { delay: 20 });
  await sleep(300);

  await page.evaluate(() => {
    const btns = [...document.querySelectorAll('button, [role="button"]')];
    const loginBtn = btns.find((b) => /登录|登陆|sign\s*in/i.test((b.textContent || '').trim()));
    if (loginBtn) loginBtn.click();
  });

  try {
    await page.waitForNavigation({ waitUntil: 'networkidle0', timeout: 25000 });
  } catch {
    await sleep(5000);
  }

  const url = page.url();
  if (url.includes('/login')) {
    throw new Error(`登录后仍在登录页: ${url}`);
  }
}

async function run() {
  const { email, password } = loadCredentials();
  const executablePath = resolveChromeExecutable();
  const useChromeProfile = process.env.YEMEI_USE_CHROME_PROFILE === '1';
  const profileDir = process.env.YEMEI_CHROME_PROFILE_DIR || 'Default';
  const connectBrowser = process.env.YEMEI_CONNECT_BROWSER === '1';
  const browserUrl = process.env.YEMEI_BROWSER_URL || 'http://127.0.0.1:9222';

  const browser = connectBrowser
    ? await puppeteer.connect({ browserURL: browserUrl })
    : await puppeteer.launch({
      executablePath,
      headless: useChromeProfile ? false : true,
      userDataDir: useChromeProfile ? CHROME_USER_DATA : undefined,
      args: [
        '--no-sandbox',
        '--disable-setuid-sandbox',
        '--disable-dev-shm-usage',
        '--disable-gpu',
        '--disable-extensions',
        '--no-first-run',
        ...(useChromeProfile ? [`--profile-directory=${profileDir}`] : []),
      ],
    });

  try {
    const page = await browser.newPage();
    await page.setViewport({ width: 1400, height: 900 });
    await page.setUserAgent(
      'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36'
    );

    const buckets = [];
    page.on('response', async (res) => {
      try {
        const url = res.url();
        const ct = (res.headers()['content-type'] || '').toLowerCase();
        const text = await res.text();
        if (!text || !text.trim()) return;
        if (!ct.includes('json') && !url.includes('api') && !url.includes('search') && !url.includes('hot')) return;
        let json;
        try {
          json = JSON.parse(text);
        } catch {
          return;
        }
        const ex = extractRecordsAndTotal(json);
        if (Array.isArray(ex.records) && ex.records.length > 0) {
          buckets.push({ url, total: ex.total, count: ex.records.length, records: ex.records });
        }
      } catch {
      }
    });

    if (useChromeProfile) {
      console.log(`[auth] use chrome profile: ${profileDir}`);
      await page.goto('https://yemeidata.com/workbench/selection/hot', {
        waitUntil: 'networkidle2',
        timeout: 60000,
      });
      const current = page.url();
      const needLogin = await page.evaluate(() => {
        const text = document.body?.innerText || '';
        return /立即登录|去登录|登录状态已过期|需要登录才可查看更多内容/.test(text);
      });
      if (current.includes('/login') || needLogin) {
        console.log('[auth] profile 未带出有效登录态，尝试 cookie/password 流程');
        await ensureLoggedInByCookieOrPassword(page, email, password);
      }
    } else {
      await ensureLoggedInByCookieOrPassword(page, email, password);
    }

    await page.goto('https://yemeidata.com/workbench/selection/hot', {
      waitUntil: 'networkidle2',
      timeout: 60000,
    });
    await sleep(6000);

    const domProducts = await page.evaluate(() => {
      const rows = [...document.querySelectorAll('.ant-table-row')];
      return rows.map((row) => {
        const tds = [...row.querySelectorAll('td')];
        const getText = (idx) => (tds[idx]?.innerText || '').replace(/\s+/g, ' ').trim();
        return {
          infoCell: getText(1),
          category: getText(2),
          priceText: getText(3),
          dailySalesText: getText(4),
          dailyRevenueText: getText(5),
          monthlySalesText: getText(6),
          monthlyRevenueText: getText(7),
          shipMode: getText(8),
          stockText: getText(9),
          createDate: getText(10),
          imageUrl: tds[1]?.querySelector('img')?.src || '',
        };
      });
    });

    const mergedMap = new Map();
    for (const row of domProducts) {
      const meta = parseProductInfoCell(row.infoCell);
      if (!meta.sku || !meta.title) continue;
      const product = {
        sku: meta.sku,
        title: meta.title,
        price: parseNumericMetric(row.priceText),
        sales: parseNumericMetric(row.monthlySalesText) || meta.sales,
        revenue: parseNumericMetric(row.monthlyRevenueText),
        rating: meta.rating,
        reviewCount: 0,
        imageUrl: row.imageUrl,
        productUrl: '',
        raw: {
          category: row.category,
          dailySalesText: row.dailySalesText,
          dailyRevenueText: row.dailyRevenueText,
          monthlySalesText: row.monthlySalesText,
          monthlyRevenueText: row.monthlyRevenueText,
          shipMode: row.shipMode,
          stockText: row.stockText,
          createDate: row.createDate,
          store: meta.store,
        },
      };
      mergedMap.set(product.sku, product);
    }

    for (const b of buckets) {
      for (const r of b.records) {
        const item = mapProduct(r);
        if (!item.sku && !item.title) continue;
        const key = item.sku || item.title;
        if (!mergedMap.has(key)) mergedMap.set(key, item);
      }
    }
    const products = [...mergedMap.values()];

    const out = {
      at: new Date().toISOString(),
      page: 'https://yemeidata.com/workbench/selection/hot',
      totalBuckets: buckets.length,
      totalProducts: products.length,
      products,
    };
    fs.writeFileSync(OUT_FILE, JSON.stringify(out, null, 2), 'utf8');

    console.log(`[ok] 抓取完成: ${products.length} 条`);
    console.log(`[file] ${OUT_FILE}`);
  } finally {
    if (connectBrowser) {
      await browser.disconnect();
    } else {
      await browser.close();
    }
  }
}

run().catch((err) => {
  console.error('[fatal]', err.message);
  process.exit(1);
});
