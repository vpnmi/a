/**
 * 从 Excel 读取「好卖产品」列表，生成爬虫策略与入库过滤条件。
 * 支持两种表格结构：
 *   A) "好卖的类目1~N" 列（中文类目关键词，自动翻译为俄文同时搜索）
 *   B) 传统 SKU / 关键词 / 标题 列
 * 环境变量：CRAWL_EXCEL_PATH（.xlsx 绝对路径），未设置时自动尝试同目录 whitelist.xlsx
 */
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import XLSX from 'xlsx';

const __excelDir = path.dirname(fileURLToPath(import.meta.url));

const SKU_KEY = /(sku|nmid|nm_id|nmId|货号|商品\s*id|артикул|vendor|offer\s*id|product\s*id)/i;
const KW_KEY = /(关键词|搜索词|keyword|search|query)/i;
const TITLE_KEY = /(标题|商品名|名称|title|name|产品名|产品|товар)/i;
const PLATFORM_KEY = /(平台|platform|site|来源|渠道)/i;
const GOOD_CAT_KEY = /好卖.{0,4}(类目|品类|品目|类别|category)/i;
const BAD_CAT_KEY = /不好卖.{0,4}(类目|品类|品目|类别|category)/i;

const CN_TO_RU = {
  '戒指': 'кольца',
  '情趣用品': 'интимные товары',
  '美妆': 'косметика',
  '护发精油': 'масло для волос',
  '内衣': 'нижнее белье',
  '项链': 'ожерелье',
  '香水': 'парфюмерия',
  '手机壳': 'чехлы для телефонов',
  '膳食补充剂': 'БАД',
  '耳钉': 'серьги гвоздики',
  '耳环': 'серьги',
  '内裤': 'трусы',
  '面膜': 'маска для лица',
  '洗衣液': 'стиральный порошок',
  '凝珠': 'капсулы для стирки',
  '洗衣液，凝珠': 'капсулы для стирки',
  '汽车清洗喷雾': 'автомобильный спрей',
  '情趣内衣套装': 'эротическое белье',
  '情趣内衣': 'эротическое белье',
  '湿巾': 'влажные салфетки',
  '文胸': 'бюстгальтер',
  '膳食用品': 'БАД',
  '婴儿纸尿裤': 'детские подгузники',
  '纸尿裤': 'подгузники',
  '尿不湿': 'подгузники',
  '马甲': 'жилет',
  '防晒': 'солнцезащитный крем',
  '运动内衣': 'спортивный бра',
  '打底裤': 'леггинсы',
  '吊带内衣': 'бельё на бретельках',
  '唇膏': 'губная помада',
  '口红': 'губная помада',
  '假裸机': 'муляж телефона',
  '卫生巾': 'гигиенические прокладки',
  '空气炸锅': 'аэрогриль',
  '首饰': 'украшения',
  '珠宝首饰': 'ювелирные украшения',
  '饰品': 'украшения',
  '手工玩具套装': 'набор для творчества',
  '分体式泳衣': 'раздельный купальник',
  '泳衣': 'купальник',
  '游泳套装': 'купальный набор',
  '蕾丝内衣套装': 'кружевное белье',
  '内衣套装': 'комплект белья',
  '面霜': 'крем для лица',
  '洗发用品': 'шампунь',
  '洗发水': 'шампунь',
  '表带': 'ремешок для часов',
  '拖把': 'швабра',
  '吹风机': 'фен',
  '药品': 'лекарства',
  '药': 'лекарства',
  '减肥药': 'средство для похудения',
  '减肥产品': 'средство для похудения',
  '男士皮带': 'мужской ремень',
  '精华液': 'сыворотка для лица',
  '胸罩': 'бюстгальтер',
  '儿童玩具': 'детские игрушки',
  '玩具': 'игрушки',
  '听诊器': 'стетоскоп',
  '行李箱': 'чемодан',
  '娃娃': 'кукла',
  '积木': 'конструктор',
  'COS鞋子': 'косплей обувь',
  '智能猫砂盆': 'автоматический лоток для кошек',
  '剃须刀头': 'лезвия для бритвы',
  '吊灯': 'люстра',
  '盲盒': 'сюрприз бокс',
  '雨刮器': 'дворники',
  '烧烤架': 'гриль',
  '行车记录仪': 'видеорегистратор',
  '汽车座椅套': 'чехлы на сиденья автомобиля',
  '智能手表': 'умные часы',
  '手表': 'часы',
  '插座': 'розетка',
  '汽车大灯': 'автомобильные фары',
  '手链': 'браслет',
  '男款手链': 'мужской браслет',
  '餐具': 'посуда',
  '锅具餐盘套装': 'набор посуды',
  '保健品': 'БАД',
  '营养保健品': 'БАД',
  '健康产品': 'товары для здоровья',
  '增肌产品': 'спортивное питание',
  '成人用品': 'интимные товары',
  '花瓶': 'ваза',
  '充电器头': 'зарядное устройство',
  '乐器': 'музыкальные инструменты',
  '芭比玩偶': 'кукла Барби',
  '装修工具': 'строительные инструменты',
  '包': 'сумки',
  '背包': 'рюкзак',
  '吊带': 'топ на бретельках',
  '手套': 'перчатки',
  '卷发棒': 'плойка',
  '吸尘器': 'пылесос',
  '耳机': 'наушники',
  '刀具': 'ножи',
  '宠物用品': 'товары для животных',
  '头发': 'волосы',
  '假发': 'парик',
};

