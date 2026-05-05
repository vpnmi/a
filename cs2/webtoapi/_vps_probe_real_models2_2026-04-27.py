"""真测每个 model — 用 chat2api 已有的 ChatService 完整 payload 透传 model."""
import paramiko, base64
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

script = r"""
import asyncio, sys, json, time
sys.path.insert(0, '/app')

# 用 chat2api 内置 ChatService, 但通过 monkey-patch 把硬编码的 'gpt-5-3' 换成被测 model
from api.native_image import _build_browser_payload, _prepare_service
import api.native_image as ni

MODELS = [
    'gpt-5-3', 'gpt-5-3-instant', 'gpt-5-4-thinking', 'gpt-5-5-thinking',
    'gpt-5-2', 'gpt-5-2-instant', 'gpt-5-2-thinking',
    'gpt-5-1', 'gpt-5', 'gpt-5-mini', 'gpt-5-3-mini', 'gpt-5-4-t-mini',
    'o3', 'research', 'agent-mode',
]

import utils.globals as G

async def probe_one(mid: str):
    raw = G.token_list[0]
    svc = await _prepare_service(raw)
    try:
        payload = _build_browser_payload('say "hello"')
        payload['model'] = mid       # 关键: 覆盖硬编码的 gpt-5-3
        url = f'{svc.host_url}/backend-api/f/conversation'

        t0 = time.time()
        # 完整 chat2api headers (复用 svc.base_headers 走过 chat_requirements 的)
        headers = dict(svc.base_headers)
        headers['Authorization'] = f'Bearer {svc.access_token}'
        headers['Content-Type'] = 'application/json'
        headers['Accept'] = 'text/event-stream'

        r = await svc.s.post(url, headers=headers, json=payload, stream=True, timeout=25)
        elapsed = time.time() - t0
        if r.status_code != 200:
            body = r.text[:160].replace('\n','\\n')
            return f'  {mid:25s} → HTTP {r.status_code}  ({elapsed:.1f}s)  {body}'

        # 读 SSE 头几行确认有内容
        chunks = 0
        first_text = ''
        try:
            for line in r.iter_lines(decode_unicode=True):
                if not line: continue
                chunks += 1
                if 'message' in line and 'parts' in line and not first_text:
                    first_text = line[:90].replace('\n','\\n')
                if chunks >= 5: break
        except Exception as e:
            return f'  {mid:25s} → 200 but stream err: {e}'
        return f'  {mid:25s} → ✓ 200 ({elapsed:.1f}s)  chunks={chunks}  sample: {first_text[:80]}'
    finally:
        try: await svc.close_client()
        except: pass

async def main():
    print(f'=== 真测 {len(MODELS)} 个 model (每个间隔 1.5s 防 rate limit) ===\n')
    for m in MODELS:
        try:
            r = await probe_one(m)
            print(r, flush=True)
        except Exception as e:
            print(f'  {m:25s} → EXCEPTION {type(e).__name__}: {str(e)[:120]}', flush=True)
        await asyncio.sleep(1.5)

asyncio.run(main())
"""

b64 = base64.b64encode(script.encode('utf-8')).decode()
cmd = f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/probe2.py && cd /app && python /tmp/probe2.py 2>&1\""
_, stdout, stderr = ssh.exec_command(cmd, timeout=300)
print(stdout.read().decode(errors='ignore'))
err = stderr.read().decode(errors='ignore').strip()
if err: print("STDERR:", err)
ssh.close()
