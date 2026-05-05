import pymysql, json

conn = pymysql.connect(host='81.68.81.201', port=3306, user='aiapi', password='aiapi',
                      database='aiapi', charset='utf8mb4')
cur = conn.cursor(pymysql.cursors.DictCursor)

cur.execute(
    "SELECT id,name,`group`,`key` FROM tokens WHERE `key` IN (%s,%s)",
    ("94_bXjTtyM3Db5uEbQjsiOabbECQOj8iGrCxzHO7Dsg", "sk-94_bXjTtyM3Db5uEbQjsiOabbECQOj8iGrCxzHO7Dsg"),
)
rows = cur.fetchall()
print("MATCH COUNT", len(rows))
for row in rows:
    print(json.dumps(row, ensure_ascii=False, default=str))

conn.close()