function pickColumnKey(rowKeys, pattern) {
  if (!rowKeys?.length) return null;
  return rowKeys.find((k) => pattern.test(String(k).trim())) || null;
}

function cellStr(v) {
  if (v === undefined || v === null) return '';
  const s = String(v).trim();
  return s === 'undefined' || s === 'null' ? '' : s;
}

function isGoodCatColumn(colName) {
  const s = String(colName).trim();
  return GOOD_CAT_KEY.test(s);
}

function isBadCatColumn(colName) {
  const s = String(colName).trim();
  return BAD_CAT_KEY.test(s);
}

/**
 * 尝试将中文关键词翻译为俄语；未命中则返回 null。
 * 支持模糊匹配：先精确→再子串包含→最终未命中
 */
function translateToRussian(cn) {
  const k = cn.trim();
  if (!k) return null;
  if (CN_TO_RU[k]) return CN_TO_RU[k];
  for (const [c, r] of Object.entries(CN_TO_RU)) {
    if (k.includes(c) || c.includes(k)) return r;
  }
  return null;
}

/**
 * @returns {null | {
 *   filePath: string,
 *   strategies: Array<{ name: string, platform: string, keyword: string, filters: object, maxPages: number }>,
 *   filter: { mode: 'none'|'sku'|'title'|'category', allowedSkus: Set<string>, titleNeedles: string[], categoryKeywords: string[] },
 *   rowCount: number,
 *   diag: string
 * }}
 */
export function loadExcelCrawlPlan(filePath, options = {}) {
  const maxPagesPerStrategy = Number(options.maxPagesPerStrategy) > 0 ? Number(options.maxPagesPerStrategy) : 80;
  const platformsOpt = (options.platforms || process.env.CRAWL_EXCEL_PLATFORMS || 'both').toLowerCase();

  const resolved = path.resolve(filePath);
  if (!fs.existsSync(resolved)) {
    return null;
  }

  const wb = XLSX.readFile(resolved, { cellDates: false });
  const sheetName = wb.SheetNames[0];
  const sheet = wb.Sheets[sheetName];

  const headerRow = XLSX.utils.sheet_to_json(sheet, { header: 1 })[0] || [];
  const goodCatCols = [];
  const badCatCols = [];
  for (let i = 0; i < headerRow.length; i++) {
    const h = String(headerRow[i] || '').trim();
    if (isBadCatColumn(h)) badCatCols.push(i);
    else if (isGoodCatColumn(h)) goodCatCols.push(i);
  }

  if (goodCatCols.length > 0) {
    return parseCategoryStyleExcel(sheet, sheetName, resolved, goodCatCols, badCatCols, maxPagesPerStrategy, platformsOpt);
  }

  return parseTraditionalExcel(sheet, sheetName, resolved, maxPagesPerStrategy, platformsOpt);
}

