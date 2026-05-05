"""部署 dump=True + 跑 + 抓 SSE 原文."""
import paramiko, time, base64
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

sftp = ssh.open_sftp()
sftp.put(r"c:\Users\li\Desktop\curosr\cs2\webtoapi\api\native_image.py",
         "/opt/webtoapi/api/native_image.py")
sftp.close()
print("[OK] uploaded")

def run(cmd, label=None, timeout=600):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, _ = ssh.exec_command(cmd, timeout=timeout)
    print(stdout.read().decode(errors='ignore').rstrip())

run("cd /opt/webtoapi && docker build -t aizh-chat2api:local . 2>&1 | tail -3", "rebuild")
run("docker stop aizh-chat2api; docker rm aizh-chat2api 2>&1 || true", "stop+rm")
run(
    "docker run -d --name aizh-chat2api --network aizhenghe-net "
    "-v /opt/webtoapi/.env:/app/.env:ro -v /opt/webtoapi/data:/app/data "
    "--restart unless-stopped aizh-chat2api:local",
    "run new"
)
time.sleep(6)

# 触发一次请求
script = r"""
import requests
r = requests.get('http://aizh-token-manager:5010/api/keys', timeout=5)
sk = r.json()['keys'][0]['key']
r = requests.post('http://aizh-token-manager:5010/v1/chat/completions',
    headers={'Authorization': f'Bearer {sk}', 'Content-Type': 'application/json'},
    json={'model': 'gpt-5-3', 'messages': [{'role':'user','content':'用500个字介绍一下上海'}], 'stream': False},
    timeout=120)
d = r.json()
print('content len:', len(d['choices'][0]['message']['content']))
print('content:', d['choices'][0]['message']['content'])
"""
b64 = base64.b64encode(script.encode()).decode()
_, stdout, _ = ssh.exec_command(
    f"docker exec aizh-chat2api sh -c \"echo {b64} | base64 -d > /tmp/t.py && python /tmp/t.py 2>&1\"",
    timeout=120
)
print("\n>>> 触发请求结果")
print(stdout.read().decode(errors='ignore'))

# 找最新 dump
run("ls -lt /tmp/native_image_sse_*.txt 2>/dev/null | head -3", "list dumps")
run("docker exec aizh-chat2api sh -c 'ls -lt /tmp/native_image_sse_*.txt | head -3'", "list dumps in container")

# 取最新 dump 内容
_, stdout, _ = ssh.exec_command(
    "docker exec aizh-chat2api sh -c 'F=$(ls -t /tmp/native_image_sse_*.txt | head -1); "
    "echo \"=== 文件: $F ===\"; wc -l $F; echo; "
    "echo \"=== 全文 ===\"; cat $F'",
    timeout=30
)
out = stdout.read().decode(errors='ignore')
# 保存到本地
with open(r"c:\Users\li\Desktop\curosr\cs2\webtoapi\sse_dump.txt", "w", encoding="utf-8") as f:
    f.write(out)
print(f"\n>>> dump 全文已保存到 cs2/webtoapi/sse_dump.txt ({len(out)} 字节)")
print("\n>>> 头 50 行预览")
print("\n".join(out.splitlines()[:50]))

ssh.close()
