-- ============================================================
-- 给 platforms 表加直连上游字段 (绕 newapi 用)
-- 适用: 上游不在 newapi 同内网 (如 bridge 在中国家用机 + cloudflared)
-- 留空 = 走 newapi (默认行为, 保留多渠道 failover)
-- ============================================================
USE chat;

ALTER TABLE platforms
  ADD COLUMN upstream_url VARCHAR(255) NULL COMMENT '直连上游 Base URL (绕 newapi). NULL = 走 newapi' AFTER sort_order,
  ADD COLUMN upstream_key VARCHAR(255) NULL COMMENT '直连上游 Bearer key' AFTER upstream_url;

-- 示范: 给 gemini 平台配 bridge 直连 (取消注释 + 填实际 sk-bridge key 后执行)
-- UPDATE platforms
--   SET upstream_url = 'https://gemini-bridge.tejiaapi.com/v1',
--       upstream_key = 'sk-bridge-9ee72e20a4909eb1ec99c0f8dc8cabdbe0a63ffadc17dae738cd26032d82e770'
--   WHERE code = 'gemini';

-- 验证
SELECT code, display_name, upstream_url, upstream_key IS NOT NULL AS upstream_key_set FROM platforms;
