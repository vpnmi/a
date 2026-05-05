/**
 * seerfar-server — 用户系统 + 爬虫 + REST API
 */
import express from 'express';
import cors from 'cors';
import crypto from 'crypto';
import { createRequire } from 'module';
import { fileURLToPath } from 'url';
import path from 'path';
import fs from 'fs';
import { initBrowser, closeBrowser, loginSeerfar, crawlAll, ensureLoggedIn, buildSearchStrategies, setCrawlerSource, setLogFunction } from './crawler.mjs';
import { loadExcelCrawlPlan, resolveExcelPathFromEnv } from './excel-crawl.mjs';

const require = createRequire(import.meta.url);
const Database = require('better-sqlite3');
const jwt = require('jsonwebtoken');
const bcrypt = require('bcryptjs');

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DB_PATH = path.join(__dirname, 'hot-products.db');
const PORT = process.env.PORT || 3721;
const CRED_FILE = path.join(__dirname, '.credentials');
const JWT_SECRET_FILE = path.join(__dirname, '.jwt-secret.json');
const BOOTSTRAP_ADMIN_FILE = path.join(__dirname, '.bootstrap-admin.json');
const SYNC_LOG_FILE = path.join(__dirname, 'sync.log');
const SYNC_LOG_MAX_BYTES = Math.max(1, Number(process.env.SYNC_LOG_MAX_MB || 20)) * 1024 * 1024;
const SYNC_LOG_ROTATE_SLOTS = Math.max(1, Math.min(20, Number(process.env.SYNC_LOG_MAX_FILES || 5)));
const AUTO_CRAWL_ENABLED = process.env.DISABLE_AUTO_CRAWL !== '1';
const JWT_SECRET = loadOrCreateJwtSecret();

// 须在首屏 log() 调用之前初始化（避免 let TDZ：创建初始管理员时会写日志）
let lastRotateCheck = 0;
let stdoutBroken = false;
let logErrorCount = 0;

// ─── 数据库 ───
const db = new Database(DB_PATH);
db.pragma('journal_mode = WAL');
db.pragma('synchronous = NORMAL');

// 商品表
db.exec(`
  CREATE TABLE IF NOT EXISTS hot_products (
    sku TEXT PRIMARY KEY, title TEXT, image_url TEXT, product_url TEXT, source_platform TEXT DEFAULT 'wb',
    price REAL DEFAULT 0, sales INTEGER DEFAULT 0, sales_rate REAL DEFAULT 0,
    revenue REAL DEFAULT 0, revenue_rate REAL DEFAULT 0, gross_margin REAL DEFAULT 0,
    review_rating REAL DEFAULT 0, review_count INTEGER DEFAULT 0,
    brand_id TEXT DEFAULT '', brand_name TEXT DEFAULT '',
    seller_id TEXT DEFAULT '', seller_name TEXT DEFAULT '', seller_type INTEGER DEFAULT 0,
    fulfillment TEXT DEFAULT '', category_id TEXT DEFAULT '', category_leaf_id TEXT DEFAULT '',
    category_path TEXT DEFAULT '', category_cn_path TEXT DEFAULT '', category_en_path TEXT DEFAULT '',
    category_rank INTEGER DEFAULT 0, natural_rank INTEGER DEFAULT 0, ad_rank INTEGER DEFAULT 0, cpm REAL DEFAULT 0,
    variants INTEGER DEFAULT 0, volume REAL DEFAULT 0, dimension TEXT DEFAULT '', weight REAL,
    up_days INTEGER DEFAULT 0, up_months INTEGER DEFAULT 0, origin_sales INTEGER DEFAULT 0, updated_at TEXT
  );
  CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, finished_at TEXT,
    total_fetched INTEGER DEFAULT 0, total_db INTEGER DEFAULT 0, duration_s INTEGER DEFAULT 0, status TEXT DEFAULT 'running'
  );
`);

// 用户表
db.exec(`
  CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT DEFAULT 'user',
    permissions TEXT DEFAULT '["manage_shops","stale_management"]',
    created_by TEXT DEFAULT '',
    created_at TEXT,
    last_login TEXT,
    disabled INTEGER DEFAULT 0
  );
`);

function writeJsonFile(filePath, data) {
  fs.writeFileSync(filePath, `${JSON.stringify(data, null, 2)}\n`, 'utf-8');
}

function loadOrCreateJwtSecret() {
  const envSecret = String(process.env.JWT_SECRET || '').trim();
  if (envSecret) return envSecret;

  try {
    const saved = JSON.parse(fs.readFileSync(JWT_SECRET_FILE, 'utf-8'));
    if (typeof saved?.secret === 'string' && saved.secret.trim()) {
      return saved.secret.trim();
    }
  } catch {}

  const secret = crypto.randomBytes(48).toString('base64url');
  try {
    writeJsonFile(JWT_SECRET_FILE, {
      secret,
      generatedAt: new Date().toISOString(),
      note: 'Generated automatically because JWT_SECRET was not provided.',
    });
  } catch {}
  return secret;
}

function createBootstrapAdminCredentials() {
  const requestedUsername = String(process.env.SEERFAR_INITIAL_ADMIN_USERNAME || '').trim() || 'admin';
  const requestedPassword = String(process.env.SEERFAR_INITIAL_ADMIN_PASSWORD || '').trim();
  let username = requestedUsername;
  const exists = db.prepare('SELECT id FROM users WHERE username=? LIMIT 1').get(username);
  if (exists) username = `${requestedUsername}-${crypto.randomBytes(3).toString('hex')}`;
  return {
    username,
    password: requestedPassword || crypto.randomBytes(18).toString('base64url'),
    source: requestedPassword ? 'env' : 'generated',
  };
}

// 商品历史快照表（趋势数据）
db.exec(`
  CREATE TABLE IF NOT EXISTS product_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT NOT NULL,
    date TEXT NOT NULL,
    price REAL DEFAULT 0,
    sales INTEGER DEFAULT 0,
    revenue REAL DEFAULT 0,
    review_count INTEGER DEFAULT 0,
    review_rating REAL DEFAULT 0,
    category_rank INTEGER DEFAULT 0,
    gross_margin REAL DEFAULT 0,
    UNIQUE(sku, date)
  );
  CREATE INDEX IF NOT EXISTS idx_ph_sku ON product_history(sku);
  CREATE INDEX IF NOT EXISTS idx_ph_date ON product_history(date);
`);

// 迁移旧表
const migrations = [
  'ALTER TABLE hot_products ADD COLUMN brand_id TEXT DEFAULT ""',
  'ALTER TABLE hot_products ADD COLUMN seller_id TEXT DEFAULT ""',
  'ALTER TABLE hot_products ADD COLUMN source_platform TEXT DEFAULT "wb"',
  'ALTER TABLE hot_products ADD COLUMN category_leaf_id TEXT DEFAULT ""',
  'ALTER TABLE hot_products ADD COLUMN category_en_path TEXT DEFAULT ""',
  'ALTER TABLE hot_products ADD COLUMN category_rank INTEGER DEFAULT 0',
  'ALTER TABLE hot_products ADD COLUMN natural_rank INTEGER DEFAULT 0',
  'ALTER TABLE hot_products ADD COLUMN ad_rank INTEGER DEFAULT 0',
  'ALTER TABLE hot_products ADD COLUMN cpm REAL DEFAULT 0',
  'ALTER TABLE hot_products ADD COLUMN dimension TEXT DEFAULT ""',
  'ALTER TABLE hot_products ADD COLUMN origin_sales INTEGER DEFAULT 0',
];
for (const sql of migrations) { try { db.exec(sql); } catch {} }

db.exec(`
  CREATE INDEX IF NOT EXISTS idx_sales ON hot_products(sales DESC);
  CREATE INDEX IF NOT EXISTS idx_revenue ON hot_products(revenue DESC);
  CREATE INDEX IF NOT EXISTS idx_price ON hot_products(price);
  CREATE INDEX IF NOT EXISTS idx_category ON hot_products(category_id);
  CREATE INDEX IF NOT EXISTS idx_leaf_cat ON hot_products(category_leaf_id);
  CREATE INDEX IF NOT EXISTS idx_brand ON hot_products(brand_name);
  CREATE INDEX IF NOT EXISTS idx_seller ON hot_products(seller_type);
  CREATE INDEX IF NOT EXISTS idx_margin ON hot_products(gross_margin DESC);
  CREATE INDEX IF NOT EXISTS idx_rating ON hot_products(review_rating DESC);
`);

// 初始管理员
const adminExists = db.prepare("SELECT id FROM users WHERE role='admin' LIMIT 1").get();
if (!adminExists) {
  const creds = createBootstrapAdminCredentials();
  const id = crypto.randomUUID();
  const hash = bcrypt.hashSync(creds.password, 10);
  db.prepare("INSERT INTO users (id, username, password_hash, role, permissions, created_at) VALUES (?,?,?,?,?,?)")
    .run(id, creds.username, hash, 'admin', '["view_data","list_products","manage_shops"]', new Date().toISOString());
  try {
    writeJsonFile(BOOTSTRAP_ADMIN_FILE, {
      username: creds.username,
      password: creds.password,
      source: creds.source,
      generatedAt: new Date().toISOString(),
      note: 'Delete or rotate this password after the first successful login.',
    });
  } catch {}
  log(`创建初始管理员: ${creds.username}（首次凭据已写入 ${path.basename(BOOTSTRAP_ADMIN_FILE)}）`);
}

// ─── JWT 工具 ───
function signToken(user) {
  return jwt.sign({ id: user.id, username: user.username, role: user.role }, JWT_SECRET, { expiresIn: '30d' });
}

function authMiddleware(req, res, next) {
  const auth = req.headers.authorization;
  if (!auth || !auth.startsWith('Bearer ')) return res.status(401).json({ ok: false, error: '未登录' });
  try {
    const payload = jwt.verify(auth.slice(7), JWT_SECRET);
    const user = db.prepare("SELECT * FROM users WHERE id=? AND disabled=0").get(payload.id);
    if (!user) return res.status(401).json({ ok: false, error: '用户不存在或已禁用' });
    req.user = user;
    next();
  } catch {
    return res.status(401).json({ ok: false, error: 'Token 无效或已过期' });
  }
}

function requirePermission(perm) {
  return (req, res, next) => {
    if (req.user.role === 'admin') return next();
    const perms = JSON.parse(req.user.permissions || '[]');
    if (perms.includes(perm)) return next();
    return res.status(403).json({ ok: false, error: '无权限' });
  };
}

function requireAdmin(req, res, next) {
  if (req.user.role !== 'admin') return res.status(403).json({ ok: false, error: '需要管理员权限' });
  next();
}