function parseCategoryStyleExcel(sheet, sheetName, filePath, goodCatCols, badCatCols, maxPagesPerStrategy, platformsOpt) {
  const rawRows = XLSX.utils.sheet_to_json(sheet, { header: 1 });
  if (rawRows.length < 2) {
    return {
      filePath,
      strategies: [],
      filter: { mode: 'none', allowedSkus: new Set(), titleNeedles: [], categoryKeywords: [] },
      rowCount: 0,
      diag: `表「${sheetName}」无数据行`,
    };
  }

  const goodKeywordsSet = new Set();
  const badKeywordsSet = new Set();

  for (let r = 1; r < rawRows.length; r++) {
    const row = rawRows[r];
    for (const ci of goodCatCols) {
      const v = cellStr(row?.[ci]);
      if (v) {
        v.split(/[，,、\/\\；;]/).forEach((seg) => {
          const s = seg.trim();
          if (s && s.length >= 1) goodKeywordsSet.add(s);
        });
      }
    }
    for (const ci of badCatCols) {
      const v = cellStr(row?.[ci]);
      if (v) {
        v.split(/[，,、\/\\；;]/).forEach((seg) => {
          const s = seg.trim();
          if (s && s.length >= 1) badKeywordsSet.add(s);
        });
      }
    }
  }

  const allBadKeywords = [...badKeywordsSet].filter((k) => !goodKeywordsSet.has(k));
  const goodKeywords = [...goodKeywordsSet];

  const strategies = [];
  const seen = new Set();
  const plats = platformsOpt === 'wb' ? ['wb'] : platformsOpt === 'ozon' ? ['ozon'] : ['wb', 'ozon'];

  // ── 第一优先级：好卖类目 ──
  for (const kw of goodKeywords) {
    for (const platform of plats) {
      const sk = `${platform}::cn::${kw}`;
      if (seen.has(sk)) continue;
      seen.add(sk);
      strategies.push({
        name: `好卖-${platform.toUpperCase()}-${kw}`,
        platform,
        keyword: kw,
        filters: {},
        maxPages: maxPagesPerStrategy,
      });
    }

    const ru = translateToRussian(kw);
    if (ru) {
      for (const platform of plats) {
        const sk = `${platform}::ru::${ru}`;
        if (seen.has(sk)) continue;
        seen.add(sk);
        strategies.push({
          name: `好卖-${platform.toUpperCase()}-${ru}`,
          platform,
          keyword: ru,
          filters: {},
          maxPages: maxPagesPerStrategy,
        });
      }
    }
  }

  const goodStrategyCount = strategies.length;

  // ── 第二优先级：全量采集（不好卖的会在入库时过滤掉）──
  strategies.push(
    { name: '全量-查询', platform: 'both', keyword: '', filters: {}, maxPages: 500 },
    { name: '全量-销量飙升榜', platform: 'both', keyword: '', filters: {}, maxPages: 200, preset: '销量飙升' },
    { name: '全量-潜力市场', platform: 'both', keyword: '', filters: {}, maxPages: 200, preset: '潜力市场' },
  );

  const diag = [
    `表「${sheetName}」共 ${rawRows.length - 1} 人，`,
    `好卖类目 ${goodKeywords.length} 个（优先采集, ${goodStrategyCount} 条策略），`,
    `不好卖类目 ${allBadKeywords.length} 个（入库时拦截），`,
    `全量策略 ${strategies.length - goodStrategyCount} 条（采集其余所有类目），`,
    `示例好卖: ${goodKeywords.slice(0, 5).join('、')}`,
    allBadKeywords.length > 0 ? `，示例禁止: ${allBadKeywords.slice(0, 5).join('、')}` : '',
  ].join('');

  return {
    filePath,
    strategies,
    filter: {
      mode: 'category',
      allowedSkus: new Set(),
      titleNeedles: [],
      categoryKeywords: goodKeywords,
      badCategoryKeywords: allBadKeywords,
    },
    rowCount: rawRows.length - 1,
    diag,
  };
}

