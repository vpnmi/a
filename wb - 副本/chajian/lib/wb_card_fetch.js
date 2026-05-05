/**
 * 按 nm_id 尝试 basket 主机拉取 ru/card.json（与 Python card_json_candidate_urls 思路一致，精简版）。
 */
const WB_CARD_HEADERS = {
  Accept: "application/json, text/plain, */*",
  "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5",
  Referer: "https://www.wildberries.ru/",
  Origin: "https://www.wildberries.ru",
};

function nmVolPart(n) {
  const nm = typeof n === "number" ? n : parseInt(String(n), 10);
  if (!Number.isFinite(nm) || nm <= 0) return null;
  return { nm, vol: Math.floor(nm / 100000), part: Math.floor(nm / 1000) };
}

function cardPath(nm, vol, part) {
  return `/vol${vol}/part${part}/${nm}/info/ru/card.json`;
}

function basketUrlsForNm(nm) {
  const p = nmVolPart(nm);
  if (!p) return [];
  const path = cardPath(p.nm, p.vol, p.part);
  const vol = p.vol;
  const maxB = 48;
  const estBasket = Math.min(maxB, Math.max(1, Math.floor(vol / 170) + 1));
  const order = [];
  const seen = new Set();
  function add(b) {
    const x = Math.min(maxB, Math.max(1, b));
    if (!seen.has(x)) {
      seen.add(x);
      order.push(x);
    }
  }
  [estBasket, estBasket + 1, estBasket - 1, 1, 2, 3, 4, 5].forEach(add);
  for (let b = 1; b <= maxB; b++) add(b);
  const urls = [];
  for (const b of order) {
    const s = String(b).padStart(2, "0");
    urls.push(`https://basket-${s}.wbcontent.net${path}`);
    urls.push(`https://basket-${s}.wbbasket.ru${path}`);
  }
  return urls;
}

export async function fetchBasketCardJson(nmId) {
  const urls = basketUrlsForNm(nmId);
  let lastStatus = 0;
  for (const url of urls) {
    const r = await fetch(url, { headers: WB_CARD_HEADERS, credentials: "omit" });
    lastStatus = r.status;
    if (r.ok) {
      const j = await r.json();
      if (j && typeof j === "object") return { card: j, url };
    }
  }
  const err = new Error(`card.json 拉取失败 nm=${nmId}（最后 HTTP ${lastStatus}）`);
  err.lastStatus = lastStatus;
  throw err;
}
