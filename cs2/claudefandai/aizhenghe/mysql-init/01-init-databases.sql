-- 初始化 MySQL 数据库 & 用户
CREATE DATABASE IF NOT EXISTS `newapi` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE DATABASE IF NOT EXISTS `chatnio` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE USER IF NOT EXISTS 'newapi'@'%' IDENTIFIED WITH mysql_native_password BY 'c5f7a9fa01a5c8435d0a6e6d';
CREATE USER IF NOT EXISTS 'chatnio'@'%' IDENTIFIED WITH mysql_native_password BY '6dd1f27b3f1fc1c57ad9b3d3';

GRANT ALL PRIVILEGES ON `newapi`.* TO 'newapi'@'%';
GRANT ALL PRIVILEGES ON `chatnio`.* TO 'chatnio'@'%';

FLUSH PRIVILEGES;
