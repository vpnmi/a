import sqlite3, base64, json

conn = sqlite3.connect('/app/data/accounts.db')
row = conn.execute("SELECT token FROM accounts WHERE deleted_at IS NULL LIMIT 1").fetchone()
conn.close()

if not row:
    print("No active token found")
    exit(1)

raw = row[0]
print("RAW token first 80 chars:", repr(raw[:80]))

# extract sso=
for part in raw.split(";"):
    p = part.strip()
    if p.lower().startswith("sso=") and not p.lower().startswith("sso-rw="):
        jwt_tok = p.split("=", 1)[1].strip()
        break
else:
    jwt_tok = raw

print("JWT token first 80 chars:", repr(jwt_tok[:80]))
print("Dot count:", jwt_tok.count("."))

if jwt_tok.count(".") >= 2:
    parts = jwt_tok.split(".")
    pad = "=" * ((4 - len(parts[1]) % 4) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + pad))
        print("JWT PAYLOAD KEYS:", list(payload.keys()))
        for k, v in payload.items():
            sv = repr(v)
            if len(sv) > 100:
                sv = sv[:100] + "..."
            print(f"  {k}: {sv}")
    except Exception as e:
        print("DECODE ERROR:", e)
else:
    print("Not a JWT (no dots)")
