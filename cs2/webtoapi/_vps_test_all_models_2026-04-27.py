"""Sync chat2api with model passthrough + 真测每个 ChatGPT model.
通过 webapi.tejiaapi.com/v1/chat/completions 用 sk-webapi-xxx 调用,
每个 model 真发一条 'hi' 看响应。
"""
import paramiko, time, json
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)
ssh.get_transport().set_keepalive(15)

# 1. 上传 2 个改动文件
sftp = ssh.open_sftp()
for lp, rp in [
    (r"c:\Users\li\Desktop\curosr\cs2\webtoapi\api\chat2api.py",     "/opt/webtoapi/api/chat2api.py"),
    (r"c:\Users\li\Desktop\curosr\cs2\webtoapi\api\native_image.py",  "/opt/webtoapi/api/native_image.py"),
]:
    sftp.put(lp, rp); print(f"[OK] {lp.split(chr(92))[-1]}")
sftp.close()

def run(cmd, label=None, timeout=600):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, _ = ssh.exec_command(cmd, timeout=timeout)
    print(stdout.read().decode(errors='ignore').rstrip())

# 2. rebuild + restart chat2api
run("cd /opt/webtoapi && docker build -t aizh-chat2api:local . 2>&1 | tail -4", "rebuild chat2api", timeout=600)
run("docker stop aizh-chat2api && docker rm aizh-chat2api 2>&1 || true", "stop+rm")
run(
    "docker run -d --name aizh-chat2api --network aizhenghe-net "
    "-v /opt/webtoapi/.env:/app/.env:ro -v /opt/webtoapi/data:/app/data "
    "--restart unless-stopped aizh-chat2api:local",
    "run new chat2api"
)
time.sleep(6)

# 3. 拿一个 sk-webapi-xxx (从 db, 通过 token-manager API)
import base64
get_key_script = r"""
import requests, json
r = requests.get('http://aizh-token-manager:5010/api/keys', timeout=5)
d = r.json()
if d.get('keys'):
    print(d['keys'][0]['key'])
else:
    # 没有就创建一个
    r2 = requests.post('http://aizh-token-manager:5010/api/keys', json={'name':'test-models'}, timeout=5)
    print(r2.json()['key'])
"""
b64 = base64.b64encode(get_key_script.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/getkey.py && python /tmp/getkey.py\"",
    timeout=15
)
sk = stdout.read().decode(errors='ignore').strip()
print(f"\n[got key] {sk[:24]}...")

# 4. 真测每个 model — 通过 token-manager /v1/chat/completions
MODELS = [
    'gpt-5-3', 'gpt-5-3-instant', 'gpt-5-4-thinking', 'gpt-5-5-thinking',
    'gpt-5-2', 'gpt-5-2-instant', 'gpt-5-2-thinking',
    'gpt-5-1', 'gpt-5', 'gpt-5-mini', 'gpt-5-3-mini', 'gpt-5-4-t-mini',
    'o3', 'research', 'agent-mode',
]

test_script = f"""
import requests, time
SK = '{sk}'
MODELS = {json.dumps(MODELS)}
print(f'=== 真测 {{len(MODELS)}} 个 model (sleep 2s 防 rate limit) ===\\n')
for m in MODELS:
    t0 = time.time()
    try:
        r = requests.post(
            'http://aizh-token-manager:5010/v1/chat/completions',
            headers={{'Authorization': f'Bearer {{SK}}', 'Content-Type': 'application/json'}},
            json={{'model': m, 'messages': [{{'role':'user','content':'回复一个字: ok'}}], 'stream': False, 'max_tokens': 10}},
            timeout=60,
        )
        elapsed = time.time() - t0
        body = r.text[:200].replace('\\n','\\\\n')
        if r.status_code == 200:
            try:
                content = r.json()['choices'][0]['message']['content'][:60]
                print(f'  {{m:25s}} OK  {{elapsed:5.1f}}s  → "{{content}}"')
            except Exception:
                print(f'  {{m:25s}} 200 ({{elapsed:.1f}}s) but parse fail: {{body}}')
        else:
            print(f'  {{m:25s}} HTTP {{r.status_code}} ({{elapsed:.1f}}s)  {{body}}')
    except Exception as e:
        print(f'  {{m:25s}} ERR {{type(e).__name__}}: {{str(e)[:120]}}')
    time.sleep(2)
"""
b64 = base64.b64encode(test_script.encode()).decode()
print("\n=== 开始真测 (每 model ~5-15s, 总 2-4 分钟) ===")
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/test.py && python /tmp/test.py 2>&1\"",
    timeout=400
)
print(stdout.read().decode(errors='ignore'))

ssh.close()
