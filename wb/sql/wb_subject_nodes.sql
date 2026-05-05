-- WB 类目树（由 wb_subject_catalog.json 导入）
-- 与项目里 wb_config.json 的 db 使用同一数据库即可

CREATE TABLE IF NOT EXISTS `wb_subject_nodes` (
  `id` int NOT NULL COMMENT 'WB subjectId',
  `parent_id` int DEFAULT NULL COMMENT '父类目 id（根级文件夹可能不在本表）',
  `name_ru` varchar(1024) DEFAULT NULL,
  `name_zh` varchar(512) DEFAULT NULL,
  `parent_name_ru` varchar(1024) DEFAULT NULL,
  `parent_name_zh` varchar(512) DEFAULT NULL,
  `updated_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_parent_id` (`parent_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='WB 类目节点（来自 object/all + 中文 enrich）';