// ─── 商品 upsert ───
const WB_PROXY_ALLOWED_HOSTS = new Set([
  'content-api.wildberries.ru',
  'discounts-prices-api.wildberries.ru',
  'marketplace-api.wildberries.ru',
  'statistics-api.wildberries.ru',
  'seller-analytics-api.wildberries.ru',
]);

function isAllowedWbProxyUrl(rawUrl) {
  try {
    const parsed = new URL(String(rawUrl));
    return parsed.protocol === 'https:' && WB_PROXY_ALLOWED_HOSTS.has(parsed.hostname);
  } catch {
    return false;
  }
}

/** 管理端「拉详情测试」等：仅允许 Seerfar 官网 ERP 接口，避免开放任意 URL 代理 */
function isAllowedSeerfarErpProxyUrl(rawUrl) {
  try {
    const parsed = new URL(String(rawUrl));
    return (
      parsed.protocol === 'https:' &&
      parsed.hostname === 'www.seerfar.cn' &&
      String(parsed.pathname || '').startsWith('/erp-web/')
    );
  } catch {
    return false;
  }
}

const upsertColumns = [
  'sku', 'source_platform',
  'title', 'image_url', 'product_url', 'price',
  'sales', 'sales_rate', 'revenue', 'revenue_rate', 'gross_margin',
  'review_rating', 'review_count', 'brand_id', 'brand_name', 'seller_id', 'seller_name', 'seller_type',
  'fulfillment', 'category_id', 'category_leaf_id', 'category_path', 'category_cn_path', 'category_en_path',
  'category_rank', 'natural_rank', 'ad_rank', 'cpm',
  'variants', 'volume', 'dimension', 'weight', 'up_days', 'up_months', 'origin_sales', 'updated_at',
];
const upsertPlaceholders = upsertColumns.map(() => '?').join(',');

const upsertWbStmt = db.prepare(`
  INSERT INTO hot_products (${upsertColumns.join(',')})
  VALUES (${upsertPlaceholders})
  ON CONFLICT(sku) DO UPDATE SET
    source_platform=excluded.source_platform,
    title=excluded.title,
    image_url=excluded.image_url,
    product_url=excluded.product_url,
    price=excluded.price,
    sales=excluded.sales,
    sales_rate=excluded.sales_rate,
    revenue=excluded.revenue,
    revenue_rate=excluded.revenue_rate,
    gross_margin=excluded.gross_margin,
    review_rating=excluded.review_rating,
    review_count=excluded.review_count,
    brand_id=excluded.brand_id,
    brand_name=excluded.brand_name,
    seller_id=excluded.seller_id,
    seller_name=excluded.seller_name,
    seller_type=excluded.seller_type,
    fulfillment=excluded.fulfillment,
    category_id=excluded.category_id,
    category_leaf_id=excluded.category_leaf_id,
    category_path=excluded.category_path,
    category_cn_path=excluded.category_cn_path,
    category_en_path=excluded.category_en_path,
    category_rank=excluded.category_rank,
    natural_rank=excluded.natural_rank,
    ad_rank=excluded.ad_rank,
    cpm=excluded.cpm,
    variants=excluded.variants,
    volume=excluded.volume,
    dimension=excluded.dimension,
    weight=excluded.weight,
    up_days=excluded.up_days,
    up_months=excluded.up_months,
    origin_sales=excluded.origin_sales,
    updated_at=excluded.updated_at
`);

// Ozon：只有当已有行不是 WB 时才更新（实现“WB 优先，不被 Ozon 覆盖”）
const upsertOzonStmt = db.prepare(`
  INSERT INTO hot_products (${upsertColumns.join(',')})
  VALUES (${upsertPlaceholders})
  ON CONFLICT(sku) DO UPDATE SET
    source_platform=excluded.source_platform,
    title=excluded.title,
    image_url=excluded.image_url,
    product_url=excluded.product_url,
    price=excluded.price,
    sales=excluded.sales,
    sales_rate=excluded.sales_rate,
    revenue=excluded.revenue,
    revenue_rate=excluded.revenue_rate,
    gross_margin=excluded.gross_margin,
    review_rating=excluded.review_rating,
    review_count=excluded.review_count,
    brand_id=excluded.brand_id,
    brand_name=excluded.brand_name,
    seller_id=excluded.seller_id,
    seller_name=excluded.seller_name,
    seller_type=excluded.seller_type,
    fulfillment=excluded.fulfillment,
    category_id=excluded.category_id,
    category_leaf_id=excluded.category_leaf_id,
    category_path=excluded.category_path,
    category_cn_path=excluded.category_cn_path,
    category_en_path=excluded.category_en_path,
    category_rank=excluded.category_rank,
    natural_rank=excluded.natural_rank,
    ad_rank=excluded.ad_rank,
    cpm=excluded.cpm,
    variants=excluded.variants,
    volume=excluded.volume,
    dimension=excluded.dimension,
    weight=excluded.weight,
    up_days=excluded.up_days,
    up_months=excluded.up_months,
    origin_sales=excluded.origin_sales,
    updated_at=excluded.updated_at
  WHERE hot_products.source_platform != 'wb'
`);

const historyStmt = db.prepare(`
  INSERT OR IGNORE INTO product_history (sku, date, price, sales, revenue, review_count, review_rating, category_rank, gross_margin)
  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
`);

function splitPathSegments(p) {
  if (p === null || p === undefined) return [];
  return String(p)
    .split(/\s*>\s*|\s*›\s*|\s*\/\s*/g)
    .map(s => s.trim())
    .filter(Boolean);
}

function normalizeLeafName(s) {
  return String(s || '')
    .trim()
    .toLowerCase()
    .replace(/\s+/g, ' ');
}

function getLastPathSegment(p) {
  const segs = splitPathSegments(p);
  return segs.length ? segs[segs.length - 1] : '';
}

function buildWbCategoryIndex() {
  const rows = db.prepare(`
    SELECT DISTINCT category_leaf_id, category_id, category_path, category_cn_path, category_en_path
    FROM hot_products
    WHERE category_leaf_id != '' AND (category_cn_path != '' OR category_en_path != '')
  `).all();

  const byLeafCn = new Map();
  const byLeafEn = new Map();

  for (const row of rows) {
    const leafId = String(row.category_leaf_id || '');
    const categoryId = String(row.category_id || '');
    const fullCategoryIds = categoryId ? categoryId.split(',').map(s => s.trim()).filter(Boolean) : [];
    const cnPath = String(row.category_cn_path || '');
    const enPath = String(row.category_en_path || '');
    const titlePath = String(row.category_path || '');

    const leafCn = getLastPathSegment(cnPath);
    const leafEn = getLastPathSegment(enPath);

    const entry = { leafId, fullCategoryIds, cnPath, enPath, titlePath };

    if (leafCn) {
      const key = normalizeLeafName(leafCn);
      if (!byLeafCn.has(key)) byLeafCn.set(key, entry);
    }
    if (leafEn) {
      const key = normalizeLeafName(leafEn);
      if (!byLeafEn.has(key)) byLeafEn.set(key, entry);
    }
  }

  return { byLeafCn, byLeafEn };
}

function mapOzonCategoryToWbCategory(categoryInfoOzon, wbIndex) {
  if (!categoryInfoOzon || !wbIndex) return null;

  const ozonCnPath = categoryInfoOzon.cnTitlePath || '';
  const ozonEnPath = categoryInfoOzon.enTitlePath || '';
  const leafCn = getLastPathSegment(ozonCnPath);
  const leafEn = getLastPathSegment(ozonEnPath);

  if (!leafCn && !leafEn) return null;

  let hit = null;
  if (leafCn) hit = wbIndex.byLeafCn.get(normalizeLeafName(leafCn)) || null;
  if (!hit && leafEn) hit = wbIndex.byLeafEn.get(normalizeLeafName(leafEn)) || null;
  if (!hit) return null;

  return {
    fullCategoryId: hit.fullCategoryIds,
    category: { id: hit.leafId },
    titlePath: hit.titlePath,
    cnTitlePath: hit.cnPath,
    enTitlePath: hit.enPath,
  };
}

/**
 * categoryInfo 有时是 JSON 字符串；或整条路径在独立字段。
 */
function parseCategoryInfoValue(ci) {
  if (ci == null) return null;
  if (typeof ci === 'string') {
    const s = ci.trim();
    if (!s) return null;
    if (s.startsWith('{') || s.startsWith('[')) {
      try {
        return JSON.parse(s);
      } catch {
        return { titlePath: s, cnTitlePath: /[\u4e00-\u9fff]/.test(s) ? s : '', enTitlePath: /[a-zA-Zа-яА-ЯёЁ]/.test(s) && !/[\u4e00-\u9fff]/.test(s) ? s : '' };
      }
    }
    return {
      titlePath: s,
      cnTitlePath: /[\u4e00-\u9fff]/.test(s) ? s : '',
      enTitlePath: /[a-zA-Zа-яА-ЯёЁ]/.test(s) && !/[\u4e00-\u9fff]/.test(s) ? s : '',
    };
  }
  return ci;
}

function joinCategoryTreeParts(arr) {
  if (!Array.isArray(arr) || !arr.length) return '';
  const parts = arr.map((x) => {
    if (x == null) return '';
    if (typeof x === 'string') return x.trim();
    if (typeof x === 'object') return String(x.name || x.title || x.cnTitle || x.label || '').trim();
    return String(x);
  }).filter(Boolean);
  return parts.join(' > ');
}

/**
 * Normalize category info from various raw formats into our DB schema.
 * seerfar.cn may return:
 *   { categoryInfo: { category: { id, title, cnTitle }, titlePath, cnTitlePath, enTitlePath, fullCategoryId: [] } }
 *   { category: "string path" }
 *   { categoryName: "leaf", categoryId: 123 }
 *   { catName: "...", catPath: "..." }
 */
