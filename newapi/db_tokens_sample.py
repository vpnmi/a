import pymysql, json

conn = pymysql.connect(host='81.68.81.201', port=3306, user='aiapi', password='aiapi',
                      database='aiapi', charset='utf8mb4')
cur = conn.cursor(pymysql.cursors.DictCursor)

cur.execute("""
SELECT id, name, `group`, LEFT(`key`,12) AS kprefix, LENGTH(`key`) AS klen,
       STATUS, unlimited_quota FROM tokens ORDER BY id DESC LIMIT 25
""")
for row in cur.fetchall():
    print(json.dumps(row, ensure_ascii=False, default=str))

conn.close()
