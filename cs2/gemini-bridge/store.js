// 共享 JSON 存储 — 让 admin.js / monitor.js / bridge.js 都能读写同一份 bridge-admin.json
//
// 结构:
//   {
//     "accounts": {<profile_id>: {platform, email, password, totp_secret, notes, status, ...}},
//     "sessions": {<token>: {createdAt, expiresAt}},
//     "profile_status": {<profile_id>: {broken, cooldown_until, consecutive_failures, ...}}
//   }

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const STORE_PATH = path.join(__dirname, 'bridge-admin.json');

let _store = null;

function _load() {
  if (!fs.existsSync(STORE_PATH)) {
    return { accounts: {}, sessions: {}, profile_status: {}, api_keys: [] };
  }
  try {
    const j = JSON.parse(fs.readFileSync(STORE_PATH, 'utf8'));
    if (!j.accounts) j.accounts = {};
    if (!j.sessions) j.sessions = {};
    if (!j.profile_status) j.profile_status = {};
    if (!Array.isArray(j.api_keys)) j.api_keys = [];
    return j;
  } catch (e) {
    console.error('[store] parse failed, fresh:', e.message);
    return { accounts: {}, sessions: {}, profile_status: {}, api_keys: [] };
  }
}

export function getStore() {
  if (!_store) _store = _load();
  return _store;
}

let _saveTimer = null;
export function saveStore() {
  if (!_store) return;
  // debounce: 100ms 内多次 save 合并写一次, 减少磁盘 IO
  if (_saveTimer) return;
  _saveTimer = setTimeout(() => {
    _saveTimer = null;
    try {
      const tmp = STORE_PATH + '.tmp';
      fs.writeFileSync(tmp, JSON.stringify(_store, null, 2), 'utf8');
      fs.renameSync(tmp, STORE_PATH);
    } catch (e) {
      console.error('[store] save failed:', e.message);
    }
  }, 100);
}

export function flushStore() {
  if (_saveTimer) { clearTimeout(_saveTimer); _saveTimer = null; }
  if (!_store) return;
  const tmp = STORE_PATH + '.tmp';
  fs.writeFileSync(tmp, JSON.stringify(_store, null, 2), 'utf8');
  fs.renameSync(tmp, STORE_PATH);
}

export function getAccount(profile_id) { return getStore().accounts[profile_id] || null; }
