import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { execSync } from 'child_process';
import initSqlJs from 'sql.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const CHROME_USER_DATA = 'C:\\Users\\Administrator\\AppData\\Local\\Google\\Chrome\\User Data';
const COOKIE_DB = path.join(CHROME_USER_DATA, 'Default', 'Network', 'Cookies');
const LOCAL_STATE = path.join(CHROME_USER_DATA, 'Local State');

async function main() {
  // Check Local State encryption key details
  const localState = JSON.parse(fs.readFileSync(LOCAL_STATE, 'utf8'));
  const encKeyB64 = localState.os_crypt.encrypted_key;
  const encKeyBytes = Buffer.from(encKeyB64, 'base64');
  console.log('Encrypted key prefix:', encKeyBytes.slice(0, 10).toString('utf8'));
  console.log('Encrypted key total length:', encKeyBytes.length);

  // Check if there's app_bound_encrypted_key
  if (localState.os_crypt.app_bound_encrypted_key) {
    console.log('App-bound key exists! Length:', Buffer.from(localState.os_crypt.app_bound_encrypted_key, 'base64').length);
  }
  
  console.log('os_crypt keys:', Object.keys(localState.os_crypt));

  // Decrypt master key
  const dpapiBlob = encKeyBytes.slice(5);
  const b64Blob = dpapiBlob.toString('base64');
  const ps = `Add-Type -AssemblyName System.Security; $e = [Convert]::FromBase64String('${b64Blob}'); $d = [System.Security.Cryptography.ProtectedData]::Unprotect($e, $null, [System.Security.Cryptography.DataProtectionScope]::CurrentUser); [Convert]::ToBase64String($d)`;
  const masterKeyB64 = execSync(`powershell -NoProfile -Command "${ps}"`, { encoding: 'utf8' }).trim();
  const masterKey = Buffer.from(masterKeyB64, 'base64');
  console.log('Master key length:', masterKey.length);

  // Read cookies
  const tmpDb = path.join(__dirname, '_tmp_cookies.db');
  fs.copyFileSync(COOKIE_DB, tmpDb);
  const SQL = await initSqlJs();
  const db = new SQL.Database(fs.readFileSync(tmpDb));

  const rows = db.exec(`
    SELECT name, hex(encrypted_value), length(encrypted_value)
    FROM cookies
    WHERE host_key LIKE '%yemeidata%'
    LIMIT 5
  `);

  db.close();
  fs.unlinkSync(tmpDb);

  if (!rows.length) { console.log('No cookies'); return; }
  
  for (const row of rows[0].values) {
    const [name, hexVal, len] = row;
    const firstBytes = hexVal.substring(0, 20);
    const versionHex = hexVal.substring(0, 6);
    const versionStr = Buffer.from(versionHex, 'hex').toString('utf8');
    console.log(`\n${name}: len=${len}, version=${versionStr}, hex prefix=${firstBytes}`);
  }
}

main().catch(e => { console.error('FATAL:', e.message); process.exit(1); });
