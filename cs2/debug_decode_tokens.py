"""Decode all JWT tokens in webtoapi/data/token.txt."""
import base64
import json

with open("webtoapi/data/token.txt", "r", encoding="utf-8") as f:
    lines = f.read().splitlines()

tokens = [l.strip() for l in lines if l.strip().startswith("eyJ")]
print(f"JWT count: {len(tokens)}")
for i, t in enumerate(tokens, 1):
    p = t.split(".")[1]
    p += "=" * (-len(p) % 4)
    d = json.loads(base64.urlsafe_b64decode(p))
    email = d.get("https://api.openai.com/profile", {}).get("email")
    plan = d.get("https://api.openai.com/auth", {}).get("chatgpt_plan_type")
    user_id = d.get("https://api.openai.com/auth", {}).get("chatgpt_user_id")
    print(f"  #{i}: email={email}  plan={plan}  user_id={user_id}")