function extractCategoryFields(p) {
  let catIds = '';
  let leafId = '';
  let titlePath = '';
  let cnTitlePath = '';
  let enTitlePath = '';

  let ci = parseCategoryInfoValue(p.categoryInfo);
  if (!ci && p.extra && typeof p.extra === 'object') {
    ci = parseCategoryInfoValue(p.extra.categoryInfo || p.extra.category);
  }
  if (!ci && p.ext && typeof p.ext === 'object') {
    ci = parseCategoryInfoValue(p.ext.categoryInfo || p.ext.category);
  }
  if (!ci && p.metadata && typeof p.metadata === 'object') {
    ci = parseCategoryInfoValue(p.metadata.categoryInfo);
  }
  if (ci && typeof ci === 'object') {
    const fullIds = ci.fullCategoryId || ci.fullCategoryIds || ci.categoryIds || [];
    catIds = (Array.isArray(fullIds) ? fullIds : []).join(',');
    const catObj = ci.category;
    if (typeof catObj === 'string' && catObj.includes('>')) {
      titlePath = titlePath || catObj;
      if (/[\u4e00-\u9fff]/.test(catObj)) cnTitlePath = cnTitlePath || catObj;
      else enTitlePath = enTitlePath || catObj;
    } else if (catObj && typeof catObj === 'object') {
      leafId = leafId || (catObj.id != null ? String(catObj.id) : '');
      const t = catObj.title || catObj.cnTitle || catObj.name || '';
      if (typeof t === 'string' && t) {
        if (/[\u4e00-\u9fff]/.test(t)) cnTitlePath = cnTitlePath || t;
        else enTitlePath = enTitlePath || t;
      }
    }
    leafId = leafId || (ci.category?.id ? String(ci.category.id) : '')
      || (ci.leafId || ci.leaf_id || (catIds ? catIds.split(',').pop() : '') || '');
    titlePath = titlePath || ci.titlePath || ci.title_path || ci.path || ci.ruTitlePath || '';
    cnTitlePath = cnTitlePath || ci.cnTitlePath || ci.cn_title_path || ci.cnPath || '';
    enTitlePath = enTitlePath || ci.enTitlePath || ci.en_title_path || ci.enPath || '';

    // If titlePath exists but cnTitlePath/enTitlePath don't, try to identify language
    if (titlePath && !cnTitlePath && !enTitlePath) {
      if (/[\u4e00-\u9fff]/.test(titlePath)) cnTitlePath = titlePath;
      else if (/[a-zA-Zа-яА-ЯёЁ]/.test(titlePath)) enTitlePath = titlePath;
    }
  }

  // breadcrumbs / 面包屑
  if (!cnTitlePath && !enTitlePath && !titlePath) {
    const bc = p.breadcrumbs || p.breadcrumbList || p.categoryBreadcrumb || p.breadcrumb;
    if (Array.isArray(bc) && bc.length) {
      const joined = bc
        .map((x) => (typeof x === 'string' ? x : (x && (x.name || x.title || x.label || x.cnTitle)) || ''))
        .filter(Boolean)
        .join(' > ');
      if (joined) {
        if (/[\u4e00-\u9fff]/.test(joined)) cnTitlePath = joined;
        else enTitlePath = joined;
        titlePath = titlePath || joined;
      }
    }
  }

  // Fallback: top-level category fields
  if (!cnTitlePath && !enTitlePath && !titlePath) {
    const raw = p.category || p.categoryName || p.category_name || p.catName || p.subjectName || p.subject || p.wbSubject || p.ozonCategoryName || p.goodsCategory || '';
    const rawPathRaw = p.categoryPath || p.category_path || p.catPath || '';
    const rawPathStr = Array.isArray(rawPathRaw)
      ? joinCategoryTreeParts(rawPathRaw)
      : (typeof rawPathRaw === 'string' ? rawPathRaw : '');
    const path = rawPathStr || (typeof raw === 'string' && (raw.includes('>') || raw.includes('›')) ? raw : '');
    const name = typeof raw === 'string' ? raw : '';
    if (path) {
      if (/[\u4e00-\u9fff]/.test(path)) cnTitlePath = path;
      else enTitlePath = path;
      titlePath = titlePath || path;
    } else if (name && !titlePath) {
      if (/[\u4e00-\u9fff]/.test(name)) cnTitlePath = name;
      else enTitlePath = name;
    }
  }

  if (!cnTitlePath && !enTitlePath && !titlePath) {
    const tree = joinCategoryTreeParts(p.categoryTree);
    if (tree) {
      if (/[\u4e00-\u9fff]/.test(tree)) cnTitlePath = tree;
      else enTitlePath = tree;
      titlePath = titlePath || tree;
    }
  }
  if (!cnTitlePath && !enTitlePath && !titlePath) {
    const tree = joinCategoryTreeParts(p.categories);
    if (tree) {
      if (/[\u4e00-\u9fff]/.test(tree)) cnTitlePath = tree;
      else enTitlePath = tree;
      titlePath = titlePath || tree;
    }
  }

  if (!leafId) {
    const rawId = p.categoryId || p.category_id || p.catId
      || (p.extra && (p.extra.categoryId ?? p.extra.leafId))
      || (p.ext && (p.ext.categoryId ?? p.ext.leafId));
    if (rawId != null && rawId !== '') leafId = String(rawId);
  }
  if (!catIds && leafId) catIds = leafId;

  return { catIds, leafId, titlePath, cnTitlePath, enTitlePath };
}

/** 从 dimension 等 JSON 里再尝试抠类目（部分接口把扩展信息塞这里） */
function extractCategoryFieldsWithDimensionFallback(p, base) {
  const { catIds, leafId, titlePath, cnTitlePath, enTitlePath } = base;
  if (cnTitlePath || enTitlePath || titlePath) return base;
  const tryMerge = (blob) => {
    if (!blob || typeof blob !== 'object') return null;
    const extra = extractCategoryFields({ ...p, ...blob, categoryInfo: blob.categoryInfo || blob.category || blob });
    if (extra.cnTitlePath || extra.enTitlePath || extra.titlePath || extra.leafId) return extra;
    return null;
  };
  if (p.dimension) {
    try {
      const dim = typeof p.dimension === 'string' ? JSON.parse(p.dimension) : p.dimension;
      const m = tryMerge(dim);
      if (m) {
        return {
          catIds: m.catIds || catIds,
          leafId: m.leafId || leafId,
          titlePath: m.titlePath || titlePath,
          cnTitlePath: m.cnTitlePath || cnTitlePath,
          enTitlePath: m.enTitlePath || enTitlePath,
        };
      }
    } catch {}
  }
  for (const key of ['extra', 'ext', 'raw', '_raw']) {
    const blob = p[key];
    if (blob && typeof blob === 'object') {
      const m = tryMerge(blob);
      if (m) {
        return {
          catIds: m.catIds || catIds,
          leafId: m.leafId || leafId,
          titlePath: m.titlePath || titlePath,
          cnTitlePath: m.cnTitlePath || cnTitlePath,
          enTitlePath: m.enTitlePath || enTitlePath,
        };
      }
    }
  }
  return base;
}

/**
 * 从接口各形态字段推导 SKU（入库主键）。仅依赖 sku 会导致 nmId/vendorCode 等形态全部丢弃。
 */
/** Excel 模式：仅保留表格中声明的 SKU，或标题包含表格中的关键词 */
function getCategoryText(r) {
  if (!r) return '';
  const ci = r.categoryInfo;
  if (!ci) return '';
  if (typeof ci === 'string') {
    try { const parsed = JSON.parse(ci); return getCategoryText({ categoryInfo: parsed }); } catch { return ci; }
  }
  if (typeof ci === 'object') {
    const parts = [
      ci.cnTitlePath, ci.cnTitle,
      ci.category?.cnTitle, ci.category?.title, ci.category?.enTitle,
      ci.titlePath, ci.enTitlePath,
    ];
    return parts.filter(Boolean).join(' ').toLowerCase();
  }
  return '';
}

function filterRecordsByExcelPlan(records, excelPlan) {
  if (!Array.isArray(records) || !excelPlan?.filter) return records;
  const f = excelPlan.filter;

  let result = records;

  if (f.mode === 'sku' && f.allowedSkus.size > 0) {
    result = result.filter((r) => {
      const sku = String(deriveProductSku(r) || '').trim();
      if (!sku) return false;
      if (f.allowedSkus.has(sku)) return true;
      for (const a of f.allowedSkus) {
        const x = String(a).trim();
        if (!x) continue;
        if (x === sku || sku.includes(x) || x.includes(sku)) return true;
      }
      return false;
    });
  }

  if (f.mode === 'title' && f.titleNeedles.length > 0) {
    result = result.filter((r) => {
      const t = String(r.title || r.name || r.productName || r.productTitle || '').toLowerCase();
      return f.titleNeedles.some((n) => n && t.includes(n));
    });
  }

  if (f.badCategoryKeywords && f.badCategoryKeywords.length > 0) {
    const before = result.length;
    result = result.filter((r) => {
      const catText = getCategoryText(r);
      if (!catText) return true;
      return !f.badCategoryKeywords.some((bad) => catText.includes(bad.toLowerCase()));
    });
    const blocked = before - result.length;
    if (blocked > 0) log(`[filter] 拦截不好卖类目: ${blocked} 条`);
  }

  return result;
}

function getExcelCrawlPlanOrNull() {
  const p = resolveExcelPathFromEnv();
  if (!p) return null;
  try {
    const maxPagesPerStrategy = Math.max(1, Number.parseInt(String(process.env.CRAWL_EXCEL_MAX_PAGES || '80'), 10) || 80);
    const platforms = process.env.CRAWL_EXCEL_PLATFORMS || 'both';
    return loadExcelCrawlPlan(p, { maxPagesPerStrategy, platforms });
  } catch (e) {
    log(`[excel] 读取失败: ${e.message}`);
    return null;
  }
}

function deriveProductSku(p) {
  if (!p || typeof p !== 'object') return '';
  const tryVal = (v) => {
    if (v === undefined || v === null || v === '') return '';
    const s = String(v).trim();
    if (!s || s === 'undefined' || s === 'null') return '';
    return s;
  };
  if (p.sku != null && p.sku !== '') {
    const s = tryVal(p.sku);
    if (s) return s;
  }
  const nm = p.nmId ?? p.nm_id ?? p.nmID ?? p.NmId;
  if (nm != null && nm !== '') {
    const s = tryVal(nm);
    if (s) return s;
  }
  if (p.vendorCode != null && p.vendorCode !== '') {
    const s = tryVal(p.vendorCode);
    if (s) return s;
  }
  if (p.productId != null) {
    const s = tryVal(p.productId);
    if (s) return s;
  }
  if (p.offerId != null) {
    const s = tryVal(p.offerId);
    if (s) return s;
  }
  if (p.id != null && (typeof p.id === 'string' || typeof p.id === 'number')) {
    return tryVal(p.id);
  }
  return '';
}

let _categoryDiagLogged = false;

function buildDimensionValue(p) {
  if (p?.dimension) {
    return typeof p.dimension === 'string' ? p.dimension : JSON.stringify(p.dimension);
  }

  const length = Math.round(Number(p?.length ?? p?.l ?? p?.lengthCm ?? 0)) || 0;
  const width = Math.round(Number(p?.width ?? p?.w ?? p?.widthCm ?? 0)) || 0;
  const height = Math.round(Number(p?.height ?? p?.h ?? p?.heightCm ?? 0)) || 0;

  if (length > 0 || width > 0 || height > 0) {
    return JSON.stringify({ length, width, height });
  }

  const maybeSize = p?.size || p?.sizeText || p?.dimensionText;
  if (typeof maybeSize === 'string' && maybeSize.trim()) {
    return maybeSize.trim();
  }

  return '';
}