function parseTraditionalExcel(sheet, sheetName, filePath, maxPagesPerStrategy, platformsOpt) {
  const rows = XLSX.utils.sheet_to_json(sheet, { defval: '', raw: false });
  if (!Array.isArray(rows) || rows.length === 0) {
    return {
      filePath,
      strategies: [],
      filter: { mode: 'none', allowedSkus: new Set(), titleNeedles: [], categoryKeywords: [] },
      rowCount: 0,
      diag: 'Excel 首表无数据行',
    };
  }

  const sampleKeys = Object.keys(rows[0] || {});
  const skuCol = pickColumnKey(sampleKeys, SKU_KEY);
  const kwCol = pickColumnKey(sampleKeys, KW_KEY);
  const titleCol = pickColumnKey(sampleKeys, TITLE_KEY);
  const platCol = pickColumnKey(sampleKeys, PLATFORM_KEY);

  const allowedSkus = new Set();
  const titleNeedles = [];
  const strategyKeySeen = new Set();
  const strategies = [];

  function platformsForRow(row) {
    if (platCol && cellStr(row[platCol])) {
      const v = cellStr(row[platCol]).toLowerCase();
      if (/wb|wild|валд|вб/.test(v)) return ['wb'];
      if (/ozon|озон/.test(v)) return ['ozon'];
    }
    if (platformsOpt === 'wb') return ['wb'];
    if (platformsOpt === 'ozon') return ['ozon'];
    return ['wb', 'ozon'];
  }

  function pushStrategiesFromRow(row, keyword, titleRaw, kwRaw) {
    const k = String(keyword || '').trim();
    if (!k) return;
    const needle = String(titleRaw || kwRaw || '').trim();
    if (needle.length >= 4) {
      titleNeedles.push(needle.toLowerCase());
    }
    const plats = platformsForRow(row);
    for (const platform of plats) {
      const sk = `${platform}::${k}`;
      if (strategyKeySeen.has(sk)) continue;
      strategyKeySeen.add(sk);
      strategies.push({
        name: `Excel-${platform.toUpperCase()}-${strategies.length + 1}`,
        platform,
        keyword: k,
        filters: {},
        maxPages: maxPagesPerStrategy,
      });
    }
  }

  for (let i = 0; i < rows.length; i++) {
    const row = rows[i];
    const skuRaw = skuCol ? cellStr(row[skuCol]) : '';
    const kwRaw = kwCol ? cellStr(row[kwCol]) : '';
    const titleRaw = titleCol ? cellStr(row[titleCol]) : '';

    if (skuRaw && /^\d+$/.test(skuRaw.replace(/\s/g, ''))) {
      allowedSkus.add(skuRaw.replace(/\s/g, ''));
    } else if (skuRaw) {
      allowedSkus.add(skuRaw);
    }

    let keyword = '';
    if (kwRaw) keyword = kwRaw;
    else if (titleRaw) keyword = titleRaw.slice(0, 200);
    else if (skuRaw) keyword = skuRaw;

    keyword = keyword.trim();
    if (!keyword) continue;

    pushStrategiesFromRow(row, keyword, titleRaw, kwRaw);
  }

  if (strategies.length === 0 && sampleKeys.length > 0) {
    const firstCol = sampleKeys[0];
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      const keyword = cellStr(row[firstCol]).slice(0, 200);
      if (!keyword) continue;
      pushStrategiesFromRow(row, keyword, keyword, keyword);
    }
  }

  let filterMode = 'none';
  if (allowedSkus.size > 0) filterMode = 'sku';
  else if (titleNeedles.length > 0) filterMode = 'title';

  const uniqNeedles = [...new Set(titleNeedles)];

  const diag = `表「${sheetName}」共 ${rows.length} 行，生成 ${strategies.length} 条搜索策略；列: sku=${skuCol || '—'} 关键词=${kwCol || '—'} 标题=${titleCol || '—'}；过滤=${filterMode}（SKU ${allowedSkus.size} 个，标题针 ${uniqNeedles.length} 条）`;

  return {
    filePath,
    strategies,
    filter: {
      mode: filterMode,
      allowedSkus,
      titleNeedles: uniqNeedles,
      categoryKeywords: [],
    },
    rowCount: rows.length,
    diag,
  };
}

export function resolveExcelPathFromEnv() {
  const p = process.env.CRAWL_EXCEL_PATH || process.env.HOT_PRODUCTS_EXCEL_PATH;
  if (p && String(p).trim()) return String(p).trim();

  const defaultFile = path.join(__excelDir, 'whitelist.xlsx');
  if (fs.existsSync(defaultFile)) return defaultFile;

  return null;
}
