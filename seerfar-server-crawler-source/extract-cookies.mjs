import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import crypto from 'crypto';
import { execSync } from 'child_process';
import initSqlJs from 'sql.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const CHROME_USER_DATA = 'C:\\Users\\Administrator\\AppData\\Local\\Google\\Chrome\\User Data';
const COOKIE_DB = path.join(CHROME_USER_DATA, 'Default', 'Network', 'Cookies');
const LOCAL_STATE = path.join(CHROME_USER_DATA, 'Local State');
const OUT_FILE = path.join(__dirname, 'yemei-cookies.json');

function getMasterKey() {
  const localState = JSON.parse(fs.readFileSync(LOCAL_STATE, 'utf8'));
  const encKeyB64 = localState.os_crypt.encrypted_key;
  const encKeyBytes = Buffer.from(encKeyB64, 'base64');
  const dpapiBlob = encKeyBytes.slice(5); // strip "DPAPI" prefix

  const b64Blob = dpapiBlob.toString('base64');
  const ps = `Add-Type -AssemblyName System.Security; $e = [Convert]::FromBase64String('${b64Blob}'); $d = [System.Security.Cryptography.ProtectedData]::Unprotect($e, $null, [System.Security.Cryptography.DataProtectionScope]::CurrentUser); [Convert]::ToBase64String($d)`;
  const result = execSync(`powershell -NoProfile -Command "${ps}"`, { encoding: 'utf8' }).trim();
  return Buffer.from(result, 'base64');
}

function decryptCookieValue(encBytes, masterKey) {
  if (!encBytes || encBytes.length < 16) return '';
  const version = encBytes.slice(0, 3).toString('utf8');
  if (version !== 'v10' && version !== 'v20') return '';

  const nonce = encBytes.slice(3, 15);
  const ciphertextWithTag = encBytes.slice(15);
  const tag = ciphertextWithTag.slice(ciphertextWithTag.length - 16);
  const ciphertext = ciphertextWithTag.slice(0, ciphertextWithTag.length - 16);

  const decipher = crypto.createDecipheriv('aes-256-gcm', masterKey, nonce);
  decipher.setAuthTag(tag);
  return Buffer.concat([decipher.update(ciphertext), decipher.final()]).toString('utf8');
}

async function main() {
  console.log('[1] Getting master key...');
  const masterKey = getMasterKey();
  console.log(`    Key: ${masterKey.length} bytes`);

  console.log('[2] Copying and reading cookie DB...');
  const tmpDb = path.join(__dirname, '_tmp_cookies.db');
  fs.copyFileSync(COOKIE_DB, tmpDb);

  const SQL = await initSqlJs();
  const dbBuf = fs.readFileSync(tmpDb);
  const db = new SQL.Database(dbBuf);

  const rows = db.exec(`
    SELECT host_key, name, path, encrypted_value, expires_utc, is_secure, is_httponly, samesite
    FROM cookies
    WHERE host_key LIKE '%yemeidata%'
  `);

  db.close();
  fs.unlinkSync(tmpDb);

  if (!rows.length || !rows[0].values.length) {
    console.log('[!] No yemeidata cookies found.');
    return;
  }

  console.log(`[3] Found ${rows[0].values.length} cookies, decrypting...`);
  const cookies = [];
  for (const row of rows[0].values) {
    const [hostKey, name, cookiePath, encValue, expiresUtc, isSecure, isHttpOnly, sameSite] = row;
    const encBytes = encValue instanceof Uint8Array ? Buffer.from(encValue) : Buffer.from(encValue || '');
    let value = '';
    try {
      value = decryptCookieValue(encBytes, masterKey);
    } catch (e) {
      console.warn(`    Failed: ${name}: ${e.message}`);
    }

    console.log(`  ${name} = ${value.substring(0, 80)}${value.length > 80 ? '...' : ''}`);
    cookies.push({
      name,
      value,
      domain: hostKey,
      path: cookiePath,
      secure: !!isSecure,
      httpOnly: !!isHttpOnly,
      sameSite: sameSite === 0 ? 'None' : sameSite === 1 ? 'Lax' : 'Strict',
      expires: expiresUtc > 0 ? (expiresUtc / 1000000 - 11644473600) : -1,
    });
  }

  fs.writeFileSync(OUT_FILE, JSON.stringify(cookies, null, 2), 'utf8');
  console.log(`\n[4] Wrote ${cookies.length} cookies to ${OUT_FILE}`);
}

main().catch(e => { console.error('FATAL:', e.message); process.exit(1); });
