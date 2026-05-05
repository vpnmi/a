UPDATE model_pricing SET enabled=0 WHERE model_code IN ('gemini-2.5-pro','gemini-3-pro-preview','gemini-3.1-pro-preview');
SELECT model_code, display_name, enabled FROM model_pricing WHERE platform_code='gemini';