function buildWeightValue(p) {
  const pick = (v) => {
    const n = Number(v);
    return Number.isFinite(n) && n > 0 ? n : 0;
  };

  const direct = [
    p?.weight,
    p?.weightKg,
    p?.weight_kg,
    p?.weightGram,
    p?.weightGrams,
    p?.weight_g,
    p?.grossWeight,
    p?.gross_weight,
    p?.weightBrutto,
  ];
  for (const v of direct) {
    const n = pick(v);
    if (n > 0) return n;
  }

  const dim = p?.dimension;
  if (dim) {
    try {
      const obj = typeof dim === 'string' ? JSON.parse(dim) : dim;
      const fromDim = [
        obj?.weight,
        obj?.weightKg,
        obj?.weight_kg,
        obj?.weightGram,
        obj?.weightGrams,
        obj?.weight_g,
        obj?.weightBrutto,
      ];
      for (const v of fromDim) {
        const n = pick(v);
        if (n > 0) return n;
      }
    } catch {}
  }

  return null;
}

const upsertMany = db.transaction((products) => {
  let count = 0;
  const today = new Date().toISOString().slice(0, 10);
  const hasOzon = Array.isArray(products) && products.some((p) => p && p.sourcePlatform === 'ozon');
  const wbIndexForOzon = hasOzon ? buildWbCategoryIndex() : null;

  for (const raw of products) {
    try {
      if (!raw || typeof raw !== 'object') continue;
      const skuStr = deriveProductSku(raw);
      if (!skuStr) continue;
      const p = { ...raw, sku: skuStr };
      const hasTitle = !!(p.title || p.name || p.productName || p.productTitle);
      const hasMetrics = p.price != null || p.sales != null || p.revenue != null || p.sku;
      if (!hasTitle && !hasMetrics) continue;

      // Diagnostic: log raw category fields for first record to aid debugging
      if (!_categoryDiagLogged && count === 0) {
        _categoryDiagLogged = true;
        const catRelated = {};
        for (const k of Object.keys(p)) {
          const kl = k.toLowerCase();
          if (kl.includes('cat') || kl.includes('subject') || kl === 'categoryinfo') catRelated[k] = typeof p[k] === 'object' ? JSON.stringify(p[k])?.substring(0, 300) : p[k];
        }
        log(`[upsert-diag] 首条商品类目字段: ${JSON.stringify(catRelated)}`);
        log(`[upsert-diag] 首条商品全部字段名: ${Object.keys(p).join(', ')}`);
      }

      const sourcePlatformRaw = String(p?.sourcePlatform || '').toLowerCase();
      const sourcePlatform = sourcePlatformRaw === 'ozon'
        ? 'ozon'
        : sourcePlatformRaw === 'yemeidata'
          ? 'yemeidata'
          : 'wb';
      const stmt = sourcePlatform === 'ozon' ? upsertOzonStmt : upsertWbStmt;
      let fields = extractCategoryFields(p);
      fields = extractCategoryFieldsWithDimensionFallback(p, fields);
      if (sourcePlatform === 'ozon' && wbIndexForOzon) {
        const parsedCi = parseCategoryInfoValue(p.categoryInfo);
        const ciForMap = {
          ...(typeof parsedCi === 'object' && parsedCi ? parsedCi : {}),
          cnTitlePath: fields.cnTitlePath || (parsedCi && parsedCi.cnTitlePath) || '',
          enTitlePath: fields.enTitlePath || (parsedCi && parsedCi.enTitlePath) || '',
          titlePath: fields.titlePath || (parsedCi && parsedCi.titlePath) || '',
        };
        const mapped = mapOzonCategoryToWbCategory(ciForMap, wbIndexForOzon);
        if (mapped) {
          fields = extractCategoryFields({ ...p, categoryInfo: { ...ciForMap, ...mapped } });
          fields = extractCategoryFieldsWithDimensionFallback(p, fields);
        }
      }
      const { catIds, leafId, titlePath, cnTitlePath, enTitlePath } = fields;
      const ful = Array.isArray(p.fulfillment) ? p.fulfillment.join(',') : (p.fulfillment || '');
      const dim = buildDimensionValue(p);
      let imageUrl = p.imageUrl || p.imgUrl || p.image || p.img || '';
      if (!imageUrl) {
        const nmId = Number(p.nmId || p.nmID || p.nm_id || p.sku);
        if (Number.isFinite(nmId) && nmId > 0 && sourcePlatform !== 'ozon') {
          const vol = Math.floor(nmId / 100000);
          const part = Math.floor(nmId / 1000);
          let bn = 1;
          if (vol <= 143) bn = 1; else if (vol <= 287) bn = 2; else if (vol <= 431) bn = 3;
          else if (vol <= 719) bn = 4; else if (vol <= 1007) bn = 5; else if (vol <= 1061) bn = 6;
          else if (vol <= 1115) bn = 7; else if (vol <= 1169) bn = 8; else if (vol <= 1313) bn = 9;
          else if (vol <= 1601) bn = 10; else if (vol <= 1655) bn = 11; else if (vol <= 1919) bn = 12;
          else if (vol <= 2045) bn = 13; else if (vol <= 2189) bn = 14; else if (vol <= 2405) bn = 15;
          else if (vol <= 2621) bn = 16; else if (vol <= 2837) bn = 17; else if (vol <= 3053) bn = 18;
          else if (vol <= 3269) bn = 19; else if (vol <= 3485) bn = 20; else if (vol <= 3701) bn = 21;
          else if (vol <= 3917) bn = 22; else if (vol <= 4133) bn = 23; else bn = 24;
          imageUrl = `https://basket-${String(bn).padStart(2,'0')}.wbbasket.ru/vol${vol}/part${part}/${nmId}/images/big/1.webp`;
        }
      }
      stmt.run(
        String(p.sku || ''), sourcePlatform, p.title || p.name || p.productName || p.productTitle || '', imageUrl, p.productUrl || p.url || '', p.price ?? 0,
        p.sales ?? p.monthlySales ?? 0, p.salesRate ?? 0, p.revenue ?? p.monthlyRevenue ?? 0, p.revenueRate ?? 0, p.grossMargin ?? 0,
        p.reviewRating ?? 0, p.reviewCount ?? 0,
        String(p.brandId || p.brand_id || ''), p.brandName || p.brand_name || '', String(p.sellerId || ''), p.sellerName || '', p.sellerType ?? 0,
        ful, catIds, leafId, titlePath, cnTitlePath, enTitlePath,
        p.categoryRank ?? 0, p.naturalRank ?? 0, p.adRank ?? 0, p.cpm ?? 0,
        p.variants ?? 0, p.volume ?? 0, dim, buildWeightValue(p), p.upDays ?? 0, p.upMonths ?? 0, p.originSales ?? 0,
        new Date().toISOString(),
      );
      historyStmt.run(
        String(p.sku || ''), today, p.price ?? 0,
        p.sales ?? p.monthlySales ?? 0, p.revenue ?? p.monthlyRevenue ?? 0,
        p.reviewCount ?? 0, p.reviewRating ?? 0, p.categoryRank ?? 0, p.grossMargin ?? 0,
      );
      count++;
    } catch (e) {
      if (count === 0) log(`[upsert] 首条入库失败: ${e.message}, sku=${raw?.sku}, keys=${Object.keys(raw || {}).join(',')}`);
    }
  }
  if (Array.isArray(products) && products.length > 0 && count === 0) {
    const s = products[0];
    log(`[upsert-warn] 本批 ${products.length} 条全部未入库。首条键: ${Object.keys(s || {}).slice(0, 40).join(', ')}；推导SKU=${deriveProductSku(s)}`);
  }
  return count;
});

// ─── 爬虫调度 ───
let syncAbortRequested = false;
let syncStatus = { running: false, message: '', progress: 0, total: 0, dbTotal: 0, lastSync: null };
let credentials = null;

