import puppeteer from 'puppeteer-core';
import { execSync, spawn } from 'child_process';

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const USER_DATA_DIR = 'C:\\Users\\Administrator\\AppData\\Local\\Google\\Chrome\\User Data';
const DEBUG_PORT = 9222;

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

async function test() {
  try { execSync('taskkill /IM chrome.exe /F', { stdio: 'ignore' }); } catch {}
  await sleep(3000);

  console.log('[1] Starting Chrome (visible) with remote debugging port...');
  const chrome = spawn(CHROME, [
    `--remote-debugging-port=${DEBUG_PORT}`,
    `--user-data-dir=${USER_DATA_DIR}`,
    '--profile-directory=Default',
    '--no-first-run',
    '--disable-extensions',
    '--disable-gpu',
  ], { stdio: 'ignore', detached: true });
  chrome.unref();

  await sleep(8000);

  console.log('[2] Connecting via CDP...');
  let browser;
  for (let i = 0; i < 10; i++) {
    try {
      browser = await puppeteer.connect({
        browserURL: `http://127.0.0.1:${DEBUG_PORT}`,
        protocolTimeout: 30000,
      });
      break;
    } catch (e) {
      console.log(`  attempt ${i + 1} failed: ${e.message.substring(0, 100)}`);
      await sleep(3000);
    }
  }

  if (!browser) {
    console.error('Failed to connect after 10 attempts');
    process.exit(1);
  }

  console.log('[3] Connected! Opening page...');
  const page = await browser.newPage();
  await page.goto('https://yemeidata.com/workbench/login', {
    waitUntil: 'networkidle2',
    timeout: 30000,
  });
  console.log('URL:', page.url());
  console.log('Title:', await page.title());

  const cookies = await page.cookies();
  console.log(`Cookies (${cookies.length}):`);
  for (const c of cookies) {
    console.log(`  ${c.name} = ${c.value.substring(0, 60)}`);
  }

  const bodyText = await page.evaluate(() => document.body?.innerText?.substring(0, 500) || '');
  console.log('Body:', bodyText.substring(0, 300));

  await browser.disconnect();
  console.log('Done (Chrome still running in background)');
}

test().catch((e) => {
  console.error('FATAL:', e.message);
  process.exit(1);
});
