DESC vendors;
SELECT * FROM vendors LIMIT 20;
DESC abilities;
SELECT * FROM abilities WHERE model='gemini-2.5-pro';
DESC channels;
SELECT id, name, status, `group`, models, vendor_id, supported_endpoint_types FROM channels WHERE id IN (5,6,8);