async function runCrawlCycle(platform = 'both', source = 'seerfar') {
  if (syncStatus.running) return;
  if (!credentials) { log('未设置凭据，跳过爬取'); return; }
  syncStatus.running = true;
  syncAbortRequested = false;
  setCrawlerSource(source);
  const startTime = Date.now();
  let totalFetched = 0;
  const needOzon = platform === 'ozon' || platform === 'both';
  let wbCategoryIndex = needOzon ? buildWbCategoryIndex() : null;

  // Build dynamic strategies with top categories from DB
  let topCats = [];
  try {
    topCats = db.prepare(`SELECT category_leaf_id as id, category_cn_path as name FROM hot_products WHERE category_leaf_id != '' GROUP BY category_leaf_id ORDER BY COUNT(*) DESC LIMIT 15`).all();
  } catch {}
  const dynamicStrategies = buildSearchStrategies(topCats);

  const excelPlan = source === 'yemeidata' ? null : getExcelCrawlPlanOrNull();
  const strategiesToUse = source === 'yemeidata'
    ? [
      {
        name: 'YemeiData-WB-热销榜',
        platform: platform === 'ozon' ? 'ozon' : 'wb',
        keyword: '',
        filters: {},
        maxPages: 1,
      },
    ]
    : (
      excelPlan && Array.isArray(excelPlan.strategies) && excelPlan.strategies.length > 0
        ? excelPlan.strategies
        : dynamicStrategies
    );
  if (source !== 'yemeidata') {
    if (excelPlan && excelPlan.strategies?.length) {
      log(`[excel] ${excelPlan.diag}`);
    } else if (resolveExcelPathFromEnv()) {
      log(`[excel] 已设置 CRAWL_EXCEL_PATH 但未生成策略（检查表头是否含关键词/标题/SKU，或首列是否有内容）`);
    }
  }

  let ozonCategoryMapFailCount = 0;
  let lastCrawlProgressMsg = '';
  const logId = db.prepare(`INSERT INTO sync_log (started_at, status) VALUES (?, 'running')`).run(new Date().toISOString()).lastInsertRowid;
  try {
    log(`=== 开始爬取 source=${source}, platform=${platform} ===`);
    await ensureLoggedIn(credentials.email, credentials.password);
    const crawlResult = await crawlAll(
      (records) => {
        let base = records;
        if (excelPlan?.filter) {
          const before = Array.isArray(base) ? base.length : 0;
          base = filterRecordsByExcelPlan(base, excelPlan);
          const after = Array.isArray(base) ? base.length : 0;
          if (before > 0 && after < before) {
            log(`[excel] 过滤: ${before} → ${after} 条`);
          }
        }

        const withSourceTagged = Array.isArray(base) && source === 'yemeidata'
          ? base.map((r) => (r && typeof r === 'object' ? { ...r, sourcePlatform: 'yemeidata' } : r))
          : base;

        const processed = Array.isArray(withSourceTagged) && needOzon && wbCategoryIndex
          ? withSourceTagged.map((r) => {
            if (r?.sourcePlatform === 'ozon') {
              if (wbCategoryIndex && !wbCategoryIndex.byLeafCn.size && !wbCategoryIndex.byLeafEn.size) {
                wbCategoryIndex = buildWbCategoryIndex();
              }
              const mapped = mapOzonCategoryToWbCategory(r.categoryInfo, wbCategoryIndex);
              if (mapped) return { ...r, categoryInfo: mapped };
              ozonCategoryMapFailCount++;
            }
            return r;
          })
          : withSourceTagged;

        const inserted = upsertMany(processed);
        totalFetched += records.length;
        syncStatus.dbTotal = db.prepare('SELECT COUNT(*) as cnt FROM hot_products').get().cnt;
        if (records.length > 0 && inserted === 0) {
          log(`[warn] ${records.length} 条数据全部入库失败！首条: ${JSON.stringify(records[0]).substring(0, 200)}`);
        }
      },
      (msg, current, total) => {
        syncStatus.message = msg;
        syncStatus.progress = current;
        syncStatus.total = total;
        if (typeof msg === 'string' && msg.trim()) lastCrawlProgressMsg = msg;
      },
      credentials,
      platform,
      strategiesToUse,
      { shouldAbort: () => syncAbortRequested },
    );
    const dbTotal = db.prepare('SELECT COUNT(*) as cnt FROM hot_products').get().cnt;
    const duration = Math.round((Date.now() - startTime) / 1000);
    const crawlAborted = !!(crawlResult && crawlResult.aborted);
    const syncLogStatus = crawlAborted ? 'stopped' : 'done';
    db.prepare(`UPDATE sync_log SET finished_at=?, total_fetched=?, total_db=?, duration_s=?, status=? WHERE id=?`)
      .run(new Date().toISOString(), totalFetched, dbTotal, duration, syncLogStatus, logId);
    syncStatus.dbTotal = dbTotal;
    syncStatus.lastSync = new Date().toISOString();
    syncStatus.message = crawlAborted
      ? `已停止(${source}): 库内 ${dbTotal}条, 耗时${duration}s`
      : `完成(${source}): ${dbTotal}条, 耗时${duration}s`;
    if (lastCrawlProgressMsg) {
      // 保留最后一次爬虫诊断信息，便于定位“抓不到数据”
      syncStatus.message += `；最后进度: ${lastCrawlProgressMsg.slice(0, 120)}`;
    }
    if (needOzon && ozonCategoryMapFailCount > 0) {
      syncStatus.message += `；Ozon 类目映射失败 ${ozonCategoryMapFailCount}`;
    }
    log(crawlAborted ? `=== 爬取已停止 source=${source}: ${dbTotal}条, 耗时${duration}s ===` : `=== 爬取完成 source=${source}: ${dbTotal}条, 耗时${duration}s ===`);
  } catch (err) {
    log(`爬取异常: ${err.message}`);
    syncStatus.message = `失败(${source}): ${err.message}`;
    syncStatus.lastSync = new Date().toISOString();
    db.prepare(`UPDATE sync_log SET finished_at=?, status='error' WHERE id=?`).run(new Date().toISOString(), logId);
  } finally {
    syncStatus.running = false;
    syncStatus.progress = 0;
    syncStatus.total = 0;
  }
}

async function enrichMissingProductData() {
  const BATCH = 30;
  const rows = db.prepare(
    `SELECT sku FROM hot_products WHERE (weight IS NULL OR weight = 0) AND source_platform = 'wb' ORDER BY updated_at DESC LIMIT ?`
  ).all(BATCH);
  if (!rows.length) return;
  log(`[enrich] 补全缺失数据: ${rows.length} 个商品`);
  const updateStmt = db.prepare(`UPDATE hot_products SET weight=?, dimension=? WHERE sku=?`);
  let enriched = 0;
  for (const row of rows) {
    const nmId = Number(row.sku);
    if (!Number.isFinite(nmId) || nmId <= 0) continue;
    try {
      const vol = Math.floor(nmId / 100000);
      const part = Math.floor(nmId / 1000);
      let bn = 0;
      if (vol <= 143) bn = 0; else if (vol <= 287) bn = 1; else if (vol <= 431) bn = 2;
      else if (vol <= 719) bn = 3; else if (vol <= 1007) bn = 4; else if (vol <= 1061) bn = 5;
      else if (vol <= 1115) bn = 6; else if (vol <= 1169) bn = 7; else if (vol <= 1313) bn = 8;
      else if (vol <= 1601) bn = 9; else if (vol <= 1655) bn = 10; else if (vol <= 1919) bn = 11;
      else if (vol <= 2045) bn = 12; else if (vol <= 2189) bn = 13; else if (vol <= 2405) bn = 14;
      else if (vol <= 2621) bn = 15; else bn = 16;
      const host = `https://basket-${String(bn + 1).padStart(2, '0')}.wb.ru`;
      const url = `${host}/vol${vol}/part${part}/${nmId}/info/ru/card.json`;
      const resp = await fetch(url, { signal: AbortSignal.timeout(8000) });
      if (!resp.ok) continue;
      const card = await resp.json();
      let weight = null;
      let dim = '';
      const options = card?.options || card?.characteristics || [];
      const allChars = Array.isArray(options) ? options.flatMap(g => Array.isArray(g) ? g : [g]) : [];
      for (const c of allChars) {
        const name = String(c?.name || c?.key || '').toLowerCase();
        if (name.includes('вес') || name.includes('масса') || name.includes('weight')) {
          const v = Number(c?.value || c?.v || 0);
          if (v > 0) { weight = v <= 10 ? v : v / 1000; break; }
        }
      }
      const sizes = card?.sizes_table?.values || card?.compositions || [];
      if (Array.isArray(sizes)) {
        for (const s of sizes) {
          const vals = s?.techSizes || [];
          if (Array.isArray(vals)) {
            for (const ts of vals) {
              if (ts?.length && ts?.width && ts?.height) {
                dim = JSON.stringify({ length: ts.length, width: ts.width, height: ts.height });
                break;
              }
            }
          }
          if (dim) break;
        }
      }
      if (weight || dim) {
        updateStmt.run(weight, dim, row.sku);
        enriched++;
      }
      await new Promise(r => setTimeout(r, 300));
    } catch {}
  }
  if (enriched > 0) log(`[enrich] 补全完成: ${enriched}/${rows.length}`);
}

const CRAWL_INTERVAL_MIN = Math.max(1, Number.parseInt(String(process.env.CRAWL_INTERVAL_MINUTES || '2'), 10) || 2);
const PLATFORM_SWITCH_HOURS = Math.max(1, Number(process.env.CRAWL_PLATFORM_SWITCH_HOURS || 12));
let continuousCrawlRunning = false;

async function continuousCrawl() {
  if (continuousCrawlRunning) return;
  continuousCrawlRunning = true;
  let consecutiveCrashes = 0;
  let platformCycleStart = Date.now();
  let currentPlatform = (process.env.CRAWL_START_PLATFORM || 'wb').toLowerCase();
  log(`交替爬取模式: ${PLATFORM_SWITCH_HOURS}h 切换一次 WB/Ozon`);

  while (true) {
    const elapsed = (Date.now() - platformCycleStart) / 3600000;
    if (elapsed >= PLATFORM_SWITCH_HOURS) {
      currentPlatform = currentPlatform === 'wb' ? 'ozon' : 'wb';
      platformCycleStart = Date.now();
      log(`=== 平台切换: ${currentPlatform.toUpperCase()}（每 ${PLATFORM_SWITCH_HOURS}h 交替）===`);
    }

    try {
      if (!credentials?.email) {
        log('无爬虫凭据，暂停轮询（配置凭据后将自动继续）');
        await new Promise(r => setTimeout(r, 60_000));
        continue;
      }
      await runCrawlCycle(currentPlatform);
      try { await enrichMissingProductData(); } catch {}
      consecutiveCrashes = 0;
    } catch (e) {
      consecutiveCrashes++;
      log(`爬取轮次异常 (连续 ${consecutiveCrashes} 次): ${e.message}`);
      if (consecutiveCrashes >= 5) {
        log('连续崩溃 5 次，重新初始化浏览器...');
        try { await closeBrowser(); } catch {}
        consecutiveCrashes = 0;
      }
    }
    const waitMin = CRAWL_INTERVAL_MIN;
    log(`本轮完成(${currentPlatform})，${waitMin}min 后继续；距离切换平台还有 ${Math.round((PLATFORM_SWITCH_HOURS - (Date.now() - platformCycleStart) / 3600000) * 60)}min`);
    await new Promise(r => setTimeout(r, waitMin * 60 * 1000));
  }
}

// ─── Express ───
const app = express();
app.use(cors());
app.use(express.json({ limit: '50mb' }));

// ═══ 认证 API（无需 JWT）═══

app.post('/api/auth/login', (req, res) => {
  const { username, password } = req.body;
  if (!username || !password) return res.json({ ok: false, error: '用户名和密码不能为空' });
  const user = db.prepare("SELECT * FROM users WHERE username=?").get(username);
  if (!user) return res.json({ ok: false, error: '用户不存在' });
  if (user.disabled) return res.json({ ok: false, error: '账户已禁用' });
  if (!bcrypt.compareSync(password, user.password_hash)) return res.json({ ok: false, error: '密码错误' });
  db.prepare("UPDATE users SET last_login=? WHERE id=?").run(new Date().toISOString(), user.id);
  const token = signToken(user);
  const perms = JSON.parse(user.permissions || '[]');
  res.json({ ok: true, data: { token, user: { id: user.id, username: user.username, role: user.role, permissions: perms } } });
});

app.get('/api/auth/me', authMiddleware, (req, res) => {
  const u = req.user;
  res.json({ ok: true, data: { id: u.id, username: u.username, role: u.role, permissions: JSON.parse(u.permissions || '[]'), createdAt: u.created_at } });
});

app.post('/api/auth/change-password', authMiddleware, (req, res) => {
  const { oldPassword, newPassword } = req.body;
  if (!bcrypt.compareSync(oldPassword, req.user.password_hash)) return res.json({ ok: false, error: '旧密码错误' });
  const hash = bcrypt.hashSync(newPassword, 10);
  db.prepare("UPDATE users SET password_hash=? WHERE id=?").run(hash, req.user.id);
  res.json({ ok: true });
});

