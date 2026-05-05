SELECT id, user_id, name, `group`, status, LEFT(`key`, 50) AS k, expired_time FROM tokens;

-- 看 user 是不是有 group 字段 (新 newapi 用户级 group)
SELECT id, username, `group` FROM users WHERE `group` IS NOT NULL LIMIT 10;
