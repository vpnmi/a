import pymysql, json

conn = pymysql.connect(host='81.68.81.201', port=3306, user='aiapi', password='aiapi',
                      database='aiapi', charset='utf8mb4')
cur = conn.cursor(pymysql.cursors.DictCursor)

KEY_SUFFIX = "GrCxzHO7Dsg"  # last few chars to identify without full key

print('=== TOKEN MATCHING ===')
cur.execute("SELECT id, name, `key`, status, remain_quota, unlimited_quota, `group`, model_limits_enabled, model_limits FROM tokens WHERE `key` LIKE %s", (f"%{KEY_SUFFIX}",))
for row in cur.fetchall():
    print(json.dumps(row, ensure_ascii=False, default=str))

print('\n=== CHANNEL cursor-shqbb-claude ===')
cur.execute("SELECT id, name, type, status, base_url, `key`, models, `group`, model_mapping FROM channels WHERE name=%s", ("cursor-shqbb-claude",))
row = cur.fetchone()
if row:
    print(json.dumps(row, ensure_ascii=False, default=str))
else:
    print("NOT FOUND")

print('\n=== ABILITIES for gpt-4o-mini ===')
cur.execute("SELECT * FROM abilities WHERE model=%s", ("gpt-4o-mini",))
for row in cur.fetchall():
    print(json.dumps(row, ensure_ascii=False, default=str))

print('\n=== ABILITIES for claude-sonnet-4-6 ===')
cur.execute("SELECT * FROM abilities WHERE model=%s", ("claude-sonnet-4-6",))
for row in cur.fetchall():
    print(json.dumps(row, ensure_ascii=False, default=str))

print('\n=== ALL CHANNEL GROUPS ===')
cur.execute("SELECT DISTINCT `group` FROM channels WHERE status=1")
for row in cur.fetchall():
    print(row['group'])

conn.close()
