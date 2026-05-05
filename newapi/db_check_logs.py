import pymysql, json
from datetime import datetime

conn = pymysql.connect(host='81.68.81.201', port=3306, user='aiapi', password='aiapi',
                      database='aiapi', charset='utf8mb4')
cur = conn.cursor(pymysql.cursors.DictCursor)

print('=== LATEST 15 LOGS ===')
cur.execute("""SELECT id, FROM_UNIXTIME(created_at) AS time, type, model_name,
                      use_time, prompt_tokens, completion_tokens, content
               FROM logs ORDER BY id DESC LIMIT 15""")
for row in cur.fetchall():
    print(json.dumps(row, ensure_ascii=False, default=str))

print('\n=== ERROR LOGS (type=2) ===')
cur.execute("""SELECT id, FROM_UNIXTIME(created_at) AS time, model_name, content
               FROM logs WHERE type=2 ORDER BY id DESC LIMIT 10""")
for row in cur.fetchall():
    print(json.dumps(row, ensure_ascii=False, default=str))

conn.close()
