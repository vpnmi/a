"""Probe ChatGPT 真模型清单 + 对每个 model 测试响应.

Step 1: chat2api 容器内调 https://chatgpt.com/backend-api/models 拿清单
Step 2: 对每个 model 发 1 字符 'hi' 测试, 记录 status + 是否回退
"""
import paramiko
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

# 把整段 python 用 here-doc 传进容器执行
script = r"""
import asyncio, os, json, sys
sys.path.insert(0, '/app')

async def main():
    import utils.globals as G
    from chatgpt.authorization import verify_token
    from utils.Client import Client

    tokens = G.token_list
    if not tokens:
        print('!! chat2api token_list empty'); return
    raw = tokens[0]
    print(f'[info] using token (truncated): {raw[:30]}...')

    try:
        access = await verify_token(raw)
    except Exception as e:
        print(f'!! verify_token failed: {e}'); return
    print(f'[info] access_token ok (len={len(access)})')

    proxy = (os.getenv('PROXY_URL') or '').split(',')[0].strip() or None
    print(f'[info] proxy: {proxy}')

    client = Client(proxy=proxy, impersonate='chrome146')
    headers = {
        'Authorization': f'Bearer {access}',
        'Accept': 'application/json',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36',
    }

    print()
    print('=== STEP 1: GET /backend-api/models ===')
    r = await client.get('https://chatgpt.com/backend-api/models', headers=headers, timeout=20)
    print(f'status={r.status_code}')
    if r.status_code != 200:
        print(r.text[:600])
        return

    data = r.json()
    cats = data.get('categories', [])
    seen = []
    for c in cats:
        slug = c.get('default_model') or c.get('slug')
        for m in c.get('subscription_only_models', []) + c.get('models', []):
            mid = m.get('slug') or m.get('id') or m.get('name')
            if mid and mid not in seen:
                seen.append(mid)
                print(f'  {mid}  ({m.get("title") or m.get("description","")[:40]})')

    # 还可以从顶层 models 字段拿
    for m in data.get('models', []):
        mid = m.get('slug') or m.get('id')
        if mid and mid not in seen:
            seen.append(mid)
            print(f'  {mid}  (top-level)')

    if not seen:
        print('!! no models parsed; raw json sample:')
        print(json.dumps(data, indent=2)[:1500])
        return

    print()
    print(f'=== 共 {len(seen)} 个 model_id, 取前 12 测试 ping ===')
    for mid in seen[:12]:
        try:
            payload = {
                'model': mid,
                'parent_message_id': 'client-created-root',
                'messages': [{
                    'id': '00000000-0000-0000-0000-000000000001',
                    'author': {'role': 'user'},
                    'content': {'content_type': 'text', 'parts': ['hi']},
                    'metadata': {},
                }],
                'conversation_mode': {'kind': 'primary_assistant'},
                'force_paragen': False,
                'force_rate_limit': False,
                'reset_rate_limits': False,
                'history_and_training_disabled': True,
                'stream': True,
                'supported_encodings': ['v1'],
                'supports_buffering': True,
                'system_hints': [],
                'timezone_offset_min': -480,
                'paragen_cot_summary_display_override': 'allow',
            }
            r2 = await client.post(
                'https://chatgpt.com/backend-api/conversation',
                headers={**headers, 'Content-Type': 'application/json'},
                json=payload,
                timeout=15,
            )
            body_short = r2.text[:120].replace('\n','\\n').replace('\r','')
            print(f'  {mid:35s} -> HTTP {r2.status_code}  {body_short}')
        except Exception as e:
            print(f'  {mid:35s} -> ERR {type(e).__name__}: {str(e)[:80]}')

asyncio.run(main())
"""

# write script to /tmp inside container, then exec
import base64
b64 = base64.b64encode(script.encode('utf-8')).decode()
cmd = (
    f"docker exec aizh-chat2api sh -c "
    f"\"echo {b64} | base64 -d > /tmp/probe.py && cd /app && python /tmp/probe.py 2>&1\""
)
_, stdout, stderr = ssh.exec_command(cmd, timeout=180)
print(stdout.read().decode(errors='ignore'))
err = stderr.read().decode(errors='ignore').strip()
if err: print("STDERR:", err)

ssh.close()
