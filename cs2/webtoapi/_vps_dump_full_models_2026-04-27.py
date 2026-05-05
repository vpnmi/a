"""完整 dump /backend-api/models JSON 找 codex 之类被漏掉的 model.
也试一些猜测的 model id (codex / gpt-5-codex / code-interpreter) 看能不能用.
"""
import paramiko, base64
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

script = r"""
import asyncio, sys, json
sys.path.insert(0, '/app')

async def main():
    import utils.globals as G
    from chatgpt.authorization import verify_token
    from utils.Client import Client
    import os

    raw = G.token_list[0]
    access = await verify_token(raw)
    proxy = (os.getenv('PROXY_URL') or '').split(',')[0].strip() or None
    client = Client(proxy=proxy, impersonate='chrome146')
    headers = {
        'Authorization': f'Bearer {access}',
        'Accept': 'application/json',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36',
    }

    print('=== /backend-api/models 全部字段 + 关键字段名 ===')
    r = await client.get('https://chatgpt.com/backend-api/models?history_and_training_disabled=false', headers=headers, timeout=20)
    d = r.json()
    print('TOP keys:', sorted(d.keys()))
    print()

    # 列每个 top-level model 的 slug + 它所有 capabilities/feature 字段 (找 codex 标记)
    print('=== models[] 完整 slug + family 列表 ===')
    for m in d.get('models', []):
        slug = m.get('slug') or m.get('id')
        fam = m.get('family') or m.get('description', '')[:30]
        title = m.get('title') or ''
        tags = m.get('tags') or []
        print(f'  {slug:30s} family={fam}  title={title}  tags={tags}')

    print()
    print('=== categories[] (这里可能藏 codex) ===')
    for c in d.get('categories', []):
        slug = c.get('slug') or c.get('default_model')
        title = c.get('human_category_name') or c.get('label') or ''
        print(f'  category slug={slug}  title={title}')
        for k, v in c.items():
            if isinstance(v, list) and v and k != 'subscription_only_models':
                print(f'    .{k}: {len(v)} items')
                for item in v[:3]:
                    if isinstance(item, dict):
                        print(f'      - {item.get("slug") or item.get("id") or list(item.keys())[:3]}')

    print()
    print('=== 直接试一批"codex 风" model id ===')
    GUESS = [
        'codex',
        'codex-mini-latest',
        'codex-1',
        'code-interpreter',
        'gpt-5-codex',
        'gpt-5-codex-pro',
        'gpt-4-codex',
    ]
    for mid in GUESS:
        try:
            r2 = await client.post(
                'https://chatgpt.com/backend-api/conversation',
                headers={**headers, 'Content-Type': 'application/json'},
                json={'model': mid, 'messages': []},
                timeout=10,
            )
            body = r2.text[:140].replace('\n','\\n')
            print(f'  {mid:25s} HTTP {r2.status_code}  {body}')
        except Exception as e:
            print(f'  {mid:25s} ERR {type(e).__name__}: {str(e)[:80]}')

asyncio.run(main())
"""

b64 = base64.b64encode(script.encode('utf-8')).decode()
cmd = f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/dump.py && cd /app && python /tmp/dump.py 2>&1\""
_, stdout, _ = ssh.exec_command(cmd, timeout=180)
print(stdout.read().decode(errors='ignore'))
ssh.close()
