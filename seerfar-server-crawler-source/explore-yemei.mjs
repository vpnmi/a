/**
 * yemeidata.com API 探索脚本
 *
 * 不依赖 Chrome 用户目录（Chrome 146 + profile 在 headless 下会启动失败；cookie 为 v20 应用绑定加密，外部无法解密）。
 * 使用独立 headless 会话；凭据通过环境变量传入：
 *   YEMEI_EMAIL / YEMEI_PASSWORD
 * 可选：CHROME_PATH
 *
 * 用法（PowerShell）:
 *   $env:YEMEI_EMAIL='you@example.com'; $env:YEMEI_PASSWORD='***'; node explore-yemei.mjs
 */
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import puppeteer from 'puppeteer-core';

const OUT_PATH = fileURLToPath(new URL('./yemei-api-capture.json', import.meta.url));

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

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
  const email = process.env.YEMEI_EMAIL || process.env.YEMEI_USER || '';
  const password = process.env.YEMEI_PASSWORD || process.env.YEMEI_PASS || '';
  const credFile = path.join(path.dirname(OUT_PATH), '.yemei-credentials.json');
  if ((!email || !password) && fs.existsSync(credFile)) {
    try {
      const j = JSON.parse(fs.readFileSync(credFile, 'utf8'));
      return { email: j.email || email, password: j.password || password };
    } catch {
      return { email, password };
    }
  }
  return { email, password };
}

/** 在登录页填写账号密码并提交（适配常见 Element / Ant Design 表单） */
async function tryLogin(page, email, password) {
  if (!email || !password) {
    console.log('[login] 未设置 YEMEI_EMAIL / YEMEI_PASSWORD，跳过登录（仅抓取公开接口）。');
    return false;
  }

  console.log('[login] 尝试程序化登录...');
  await page.goto('https://yemeidata.com/workbench/login', {
    waitUntil: 'domcontentloaded',
    timeout: 60000,
  });
  await sleep(2500);

  const pwdHandle = await page.$('input[type="password"]');
  if (!pwdHandle) {
    console.log('[login] 未找到密码框，可能页面结构已变。');
    return false;
  }

  /** @type {import('puppeteer-core').ElementHandle<Element> | null} */
  let userHandle = await page.$('input[type="email"]');
  if (!userHandle) userHandle = await page.$('input[name="email"]');
  if (!userHandle) userHandle = await page.$('input[name="username"]');
  if (!userHandle) userHandle = await page.$('input[name="phone"]');
  if (!userHandle) {
    const h = await page.evaluateHandle(() => {
      const pwd = document.querySelector('input[type="password"]');
      const candidates = [...document.querySelectorAll('input')].filter((el) => {
        const t = (el.getAttribute('type') || 'text').toLowerCase();
        if (t === 'password' || t === 'hidden' || t === 'submit') return false;
        const ph = (el.getAttribute('placeholder') || '').toLowerCase();
        if (ph.includes('验证码') || ph.includes('captcha')) return false;
        return true;
      });
      const beforePwd = candidates.find((el) => {
        if (!pwd) return false;
        return (el.compareDocumentPosition(pwd) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
      });
      return beforePwd || candidates[0] || null;
    });
    userHandle = h.asElement();
  }

  if (!userHandle) {
    console.log('[login] 未找到账号输入框。');
    return false;
  }

  await userHandle.click({ clickCount: 3 });
  await userHandle.type(email, { delay: 25 });
  await pwdHandle.click({ clickCount: 3 });
  await pwdHandle.type(password, { delay: 25 });
  await sleep(400);

  const clicked = await page.evaluate(() => {
    const selectors = ['button[type="submit"]', '.el-button--primary', 'button.ant-btn-primary'];
    for (const sel of selectors) {
      const b = document.querySelector(sel);
      if (b && !b.disabled) {
        b.click();
        return sel;
      }
    }
    const btns = [...document.querySelectorAll('button, [role="button"]')];
    const loginBtn = btns.find((b) => /登录|登陆|sign\s*in/i.test((b.textContent || '').trim()));
    if (loginBtn) {
      loginBtn.click();
      return 'text-match';
    }
    return null;
  });
  console.log('[login] 点击登录:', clicked || '(未匹配到按钮，尝试 Enter)');
  if (!clicked) await page.keyboard.press('Enter');

  try {
    await page.waitForNavigation({ waitUntil: 'networkidle0', timeout: 25000 });
  } catch {
    await sleep(5000);
  }

  const url = page.url();
  const loggedIn = !url.includes('/login');
  console.log('[login] 当前 URL:', url, loggedIn ? '→ 可能已登录' : '→ 仍在登录页');
  return loggedIn;
}

async function explore() {
  const { email, password } = loadCredentials();
  const executablePath = resolveChromeExecutable();
  console.log('[1] Launching browser (no user profile):', executablePath);

  const browser = await puppeteer.launch({
    executablePath,
    headless: true,
    args: [
      '--no-sandbox',
      '--disable-setuid-sandbox',
      '--disable-dev-shm-usage',
      '--disable-gpu',
      '--disable-extensions',
      '--no-first-run',
    ],
  });

  const page = await browser.newPage();
  await page.setViewport({ width: 1400, height: 900 });
  await page.setUserAgent(
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36',
  );

  const apiCalls = [];
  page.on('response', async (res) => {
    const url = res.url();
    if (/\.(js|css|png|jpg|jpeg|svg|woff2?|gif|ico|map)(\?|$)/i.test(url)) return;
    if (/hm\.baidu|cnzz|analytics|clarity|hotjar|doubleclick|googletagmanager/i.test(url)) return;
    const ct = res.headers()['content-type'] || '';
    const status = res.status();
    let body = '';
    try {
      body = await res.text();
    } catch {
      return;
    }
    if (ct.includes('json') || /\/api|\/wb\/|\/gateway|yemeidata/i.test(url)) {
      apiCalls.push({
        url: url.substring(0, 400),
        status,
        ct: ct.substring(0, 80),
        bodyLen: body.length,
        bodyPreview: body.substring(0, 1500),
      });
    }
  });

  await tryLogin(page, email, password);

  console.log('[2] Opening hot selection...');
  await page.goto('https://yemeidata.com/workbench/selection/hot', {
    waitUntil: 'networkidle2',
    timeout: 45000,
  });
  await sleep(3000);
  console.log('[2] URL:', page.url(), '|', await page.title());

  const loginStatus = await page.evaluate(() => {
    const body = document.body?.innerText || '';
    const needLogin =
      body.includes('需要登录才可查看更多内容') ||
      body.includes('注册 | 登录') ||
      /请.*登录/.test(body);
    return { needLogin, textPreview: body.substring(0, 400) };
  });
  console.log('[2] needLogin gate:', loginStatus.needLogin);

  await page.evaluate(() => window.scrollTo(0, 600));
  await sleep(2000);

  await fs.promises.writeFile(OUT_PATH, JSON.stringify(apiCalls, null, 2), 'utf8');
  console.log(`\n[3] Wrote ${apiCalls.length} API records to ${OUT_PATH}`);

  if (loginStatus.needLogin) {
    console.log(
      '\n[!] 页面仍提示需登录。请设置环境变量 YEMEI_EMAIL / YEMEI_PASSWORD，或在 server 目录创建 .yemei-credentials.json: {"email":"...","password":"..."} 后重试。',
    );
  }

  await browser.close();
  console.log('\n[Done]');
}

explore().catch((err) => {
  console.error('Fatal:', err.message);
  process.exit(1);
});
