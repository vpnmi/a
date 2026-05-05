SELECT id, name, `group`, status, LEFT(`key`, 30) AS k FROM tokens WHERE `key` LIKE 'sk-f8cWs4%' OR name LIKE '%master%' LIMIT 5;
SELECT `group`, COUNT(*) AS n FROM tokens GROUP BY `group`;
SHOW TABLES;
