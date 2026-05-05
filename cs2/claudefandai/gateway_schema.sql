-- ============================================================
-- Gateway 配额/计费系统 数据库 schema
-- 目标库: chat
-- MySQL: 8.0+ / 9.0+
-- 编码:  utf8mb4
-- ============================================================

USE chat;

SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 0;

-- 已存在则清空（首次部署也安全）
DROP TABLE IF EXISTS balance_transactions;
DROP TABLE IF EXISTS usage_log;
DROP TABLE IF EXISTS activation_codes;
DROP TABLE IF EXISTS user_platform_balance;
DROP TABLE IF EXISTS user_profiles;
DROP TABLE IF EXISTS model_pricing;
DROP TABLE IF EXISTS admin_users;
DROP TABLE IF EXISTS system_config;
DROP TABLE IF EXISTS platforms;

-- ============================================================
-- 1. 平台元定义 (admin 后台可改)
-- ============================================================
CREATE TABLE platforms (
    code                  VARCHAR(32)   NOT NULL,
    display_name          VARCHAR(64)   NOT NULL,
    monthly_price_cents   INT           NOT NULL          COMMENT '月价(分)，仅用于显示',
    daily_cost_cents      INT           NOT NULL          COMMENT '日扣费(分)',
    daily_image_limit     INT           DEFAULT 0         COMMENT '平台共享池: 日图片次数上限',
    daily_video_limit     INT           DEFAULT 0         COMMENT '平台共享池: 日视频次数上限',
    overage_text_cents    INT           NULL              COMMENT '套餐外文字单价(分)，NULL=不开放超额',
    overage_image_cents   INT           NULL,
    overage_video_cents   INT           NULL,
    enabled               TINYINT(1)    DEFAULT 1,
    sort_order            INT           DEFAULT 0,
    created_at            TIMESTAMP     DEFAULT CURRENT_TIMESTAMP,
    updated_at            TIMESTAMP     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='上游平台定义';

-- ============================================================
-- 2. 模型 → 平台 映射 (admin 可加新模型)
-- ============================================================
CREATE TABLE model_pricing (
    model_code        VARCHAR(128)  NOT NULL,
    platform_code     VARCHAR(32)   NULL              COMMENT 'NULL=未分类(同步进来还没指定平台)',
    type              ENUM('text','image','video','audio') NOT NULL DEFAULT 'text',
    display_name      VARCHAR(128)  NULL,
    daily_text_limit  INT           NULL              COMMENT '该 text 模型每日上限, NULL=不限. image/video 模型用平台共享池, 此列忽略.',
    enabled           TINYINT(1)    DEFAULT 0         COMMENT '默认 0 — 同步进来需 admin 指定平台/类型再启用',
    sort_order        INT           DEFAULT 0,
    created_at        TIMESTAMP     DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMP     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (model_code),
    KEY idx_platform (platform_code, enabled),
    CONSTRAINT fk_model_platform FOREIGN KEY (platform_code) REFERENCES platforms(code) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模型→平台映射';

-- ============================================================
-- 3. 用户每平台独立余额（核心表）
-- ============================================================
CREATE TABLE user_platform_balance (
    user_id                  VARCHAR(64)  NOT NULL,
    platform                 VARCHAR(32)  NOT NULL,
    balance_cents            INT          DEFAULT 0       COMMENT '当前余额(分)',
    last_daily_charge_date   DATE         NULL            COMMENT '上次扣日费日期',
    total_recharged_cents    INT          DEFAULT 0,
    total_spent_cents        INT          DEFAULT 0,
    updated_at               TIMESTAMP    DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, platform),
    KEY idx_platform_balance (platform, balance_cents),
    KEY idx_charge_date (last_daily_charge_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户每平台余额';

-- ============================================================
-- 4. 激活码 (生成时绑定平台 + 金额)
-- ============================================================
CREATE TABLE activation_codes (
    code              VARCHAR(64)   NOT NULL,
    platform          VARCHAR(32)   NULL          COMMENT 'NULL=通用码(用户兑换时自选平台), 否则=绑定平台',
    amount_cents      INT           NOT NULL,
    status            ENUM('unused','used','revoked') DEFAULT 'unused',
    used_by_user_id   VARCHAR(64)   NULL,
    used_at           TIMESTAMP     NULL,
    batch_id          VARCHAR(64)   NULL          COMMENT '批次号',
    batch_note        VARCHAR(255)  NULL          COMMENT '备注: 淘宝订单 / 爱发电等',
    generated_at      TIMESTAMP     DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code),
    KEY idx_platform_status (platform, status),
    KEY idx_used_by_user (used_by_user_id),
    KEY idx_batch (batch_id),
    CONSTRAINT fk_code_platform FOREIGN KEY (platform) REFERENCES platforms(code) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='激活码';

-- ============================================================
-- 5. 调用日志
-- ============================================================
CREATE TABLE usage_log (
    id              BIGINT          NOT NULL AUTO_INCREMENT,
    user_id         VARCHAR(64)     NOT NULL,
    date            DATE            NOT NULL,
    platform        VARCHAR(32)     NOT NULL,
    type            ENUM('text','image','video','audio') NOT NULL,
    model_code      VARCHAR(128)    NULL,
    cost_cents      INT             DEFAULT 0       COMMENT '0=套餐内, >0=超额扣',
    status          ENUM('success','failed','refunded') DEFAULT 'success',
    request_id      VARCHAR(64)     NULL,
    created_at      TIMESTAMP       DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_user_date_platform (user_id, date, platform),
    KEY idx_user_date_type (user_id, date, type),
    KEY idx_date_platform (date, platform)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='调用日志';

-- ============================================================
-- 6. 余额流水（审计）
-- ============================================================
CREATE TABLE balance_transactions (
    id                    BIGINT        NOT NULL AUTO_INCREMENT,
    user_id               VARCHAR(64)   NOT NULL,
    platform              VARCHAR(32)   NOT NULL,
    amount_cents          INT           NOT NULL          COMMENT '+充值/-消费',
    type                  ENUM('redeem','daily_charge','overage','refund','admin_adjust') NOT NULL,
    related_code          VARCHAR(64)   NULL,
    related_log_id        BIGINT        NULL,
    balance_after_cents   INT           NOT NULL,
    note                  VARCHAR(255)  NULL,
    created_at            TIMESTAMP     DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_user_platform_time (user_id, platform, created_at),
    KEY idx_type_time (type, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='余额流水';

-- ============================================================
-- 7. 管理员账户
-- ============================================================
CREATE TABLE admin_users (
    id              INT             NOT NULL AUTO_INCREMENT,
    username        VARCHAR(32)     NOT NULL,
    password_hash   VARCHAR(128)    NOT NULL          COMMENT 'bcrypt',
    role            ENUM('superadmin','support','readonly') DEFAULT 'readonly',
    api_token       VARCHAR(64)     NOT NULL,
    last_login_at   TIMESTAMP       NULL,
    created_at      TIMESTAMP       DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_username (username),
    UNIQUE KEY uk_api_token (api_token)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='管理员';

-- ============================================================
-- 8. 系统配置 (key/value)
-- ============================================================
CREATE TABLE system_config (
    config_key      VARCHAR(64)     NOT NULL,
    config_value    TEXT            NULL,
    updated_at      TIMESTAMP       DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (config_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='系统配置';

-- ============================================================
-- 9. 用户画像 (从 OpenWebUI header 缓存的 user_id ↔ email 映射)
-- ============================================================
CREATE TABLE user_profiles (
    user_id       VARCHAR(64)   NOT NULL,
    email         VARCHAR(255)  NULL,
    last_seen_at  TIMESTAMP     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    created_at    TIMESTAMP     DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id),
    KEY idx_email (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户画像缓存';

-- ============================================================
-- 初始数据：4 个平台（admin 后台后续可改）
-- ============================================================
INSERT INTO platforms (code, display_name, monthly_price_cents, daily_cost_cents, daily_image_limit, daily_video_limit, overage_text_cents, overage_image_cents, overage_video_cents, sort_order) VALUES
    ('grok',   'Grok',   1000,  33, 5, 1, NULL,  50, 500, 1),
    ('gemini', 'Gemini', 1900,  63, 5, 0, NULL,  50, NULL, 2),
    ('claude', 'Claude', 3000, 100, 0, 0, NULL, NULL, NULL, 3),
    ('openai', 'OpenAI', 3000, 100, 5, 0, NULL,  50, NULL, 4);

-- ============================================================
-- 初始数据：模型映射（基于 grok2api 实测，其他平台先空着）
-- text 模型 daily_text_limit NULL = 不限. image/video 模型 limit 列忽略 (走平台共享池).
-- ============================================================
INSERT INTO model_pricing (model_code, platform_code, type, display_name, daily_text_limit, enabled) VALUES
    ('grok-4.20-0309',                      'grok', 'text',  'Grok 4.20 标准',       100, 1),
    ('grok-4.20-0309-reasoning',            'grok', 'text',  'Grok 4.20 推理',        50, 1),
    ('grok-4.20-0309-reasoning-super',      'grok', 'text',  'Grok 4.20 推理增强',    30, 1),
    ('grok-4.20-0309-super',                'grok', 'text',  'Grok 4.20 增强',        50, 1),
    ('grok-4.20-0309-non-reasoning',        'grok', 'text',  'Grok 4.20 非推理',     100, 1),
    ('grok-4.20-0309-non-reasoning-super',  'grok', 'text',  'Grok 4.20 非推理增强',  50, 1),
    ('grok-4.20-auto',                      'grok', 'text',  'Grok 4.20 自动',       100, 1),
    ('grok-4.20-expert',                    'grok', 'text',  'Grok 4.20 专家',        20, 1),
    ('grok-4.20-fast',                      'grok', 'text',  'Grok 4.20 极速',       200, 1),
    ('grok-imagine-image',                  'grok', 'image', 'Grok 画图',            NULL, 1),
    ('grok-imagine-image-pro',              'grok', 'image', 'Grok 画图高级',        NULL, 1),
    ('grok-imagine-image-edit',             'grok', 'image', 'Grok 图片编辑',        NULL, 1),
    ('grok-imagine-image-lite',             'grok', 'image', 'Grok 画图简版',        NULL, 1),
    ('grok-imagine-video',                  'grok', 'video', 'Grok 视频',            NULL, 1);

-- ============================================================
-- 初始数据：系统配置
-- ============================================================
INSERT INTO system_config (config_key, config_value) VALUES
    ('charge_timezone',          'Asia/Shanghai'),
    ('low_balance_alert_days',   '3'),
    ('newapi_master_key',        ''),
    ('newapi_base_url',          'http://aizh-newapi:3000'),
    ('openwebui_user_id_header', 'X-OpenWebUI-User-Id'),
    ('openwebui_email_header',   'X-OpenWebUI-User-Email');

SET FOREIGN_KEY_CHECKS = 1;

-- ============================================================
-- 验证：应该输出 8 张表
-- ============================================================
SHOW TABLES;
SELECT 'OK schema initialized.' AS status;
