INSERT IGNORE INTO model_pricing (model_code, platform_code, type, display_name, enabled) VALUES
('gemini-2.5-pro',          'gemini', 'text',  'Gemini 2.5 Pro',      1),
('gemini-2.5-flash',        'gemini', 'text',  'Gemini 2.5 极速',     1),
('gemini-2.0-flash',        'gemini', 'text',  'Gemini 2.0 极速',     1),
('gemini-3-pro-preview',    'gemini', 'text',  'Gemini 3 Pro 预览',   1),
('gemini-3.1-pro-preview',  'gemini', 'text',  'Gemini 3.1 Pro 预览', 1),
('gemini-2.5-flash-image',  'gemini', 'image', 'Gemini 2.5 画图',     1);

SELECT platform_code, COUNT(*) AS n FROM model_pricing WHERE enabled=1 GROUP BY platform_code;
