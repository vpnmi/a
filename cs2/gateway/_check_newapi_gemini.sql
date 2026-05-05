SELECT id, name, type, status, base_url, LEFT(models, 100) AS models, `group` FROM channels WHERE models LIKE '%gemini-2.5-pro%' OR models LIKE '%gemini-2.5-flash%';

SELECT `group`, model, channel_id, enabled FROM abilities WHERE model IN ('gemini-2.5-pro','gemini-2.5-flash','gemini-2.0-flash') ORDER BY model;
