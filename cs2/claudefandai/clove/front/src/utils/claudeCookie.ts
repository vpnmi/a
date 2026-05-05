/**
 * 从浏览器复制的整段 Cookie 中提取 Clove 常用键（与本地 extract_claude_cookie.py 白名单一致）。
 */

const KEEP_KEYS_ORDER = [
    'sessionKey',
    'sessionKeyLC',
    'routingHint',
    'anthropic-device-id',
    'lastActiveOrg',
    '__ssid',
    'CH-prefers-color-scheme',
    'activitySessionId',
    'g_state',
    'cf_clearance',
    '__cf_bm',
    '_cfuvid',
] as const

function parseCookieString(raw: string): Array<[string, string]> {
    const normalized = raw
        .trim()
        .replace(/\r\n/g, '\n')
        .split(/\n/)
        .join(' ')
    const pairs: Array<[string, string]> = []
    for (const segment of normalized.split(';')) {
        const s = segment.trim()
        if (!s.includes('=')) continue
        const eq = s.indexOf('=')
        const name = s.slice(0, eq).trim()
        const value = s.slice(eq + 1).trim()
        pairs.push([name, value])
    }
    return pairs
}

export function extractUsefulCookieParts(raw: string): string {
    const pairs = parseCookieString(raw)
    const map = new Map<string, string>()
    for (const [k, v] of pairs) {
        map.set(k, v)
    }

    const parts: string[] = []
    for (const key of KEEP_KEYS_ORDER) {
        if (map.has(key)) {
            parts.push(`${key}=${map.get(key)!}`)
        }
    }

    if (parts.length === 0 && map.has('sessionKey')) {
        return `sessionKey=${map.get('sessionKey')!}`
    }

    return parts.join('; ')
}

/** 是否包含可用的 sessionKey（sid01 / sid02 等） */
export function cookieHasValidSessionKey(cookieLine: string): boolean {
    const m = cookieLine.match(/sessionKey=(sk-ant-sid\d+-[^;]*)/)
    return m !== null && (m[1]?.length ?? 0) > 20
}

/**
 * 提交前统一处理：支持整段浏览器 Cookie、仅 token、或已是精简格式。
 */
export function validateAndProcessCookie(cookieValue: string): { isValid: boolean; processedValue: string } {
    let processedValue = cookieValue.trim()

    if (!processedValue) {
        return { isValid: false, processedValue: '' }
    }

    // 用户只贴了裸 token
    if (/^sk-ant-sid\d+-/.test(processedValue) && !processedValue.includes('=')) {
        processedValue = `sessionKey=${processedValue}`
    }

    // 整段或多键：抽取白名单字段
    const looksLikeBrowserDump =
        processedValue.includes(';') ||
        /\bajs_anonymous_id=/.test(processedValue) ||
        /\bcf_clearance=/.test(processedValue) ||
        /\bsessionKey=/.test(processedValue)

    if (looksLikeBrowserDump || processedValue.includes('sessionKey=')) {
        const extracted = extractUsefulCookieParts(processedValue)
        if (extracted) {
            processedValue = extracted
        }
    }

    const isValid = cookieHasValidSessionKey(processedValue)

    return { isValid, processedValue }
}