// ═══ 管理员 API ═══

app.get('/api/admin/users', authMiddleware, requireAdmin, (_req, res) => {
  const users = db.prepare("SELECT id, username, role, permissions, created_by, created_at, last_login, disabled FROM users ORDER BY created_at").all();
  res.json({ ok: true, data: users.map(u => ({ ...u, permissions: JSON.parse(u.permissions || '[]') })) });
});

app.post('/api/admin/users', authMiddleware, requireAdmin, (req, res) => {
  const { username, password, permissions = ['manage_shops', 'stale_management'] } = req.body;
  if (!username || !password) return res.json({ ok: false, error: '用户名和密码不能为空' });
  const exists = db.prepare("SELECT id FROM users WHERE username=?").get(username);
  if (exists) return res.json({ ok: false, error: '用户名已存在' });
  const id = crypto.randomUUID();
  const hash = bcrypt.hashSync(password, 10);
  db.prepare("INSERT INTO users (id, username, password_hash, role, permissions, created_by, created_at) VALUES (?,?,?,?,?,?,?)")
    .run(id, username, hash, 'user', JSON.stringify(permissions), req.user.id, new Date().toISOString());
  res.json({ ok: true, data: { id, username, role: 'user', permissions } });
});

app.put('/api/admin/users/:id', authMiddleware, requireAdmin, (req, res) => {
  const { id } = req.params;
  const user = db.prepare("SELECT * FROM users WHERE id=?").get(id);
  if (!user) return res.json({ ok: false, error: '用户不存在' });
  if (user.role === 'admin' && req.user.id !== user.id) return res.json({ ok: false, error: '不能修改其他管理员' });
  const { permissions, disabled, password } = req.body;
  if (permissions !== undefined) db.prepare("UPDATE users SET permissions=? WHERE id=?").run(JSON.stringify(permissions), id);
  if (disabled !== undefined) db.prepare("UPDATE users SET disabled=? WHERE id=?").run(disabled ? 1 : 0, id);
  if (password) db.prepare("UPDATE users SET password_hash=? WHERE id=?").run(bcrypt.hashSync(password, 10), id);
  res.json({ ok: true });
});

app.delete('/api/admin/users/:id', authMiddleware, requireAdmin, (req, res) => {
  const { id } = req.params;
  const user = db.prepare("SELECT * FROM users WHERE id=?").get(id);
  if (!user) return res.json({ ok: false, error: '用户不存在' });
  if (user.role === 'admin') return res.json({ ok: false, error: '不能删除管理员' });
  db.prepare("DELETE FROM users WHERE id=?").run(id);
  res.json({ ok: true });
});

// ═══ 数据 API（需要 JWT + view_data 权限）═══

app.get('/api/products', authMiddleware, requirePermission('view_data'), (req, res) => {
  const {
    keyword, categoryId, sellerType, fulfillment, brand,
    priceMin, priceMax, salesMin, salesMax, revenueMin, revenueMax,
    ratingMin, ratingMax, marginMin, marginMax,
    reviewCountMin, upDaysMin, upDaysMax,
    sort = 'sales', dir = 'DESC', page = 1, size = 50,
  } = req.query;
  const conditions = [];
  const params = [];
  if (keyword) { conditions.push(`(title LIKE ? OR brand_name LIKE ? OR category_cn_path LIKE ? OR sku = ?)`); const kw = `%${keyword}%`; params.push(kw, kw, kw, keyword); }
  if (req.query.platform && req.query.platform !== 'all') { conditions.push(`source_platform = ?`); params.push(req.query.platform); }
  if (categoryId) { conditions.push(`(category_id LIKE ? OR category_leaf_id = ?)`); params.push(`%${categoryId}%`, categoryId); }
  if (sellerType !== undefined && sellerType !== '') { conditions.push(`seller_type = ?`); params.push(Number(sellerType)); }
  if (fulfillment) { const fuls = fulfillment.split(','); conditions.push(`(${fuls.map(() => 'fulfillment LIKE ?').join(' OR ')})`); fuls.forEach(f => params.push(`%${f}%`)); }
  if (brand) { conditions.push(`brand_name LIKE ?`); params.push(`%${brand}%`); }
  if (priceMin) { conditions.push(`price >= ?`); params.push(Number(priceMin)); }
  if (priceMax) { conditions.push(`price <= ?`); params.push(Number(priceMax)); }
  if (salesMin) { conditions.push(`sales >= ?`); params.push(Number(salesMin)); }
  if (salesMax) { conditions.push(`sales <= ?`); params.push(Number(salesMax)); }
  if (revenueMin) { conditions.push(`revenue >= ?`); params.push(Number(revenueMin)); }
  if (revenueMax) { conditions.push(`revenue <= ?`); params.push(Number(revenueMax)); }
  if (ratingMin) { conditions.push(`review_rating >= ?`); params.push(Number(ratingMin)); }
  if (ratingMax) { conditions.push(`review_rating <= ?`); params.push(Number(ratingMax)); }
  if (marginMin) { conditions.push(`gross_margin >= ?`); params.push(Number(marginMin)); }
  if (marginMax) { conditions.push(`gross_margin <= ?`); params.push(Number(marginMax)); }
  if (reviewCountMin) { conditions.push(`review_count >= ?`); params.push(Number(reviewCountMin)); }
  if (upDaysMin) { conditions.push(`up_days >= ?`); params.push(Number(upDaysMin)); }
  if (upDaysMax) { conditions.push(`up_days <= ?`); params.push(Number(upDaysMax)); }
  if (req.query.salesRateMin) { conditions.push(`sales_rate >= ?`); params.push(Number(req.query.salesRateMin)); }
  if (req.query.salesRateMax) { conditions.push(`sales_rate <= ?`); params.push(Number(req.query.salesRateMax)); }
  if (req.query.revenueRateMin) { conditions.push(`revenue_rate >= ?`); params.push(Number(req.query.revenueRateMin)); }
  if (req.query.revenueRateMax) { conditions.push(`revenue_rate <= ?`); params.push(Number(req.query.revenueRateMax)); }
  if (req.query.categoryRankMin) { conditions.push(`category_rank >= ?`); params.push(Number(req.query.categoryRankMin)); }
  if (req.query.categoryRankMax) { conditions.push(`category_rank <= ?`); params.push(Number(req.query.categoryRankMax)); }
  const where = conditions.length > 0 ? `WHERE ${conditions.join(' AND ')}` : '';
  const sortMap = { sales:'sales', revenue:'revenue', price:'price', reviewRating:'review_rating', grossMargin:'gross_margin', upDays:'up_days', reviewCount:'review_count', salesRate:'sales_rate', revenueRate:'revenue_rate', categoryRank:'category_rank', cpm:'cpm' };
  const sortCol = sortMap[sort] || 'sales';
  const direction = dir === 'ASC' ? 'ASC' : 'DESC';
  const offset = (Number(page) - 1) * Number(size);
  const total = db.prepare(`SELECT COUNT(*) as cnt FROM hot_products ${where}`).get(...params).cnt;
  const records = db.prepare(`SELECT * FROM hot_products ${where} ORDER BY ${sortCol} ${direction} LIMIT ? OFFSET ?`).all(...params, Number(size), offset).map(mapRow);
  res.json({ ok: true, data: { records, total, page: Number(page), size: Number(size) } });
});

app.get('/api/categories', authMiddleware, requirePermission('view_data'), (_req, res) => {
  const rows = db.prepare(`SELECT category_leaf_id as id, category_cn_path as cnPath, category_en_path as enPath, category_path as ruPath, COUNT(*) as count FROM hot_products WHERE category_leaf_id != '' GROUP BY category_leaf_id ORDER BY count DESC LIMIT 200`).all();
  res.json({ ok: true, data: rows });
});

app.get('/api/brands', authMiddleware, requirePermission('view_data'), (req, res) => {
  const { keyword } = req.query;
  let sql = `SELECT brand_name as name, COUNT(*) as count FROM hot_products WHERE brand_name != ''`;
  const params = [];
  if (keyword) { sql += ` AND brand_name LIKE ?`; params.push(`%${keyword}%`); }
  sql += ` GROUP BY brand_name ORDER BY count DESC LIMIT 100`;
  res.json({ ok: true, data: db.prepare(sql).all(...params) });
});

// ═══ 商品趋势 API ═══

app.get('/api/products/:sku/trend', authMiddleware, requirePermission('view_data'), (req, res) => {
  const { sku } = req.params;
  const { days = 30 } = req.query;
  const since = new Date(Date.now() - Number(days) * 86400000).toISOString().slice(0, 10);
  const rows = db.prepare(
    `SELECT date, price, sales, revenue, review_count, review_rating, category_rank, gross_margin
     FROM product_history WHERE sku = ? AND date >= ? ORDER BY date ASC`
  ).all(sku, since);
  res.json({ ok: true, data: rows });
});

app.get('/api/products/:sku', authMiddleware, requirePermission('view_data'), (req, res) => {
  const { sku } = req.params;
  const row = db.prepare('SELECT * FROM hot_products WHERE sku = ?').get(sku);
  if (!row) return res.json({ ok: false, error: '商品不存在' });
  res.json({ ok: true, data: mapRow(row) });
});

app.get('/api/stats', authMiddleware, (_req, res) => {
  const row = db.prepare('SELECT COUNT(*) as total, MAX(updated_at) as lastUpdate FROM hot_products').get();
  const lastLog = db.prepare('SELECT * FROM sync_log ORDER BY id DESC LIMIT 1').get();
  let excelCrawlActive = false;
  let excelCrawlKeywords = 0;
  let excelCrawlStrategies = 0;
  try {
    const pl = getExcelCrawlPlanOrNull();
    excelCrawlActive = !!(pl && pl.strategies?.length > 0);
    excelCrawlKeywords = pl?.filter?.categoryKeywords?.length || 0;
    excelCrawlStrategies = pl?.strategies?.length || 0;
  } catch { /* ignore */ }
  res.json({
    ok: true,
    data: {
      total: row.total,
      lastUpdate: row.lastUpdate,
      syncing: syncStatus.running,
      syncMessage: syncStatus.message,
      syncProgress: syncStatus.progress,
      syncTotal: syncStatus.total,
      lastSyncLog: lastLog || null,
      crawlerConfigured: !!(credentials?.email && credentials?.password),
      crawlIntervalMinutes: CRAWL_INTERVAL_MIN,
      excelCrawlPath: resolveExcelPathFromEnv() || null,
      excelCrawlActive,
      excelCrawlKeywords,
      excelCrawlStrategies,
    },
  });
});

