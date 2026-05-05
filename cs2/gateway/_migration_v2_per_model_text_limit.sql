-- ============================================================
-- Migration v2: 文本日限额从平台级下沉到模型级
-- 运行库: chat
-- 执行: MYSQL_PWD=cahttejiaapi mysql -uchat chat < _migration_v2_per_model_text_limit.sql
-- 幂等: 用 IF NOT EXISTS / IF EXISTS 兜底, 重复执行安全
-- ============================================================

USE chat;

-- 1. model_pricing 加 daily_text_limit / sort_order / updated_at 列
SET @sql := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
   WHERE TABLE_SCHEMA = 'chat' AND TABLE_NAME = 'model_pricing' AND COLUMN_NAME = 'daily_text_limit') = 0,
  'ALTER TABLE model_pricing ADD COLUMN daily_text_limit INT NULL COMMENT ''该 text 模型每日上限, NULL=不限. image/video 模型用平台共享池, 此列忽略.'' AFTER display_name',
  'SELECT ''daily_text_limit already exists'' AS info'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
   WHERE TABLE_SCHEMA = 'chat' AND TABLE_NAME = 'model_pricing' AND COLUMN_NAME = 'sort_order') = 0,
  'ALTER TABLE model_pricing ADD COLUMN sort_order INT DEFAULT 0 AFTER enabled',
  'SELECT ''sort_order already exists'' AS info'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
   WHERE TABLE_SCHEMA = 'chat' AND TABLE_NAME = 'model_pricing' AND COLUMN_NAME = 'updated_at') = 0,
  'ALTER TABLE model_pricing ADD COLUMN updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP',
  'SELECT ''updated_at already exists'' AS info'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 2. 把 platforms.daily_text_limit 复制到该平台所有 text 模型 (只在第一次跑)
--    只复制 daily_text_limit IS NULL 的 text 模型 (避免覆盖人工已设的值)
UPDATE model_pricing mp
JOIN platforms p ON p.code = mp.platform_code
SET mp.daily_text_limit = p.daily_text_limit
WHERE mp.type = 'text'
  AND mp.daily_text_limit IS NULL
  AND p.daily_text_limit IS NOT NULL;

-- 3. platform_code 改 nullable + FK ON DELETE SET NULL (允许"未分类"模型存在)
SET FOREIGN_KEY_CHECKS = 0;

-- 删旧 FK
SET @fk_name := (SELECT CONSTRAINT_NAME FROM information_schema.KEY_COLUMN_USAGE
                 WHERE TABLE_SCHEMA = 'chat' AND TABLE_NAME = 'model_pricing'
                   AND COLUMN_NAME = 'platform_code' AND REFERENCED_TABLE_NAME = 'platforms'
                 LIMIT 1);
SET @sql := IF(@fk_name IS NOT NULL, CONCAT('ALTER TABLE model_pricing DROP FOREIGN KEY ', @fk_name), 'SELECT ''no fk'' AS info');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

ALTER TABLE model_pricing MODIFY platform_code VARCHAR(32) NULL;
ALTER TABLE model_pricing
  ADD CONSTRAINT fk_model_platform FOREIGN KEY (platform_code) REFERENCES platforms(code) ON DELETE SET NULL;

SET FOREIGN_KEY_CHECKS = 1;

-- 4. 删 platforms.daily_text_limit (旧字段)
SET @sql := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
   WHERE TABLE_SCHEMA = 'chat' AND TABLE_NAME = 'platforms' AND COLUMN_NAME = 'daily_text_limit') = 1,
  'ALTER TABLE platforms DROP COLUMN daily_text_limit',
  'SELECT ''daily_text_limit already dropped'' AS info'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 验证
SELECT 'platforms columns:' AS step;
SHOW COLUMNS FROM platforms LIKE 'daily_%';

SELECT 'model_pricing columns:' AS step;
SHOW COLUMNS FROM model_pricing;

SELECT 'sample text models with limits:' AS step;
SELECT model_code, platform_code, type, daily_text_limit, enabled
FROM model_pricing WHERE type = 'text' LIMIT 10;

SELECT 'OK migration v2 done.' AS status;
