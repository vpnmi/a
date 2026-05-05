package admin

import (
	"net/url"
	"regexp"
	"strings"
)

// extractCookieValue 从完整 cookie 字符串里提取指定 key 的值
// 支持: "a=1; b=2" 或 JSON 片段里的 "__Secure-1PSID":"xxx"
func extractCookieValue(raw string, key string) string {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return ""
	}
	// 尝试标准 cookie header 格式
	re := regexp.MustCompile(regexp.QuoteMeta(key) + `\s*=\s*([^;\s]+)`)
	if m := re.FindStringSubmatch(raw); len(m) > 1 {
		v := strings.Trim(m[1], `"'`)
		// URL decode (浏览器 cookie 可能被 encode)
		if decoded, err := url.QueryUnescape(v); err == nil {
			return decoded
		}
		return v
	}
	// 尝试 JSON 片段格式 "__Secure-1PSID":"xxx"
	re2 := regexp.MustCompile(`["']` + regexp.QuoteMeta(key) + `["']\s*[:=]\s*["']([^"']+)`)
	if m := re2.FindStringSubmatch(raw); len(m) > 1 {
		return m[1]
	}
	return ""
}