app.post('/api/sync/stop', authMiddleware, requireAdmin, (_req, res) => {
  if (!syncStatus.running) {
    return res.json({ ok: true, message: '当前没有进行中的同步' });
  }
  syncAbortRequested = true;
  log('已收到停止同步请求');
  res.json({ ok: true, message: '已发送停止指令，采集将在当前步骤结束后停止' });
});

app.post('/api/sync', authMiddleware, requireAdmin, (req, res) => {
  if (syncStatus.running) return res.json({ ok: false, error: '正在爬取中' });
  if (!credentials?.email || !credentials?.password) {
    return res.json({
      ok: false,
      error: '未配置 seerfar 爬虫账号：请在桌面端「设置」中登录爬虫凭据，或调用 POST /api/crawler/login',
    });
  }
  const platform = req.body?.platform || 'both';
  const source = String(req.body?.source || 'seerfar').toLowerCase();
  runCrawlCycle(platform, source);
  res.json({ ok: true, message: `爬取已启动（source=${source}, platform=${platform}）` });
});

// seerfar 凭据（管理员设置，用于爬虫）
app.post('/api/crawler/login', authMiddleware, requireAdmin, async (req, res) => {
  const { email, password } = req.body;
  try {
    credentials = { email, password };
    fs.writeFileSync(CRED_FILE, JSON.stringify(credentials));
    await loginSeerfar(email, password);
    res.json({ ok: true });
  } catch (err) { res.json({ ok: false, error: err.message }); }
});

app.post('/api/crawler/whitelist', authMiddleware, requireAdmin, (req, res) => {
  const { fileBase64, fileName } = req.body;
  if (!fileBase64) return res.json({ ok: false, error: '缺少 fileBase64 参数' });
  try {
    const buf = Buffer.from(fileBase64, 'base64');
    const dest = path.join(__dirname, 'whitelist.xlsx');
    fs.writeFileSync(dest, buf);
    const plan = getExcelCrawlPlanOrNull();
    res.json({
      ok: true,
      message: plan?.diag || '已保存白名单文件',
      strategies: plan?.strategies?.length || 0,
      goodKeywords: plan?.filter?.categoryKeywords || [],
      badKeywords: plan?.filter?.badCategoryKeywords || [],
    });
  } catch (e) { res.json({ ok: false, error: e.message }); }
});

app.get('/api/crawler/whitelist', authMiddleware, requireAdmin, (_req, res) => {
  const plan = getExcelCrawlPlanOrNull();
  if (!plan) return res.json({ ok: true, data: { active: false, path: null, strategies: 0, keywords: [] } });
  res.json({
    ok: true,
    data: {
      active: true,
      path: plan.filePath,
      diag: plan.diag,
      strategies: plan.strategies.length,
      keywords: plan.filter.categoryKeywords || [],
      badKeywords: plan.filter.badCategoryKeywords || [],
      rowCount: plan.rowCount,
    },
  });
});

app.get('/api/health', (_req, res) => {
  res.json({ ok: true, uptime: process.uptime(), dbTotal: syncStatus.dbTotal });
});

app.delete('/api/products/no-category', authMiddleware, requireAdmin, (_req, res) => {
  const before = db.prepare('SELECT COUNT(*) as cnt FROM hot_products').get().cnt;
  const result = db.prepare(`
    DELETE FROM hot_products
    WHERE (category_cn_path IS NULL OR category_cn_path = '')
      AND (category_en_path IS NULL OR category_en_path = '')
      AND (category_path IS NULL OR category_path = '')
      AND (category_leaf_id IS NULL OR category_leaf_id = '')
  `).run();
  const after = db.prepare('SELECT COUNT(*) as cnt FROM hot_products').get().cnt;
  syncStatus.dbTotal = after;
  log(`[cleanup] 删除无类目商品: ${result.changes} 条 (${before} → ${after})`);
  res.json({ ok: true, data: { deleted: result.changes, before, after } });
});

app.delete('/api/products/batch', authMiddleware, requireAdmin, (req, res) => {
  const { skus, where } = req.body || {};
  const before = db.prepare('SELECT COUNT(*) as cnt FROM hot_products').get().cnt;
  let result;
  if (Array.isArray(skus) && skus.length > 0) {
    const placeholders = skus.map(() => '?').join(',');
    result = db.prepare(`DELETE FROM hot_products WHERE sku IN (${placeholders})`).run(...skus.map(String));
  } else if (where === 'low_sales') {
    const threshold = req.body.threshold || 10;
    result = db.prepare('DELETE FROM hot_products WHERE sales < ?').run(threshold);
  } else if (where === 'no_image') {
    result = db.prepare("DELETE FROM hot_products WHERE image_url IS NULL OR image_url = ''").run();
  } else if (where === 'no_price') {
    result = db.prepare('DELETE FROM hot_products WHERE price IS NULL OR price <= 0').run();
  } else if (where === 'duplicates') {
    result = db.prepare(`DELETE FROM hot_products WHERE rowid NOT IN (
      SELECT MIN(rowid) FROM hot_products GROUP BY title, price
    )`).run();
  } else {
    return res.json({ ok: false, error: '请指定 skus 或 where 条件' });
  }
  const after = db.prepare('SELECT COUNT(*) as cnt FROM hot_products').get().cnt;
  syncStatus.dbTotal = after;
  log(`[cleanup] 批量删除: ${result.changes} 条 (${before} → ${after})`);
  res.json({ ok: true, data: { deleted: result.changes, before, after } });
});

app.get('/api/products/preview-delete', authMiddleware, requireAdmin, (req, res) => {
  const { where, threshold } = req.query;
  let count = 0;
  let samples = [];
  if (where === 'no_category') {
    count = db.prepare("SELECT COUNT(*) as cnt FROM hot_products WHERE (category_cn_path IS NULL OR category_cn_path = '') AND (category_en_path IS NULL OR category_en_path = '') AND (category_path IS NULL OR category_path = '') AND (category_leaf_id IS NULL OR category_leaf_id = '')").get().cnt;
    samples = db.prepare("SELECT sku, title, price, sales FROM hot_products WHERE (category_cn_path IS NULL OR category_cn_path = '') AND (category_en_path IS NULL OR category_en_path = '') AND (category_path IS NULL OR category_path = '') AND (category_leaf_id IS NULL OR category_leaf_id = '') LIMIT 10").all();
  } else if (where === 'low_sales') {
    const t = Number(threshold) || 10;
    count = db.prepare('SELECT COUNT(*) as cnt FROM hot_products WHERE sales < ?').get(t).cnt;
    samples = db.prepare('SELECT sku, title, price, sales FROM hot_products WHERE sales < ? LIMIT 10').all(t);
  } else if (where === 'no_image') {
    count = db.prepare("SELECT COUNT(*) as cnt FROM hot_products WHERE image_url IS NULL OR image_url = ''").get().cnt;
    samples = db.prepare("SELECT sku, title, price, sales FROM hot_products WHERE image_url IS NULL OR image_url = '' LIMIT 10").all();
  } else if (where === 'no_price') {
    count = db.prepare('SELECT COUNT(*) as cnt FROM hot_products WHERE price IS NULL OR price <= 0').get().cnt;
    samples = db.prepare('SELECT sku, title, price, sales FROM hot_products WHERE price IS NULL OR price <= 0 LIMIT 10').all();
  } else if (where === 'duplicates') {
    count = db.prepare("SELECT COUNT(*) as cnt FROM hot_products WHERE rowid NOT IN (SELECT MIN(rowid) FROM hot_products GROUP BY title, price)").get().cnt;
    samples = db.prepare("SELECT sku, title, price, sales FROM hot_products WHERE rowid NOT IN (SELECT MIN(rowid) FROM hot_products GROUP BY title, price) LIMIT 10").all();
  }
  res.json({ ok: true, data: { count, samples } });
});

app.get('/admin', (_req, res) => {
  res.sendFile('admin.html', { root: import.meta.dirname });
});

app.get('/api/diag/categories', authMiddleware, requirePermission('view_data'), (_req, res) => {
  const total = db.prepare('SELECT COUNT(*) as cnt FROM hot_products').get().cnt;
  const withCnPath = db.prepare("SELECT COUNT(*) as cnt FROM hot_products WHERE category_cn_path != ''").get().cnt;
  const withEnPath = db.prepare("SELECT COUNT(*) as cnt FROM hot_products WHERE category_en_path != ''").get().cnt;
  const withPath = db.prepare("SELECT COUNT(*) as cnt FROM hot_products WHERE category_path != ''").get().cnt;
  const withLeafId = db.prepare("SELECT COUNT(*) as cnt FROM hot_products WHERE category_leaf_id != ''").get().cnt;
  const withCatId = db.prepare("SELECT COUNT(*) as cnt FROM hot_products WHERE category_id != ''").get().cnt;
  const samples = db.prepare("SELECT sku, category_id, category_leaf_id, category_path, category_cn_path, category_en_path FROM hot_products WHERE category_cn_path != '' OR category_en_path != '' OR category_path != '' LIMIT 5").all();
  const emptySamples = db.prepare("SELECT sku, title, category_id, category_leaf_id, category_path, category_cn_path, category_en_path FROM hot_products WHERE category_cn_path = '' AND category_en_path = '' AND category_path = '' LIMIT 5").all();
  res.json({
    ok: true,
    data: {
      total, withCnPath, withEnPath, withPath, withLeafId, withCatId,
      fillRate: total > 0 ? `${Math.round((Math.max(withCnPath, withEnPath, withPath) / total) * 100)}%` : '0%',
      samples, emptySamples,
    },
  });
});

function parseDimension(dim) {
  if (!dim) return { length: 0, width: 0, height: 0 };
  let obj = dim;
  if (typeof dim === 'string') {
    const m = dim.match(/(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)/);
    if (m) return { length: Math.round(Number(m[1])) || 0, width: Math.round(Number(m[2])) || 0, height: Math.round(Number(m[3])) || 0 };
    try { obj = JSON.parse(dim); } catch { return { length: 0, width: 0, height: 0 }; }
  }
  if (obj && typeof obj === 'object') {
    return {
      length: Math.round(Number(obj.length || obj.l || 0)) || 0,
      width: Math.round(Number(obj.width || obj.w || 0)) || 0,
      height: Math.round(Number(obj.height || obj.h || 0)) || 0,
    };
  }
  return { length: 0, width: 0, height: 0 };
}

