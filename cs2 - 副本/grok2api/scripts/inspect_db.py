import sqlite3, json, sys

db = '/app/data/accounts.db'
conn = sqlite3.connect(db)

tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
print('TABLES:', tables)

for tbl in tables:
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({tbl})")]
    print(f'\n=== {tbl} ({len(cols)} cols) ===')
    print('COLS:', cols)
    rows = conn.execute(f"SELECT * FROM {tbl} LIMIT 3").fetchall()
    for i, row in enumerate(rows):
        print(f'  ROW {i}:')
        for c, v in zip(cols, row):
            sv = repr(v)
            if len(sv) > 120:
                sv = sv[:60] + ' ... ' + sv[-60:]
            print(f'    {c}: {sv}')

conn.close()
