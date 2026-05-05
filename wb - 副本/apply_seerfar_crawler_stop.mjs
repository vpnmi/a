/**
 * 停止采集依赖 crawler.mjs 的改动。请先结束 node index.mjs，再执行：
 *   node wb/apply_seerfar_crawler_stop.mjs
 */
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const p = path.join(__dirname, '..', 'seerfar-server-crawler-source', 'crawler.mjs');

let t = fs.readFileSync(p, 'utf8');

const old1 = `export async function crawlAll(onData, onProgress, credentials, platform = 'wb', customStrategies = null) {
  if (!page) throw new Error('浏览器未初始化');

  const strategies = customStrategies || SEARCH_STRATEGIES;
  let grandTotal = 0;
  let strategyIndex = 0;
  let lastSuccessfulStrategy = '';

  for (const strategy of strategies) {
    if (platform !== 'both' && strategy.platform && strategy.platform !== platform) continue;
    strategyIndex++;`;

const new1 = `export async function crawlAll(onData, onProgress, credentials, platform = 'wb', customStrategies = null, options = {}) {
  if (!page) throw new Error('浏览器未初始化');

  const shouldAbort = typeof options.shouldAbort === 'function' ? options.shouldAbort : () => false;
  const strategies = customStrategies || SEARCH_STRATEGIES;
  let grandTotal = 0;
  let strategyIndex = 0;
  let lastSuccessfulStrategy = '';
  let crawlAborted = false;

  crawlLoop: for (const strategy of strategies) {
    if (platform !== 'both' && strategy.platform && strategy.platform !== platform) continue;
    if (shouldAbort()) {
      log('收到停止请求，结束采集');
      onProgress?.('已按请求停止采集', strategyIndex, strategies.length);
      crawlAborted = true;
      break crawlLoop;
    }
    strategyIndex++;`;

if (!t.includes(old1)) {
  console.error('crawler.mjs: 起始块未匹配，可能已打过补丁或文件已变。');
  process.exit(1);
}
t = t.replace(old1, new1);

const old2 = `        // 翻页间隔：基础 1.2s + sleep 自带抖动（见 CRAWLER_SLEEP_JITTER_MS）
        await sleep(1200);
      }

      log(\`策略 "\${strategy.name}" 完成: \${fetched} 条, \${pageNum} 页\`);`;

const new2 = `        // 翻页间隔：基础 1.2s + sleep 自带抖动（见 CRAWLER_SLEEP_JITTER_MS）
        await sleep(1200);

        if (shouldAbort()) {
          log('收到停止请求，结束采集');
          onProgress?.('已按请求停止采集', strategyIndex, strategies.length);
          crawlAborted = true;
          break crawlLoop;
        }
      }

      log(\`策略 "\${strategy.name}" 完成: \${fetched} 条, \${pageNum} 页\`);`;

if (!t.includes(old2)) {
  console.error('crawler.mjs: 翻页块未匹配。');
  process.exit(1);
}
t = t.replace(old2, new2);

const old3 = `    await sleep(2200);
  }

  log(\`\\n=== 全部策略完成: 总计 \${grandTotal} 条, 最后成功策略: \${lastSuccessfulStrategy || '无'} ===\`);
  return grandTotal;
}`;

const new3 = `    await sleep(2200);
  }

  if (crawlAborted) {
    log(\`\\n=== 采集已停止: 已累计 \${grandTotal} 条, 最后成功策略: \${lastSuccessfulStrategy || '无'} ===\`);
  } else {
    log(\`\\n=== 全部策略完成: 总计 \${grandTotal} 条, 最后成功策略: \${lastSuccessfulStrategy || '无'} ===\`);
  }
  return { grandTotal, aborted: crawlAborted };
}`;

if (!t.includes(old3)) {
  console.error('crawler.mjs: 结尾块未匹配。');
  process.exit(1);
}
t = t.replace(old3, new3);

fs.writeFileSync(p, t, 'utf8');
console.log('已更新 seerfar-server-crawler-source/crawler.mjs（crawlAll 支持停止）');