function parseWeightFromDimension(dim) {
  if (!dim) return 0;
  let obj = dim;
  if (typeof dim === 'string') {
    try { obj = JSON.parse(dim); } catch { return 0; }
  }
  if (!obj || typeof obj !== 'object') return 0;
  const candidates = [
    obj.weight,
    obj.weightKg,
    obj.weight_kg,
    obj.weightGram,
    obj.weightGrams,
    obj.weight_g,
    obj.weightBrutto,
  ];
  for (const raw of candidates) {
    const n = Number(raw);
    if (Number.isFinite(n) && n > 0) return n;
  }
  return 0;
}

function mapRow(row) {
  const cnPath = row.category_cn_path || '';
  const enPath = row.category_en_path || '';
  const ruPath = row.category_path || '';
  const anyPath = cnPath || enPath || ruPath;
  const leafName = anyPath ? getLastPathSegment(anyPath) : '';
  const dims = parseDimension(row.dimension);
  const w = Number(row.weight ?? 0) > 0 ? Number(row.weight) : parseWeightFromDimension(row.dimension);
  return {
    sku: row.sku, title: row.title, imageUrl: row.image_url, productUrl: row.product_url, sourcePlatform: row.source_platform || 'wb',
    price: row.price, sales: row.sales, salesRate: row.sales_rate, originSales: row.origin_sales,
    revenue: row.revenue, revenueRate: row.revenue_rate, grossMargin: row.gross_margin,
    reviewRating: row.review_rating, reviewCount: row.review_count,
    brandId: '', brandName: '',
    sellerId: row.seller_id, sellerName: row.seller_name, sellerType: row.seller_type,
    fulfillment: row.fulfillment ? row.fulfillment.split(',').filter(Boolean) : [],
    categoryInfo: {
      fullCategoryId: row.category_id ? row.category_id.split(',') : [],
      leafId: row.category_leaf_id || '',
      leafName,
      titlePath: ruPath,
      cnTitlePath: cnPath,
      enTitlePath: enPath,
    },
    subjectID: row.category_leaf_id ? Number(row.category_leaf_id) || undefined : undefined,
    subjectName: leafName,
    categoryRank: row.category_rank, naturalRank: row.natural_rank, adRank: row.ad_rank, cpm: row.cpm,
    variants: row.variants, volume: row.volume,
    dimension: row.dimension,
    length: dims.length || 0,
    width: dims.width || 0,
    height: dims.height || 0,
    weight: w > 0 ? w : 0,
    upDays: row.up_days, upMonths: row.up_months,
  };
}

function forceTruncateLog(reason) {
  const msg = `[${new Date().toISOString()}] ${reason}\n`;
  try { fs.truncateSync(SYNC_LOG_FILE, 0); fs.writeFileSync(SYNC_LOG_FILE, msg); return; } catch {}
  try { fs.unlinkSync(SYNC_LOG_FILE); fs.writeFileSync(SYNC_LOG_FILE, msg); return; } catch {}
  try { fs.renameSync(SYNC_LOG_FILE, SYNC_LOG_FILE + '.old'); fs.writeFileSync(SYNC_LOG_FILE, msg); } catch {}
}
function rotateSyncLogIfNeeded() {
  try {
    const now = Date.now();
    if (now - lastRotateCheck < 30000) return;
    lastRotateCheck = now;
    if (!fs.existsSync(SYNC_LOG_FILE)) return;
    const size = fs.statSync(SYNC_LOG_FILE).size;
    if (size < SYNC_LOG_MAX_BYTES) return;
    if (size > SYNC_LOG_MAX_BYTES * 50) {
      forceTruncateLog(`日志过大(${Math.round(size/1024/1024)}MB)，已清空重建`);
      return;
    }
    const last = path.join(__dirname, `sync.log.${SYNC_LOG_ROTATE_SLOTS}`);
    if (fs.existsSync(last)) fs.unlinkSync(last);
    for (let i = SYNC_LOG_ROTATE_SLOTS - 1; i >= 1; i--) {
      const from = path.join(__dirname, `sync.log.${i}`);
      const to = path.join(__dirname, `sync.log.${i + 1}`);
      if (fs.existsSync(from)) fs.renameSync(from, to);
    }
    fs.renameSync(SYNC_LOG_FILE, path.join(__dirname, 'sync.log.1'));
  } catch {
    try { forceTruncateLog('轮转异常，强制清空'); } catch {}
  }
}
// 启动时立即检查并清理超大日志
try {
  if (fs.existsSync(SYNC_LOG_FILE)) {
    const _sz = fs.statSync(SYNC_LOG_FILE).size;
    if (_sz > SYNC_LOG_MAX_BYTES) {
      if (!stdoutBroken) try { console.log(`[log-rotate] 启动时发现日志 ${Math.round(_sz/1024/1024)}MB，执行轮转`); } catch { stdoutBroken = true; }
      lastRotateCheck = 0;
      rotateSyncLogIfNeeded();
    }
  }
} catch {}

function log(msg) {
  const line = `[${new Date().toISOString()}] ${msg}`;
  if (!stdoutBroken) {
    try { console.log(line); } catch { stdoutBroken = true; }
  }
  try {
    rotateSyncLogIfNeeded();
    fs.appendFileSync(SYNC_LOG_FILE, line + '\n');
    logErrorCount = 0;
  } catch {
    logErrorCount++;
    if (logErrorCount > 5) {
      try { fs.writeFileSync(SYNC_LOG_FILE, line + '\n'); } catch {}
      logErrorCount = 0;
    }
  }
}

process.stdout?.on?.('error', () => { stdoutBroken = true; });
process.stderr?.on?.('error', () => {});

setLogFunction((msg) => { log(`[crawler] ${msg}`); });

// ─── Seerfar ERP 接口中转（管理员测试 claimProduct 详情等；须自带 Seerfar 登录 Bearer）───
app.post('/api/seerfar-erp-proxy', authMiddleware, requireAdmin, async (req, res) => {
  const { url, method, headers, body } = req.body || {};
  if (!url || !method) return res.json({ ok: false, error: '缺少 url 或 method' });
  const normalizedMethod = String(method).toUpperCase();
  if (!['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].includes(normalizedMethod)) {
    return res.json({ ok: false, error: 'Unsupported proxy method' });
  }
  if (!isAllowedSeerfarErpProxyUrl(url)) {
    return res.json({ ok: false, error: '仅允许代理 https://www.seerfar.cn/erp-web/*' });
  }
  try {
    const fetchHeaders = {};
    for (const [k, v] of Object.entries(headers || {})) {
      if (k.toLowerCase() !== 'content-length' && k.toLowerCase() !== 'host') fetchHeaders[k] = v;
    }
    const fetchBody = body && normalizedMethod !== 'GET' ? (typeof body === 'string' ? body : JSON.stringify(body)) : undefined;
    const fetchOpts = { method: normalizedMethod, headers: fetchHeaders, signal: AbortSignal.timeout(120000) };
    if (fetchBody) fetchOpts.body = fetchBody;
    const r = await fetch(url, fetchOpts);
    const text = await r.text();
    res.json({ ok: true, status: r.status, data: text });
  } catch (err) {
    res.json({ ok: false, error: err.message });
  }
});

// ─── WB API 中转（解决国内客户端无法直连 WB 的问题）───
app.post('/api/wb-proxy', authMiddleware, async (req, res) => {
  const { url, method, headers, body } = req.body;
  if (!url || !method) return res.json({ ok: false, error: '缺少 url 或 method' });
  const normalizedMethod = String(method).toUpperCase();
  if (!['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].includes(normalizedMethod)) {
    return res.json({ ok: false, error: 'Unsupported proxy method' });
  }
  if (!isAllowedWbProxyUrl(url)) {
    return res.json({ ok: false, error: 'Proxy target is not allowed' });
  }
  try {
    const fetchHeaders = {};
    for (const [k, v] of Object.entries(headers || {})) {
      if (k.toLowerCase() !== 'content-length' && k.toLowerCase() !== 'host') fetchHeaders[k] = v;
    }
    const fetchBody = body && normalizedMethod !== 'GET' ? (typeof body === 'string' ? body : JSON.stringify(body)) : undefined;
    const fetchOpts = { method: normalizedMethod, headers: fetchHeaders, signal: AbortSignal.timeout(120000) };
    if (fetchBody) fetchOpts.body = fetchBody;
    const r = await fetch(url, fetchOpts);
    const text = await r.text();
    res.json({ ok: true, status: r.status, data: text });
  } catch (err) {
    res.json({ ok: false, error: err.message });
  }
});

// ─── 启动 ───
async function start() {
  syncStatus.dbTotal = db.prepare('SELECT COUNT(*) as cnt FROM hot_products').get().cnt;
  app.listen(PORT, '0.0.0.0', () => {
    log(`服务启动: http://0.0.0.0:${PORT}`);
    log(`数据库: ${syncStatus.dbTotal} 条商品`);
  });

  if (fs.existsSync(CRED_FILE)) {
    try {
      credentials = JSON.parse(fs.readFileSync(CRED_FILE, 'utf-8'));
      log(`恢复爬虫凭据: ${credentials.email}`);
      await loginSeerfar(credentials.email, credentials.password);
    } catch (e) { log(`恢复登录失败: ${e.message}`); }
  }
  if (credentials && AUTO_CRAWL_ENABLED) { log('启动 24h 不间断爬取...'); continuousCrawl(); }
  else if (credentials && !AUTO_CRAWL_ENABLED) { log('自动轮询已禁用（DISABLE_AUTO_CRAWL=1），仅支持手动触发同步'); }
  else { log('未设置爬虫凭据，等待管理员通过 /api/crawler/login 设置'); }
}

process.on('SIGTERM', async () => { await closeBrowser(); process.exit(0); });
process.on('SIGINT', async () => { await closeBrowser(); process.exit(0); });
let fatalLogging = false;
let fatalCount = 0;
process.on('uncaughtException', (err) => {
  if (err?.code === 'EPIPE' || err?.code === 'ERR_STREAM_DESTROYED') {
    stdoutBroken = true;
    return;
  }
  if (fatalLogging || fatalCount > 10) return;
  fatalLogging = true;
  fatalCount++;
  try {
    const line = `[${new Date().toISOString()}] [FATAL] 未捕获异常: ${err.message}\n`;
    fs.appendFileSync(SYNC_LOG_FILE, line);
  } catch {}
  fatalLogging = false;
});
process.on('unhandledRejection', (reason) => {
  if (fatalLogging || fatalCount > 10) return;
  fatalLogging = true;
  fatalCount++;
  try {
    const line = `[${new Date().toISOString()}] [FATAL] 未处理的 Promise 拒绝: ${reason}\n`;
    fs.appendFileSync(SYNC_LOG_FILE, line);
  } catch {}
  fatalLogging = false;
});
start().catch(e => { log(`启动失败: ${e.message}`); process.exit(1); });
