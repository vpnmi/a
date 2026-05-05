"""
1. Sync updated tokens.html (统一字段名)
2. 看用户当前 db 里所有 token 的 proxy_url 值
3. 让 chat2api log 实时显示, 用户去点测试就能看到走的是哪个代理
"""
import paramiko, time

VPS_HOST = "130.94.30.195"
VPS_USER = "root"
VPS_PASS = "Vpn@070809"

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(VPS_HOST, username=VPS_USER, password=VPS_PASS, timeout=30)
ssh.get_transport().set_keepalive(15)

# 1. sync updated template
sftp = ssh.open_sftp()
sftp.put(r"c:\Users\li\Desktop\curosr\cs2\token_manager\templates\tokens.html",
         "/opt/token-manager/templates/tokens.html")
sftp.close()
print("[OK] tokens.html synced (field names unified)")

def run(cmd, label=None):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, stderr = ssh.exec_command(cmd, timeout=60)
    o = stdout.read().decode(errors="ignore"); e = stderr.read().decode(errors="ignore")
    if o: print(o.rstrip())
    if e.strip(): print("STDERR:", e.rstrip())

# templates 是 jinja, 模板每次请求重新读, 不需要 docker restart, 但保险起见 restart
run("docker restart aizh-token-manager", "restart token-manager (load new template)")
time.sleep(3)

# 2. 查 db 看当前所有 token 的 proxy_url
run(
    "docker exec aizh-token-manager python3 -c '"
    "from database import SessionLocal; from models import Token; "
    "db=SessionLocal(); "
    "rows=db.query(Token).filter(Token.provider==\"gpt\").all(); "
    "print(f\"Total GPT tokens: {len(rows)}\"); "
    "[print(f\"  id={r.id} display={r.display_token} proxy_url={r.proxy_url!r} status={r.status}\") for r in rows[:20]]'",
    "list current GPT tokens with proxy_url"
)

# 3. 让 chat2api 日志窗口活着 (用户去点测试时来看)
print("\n=== READY: 用户去 https://webapi.tejiaapi.com/tokens 操作 ===")
print("现在请你:")
print("  1. 浏览器硬刷一下 tokens 页面 (Ctrl+Shift+R)")
print("  2. 编辑某个 token, 在'代理 URL'字段填: http://USER-CHOICE-PROXY:1234")
print("  3. 保存")
print("  4. 点'测试' (健康检测)")
print()
print("我已经把 chat2api 日志拉出来 (最近 30 行), 找 'Request proxy:' 一行,")
print("应该显示你刚才填的代理 URL.")
time.sleep(1)
run("docker logs --tail 40 aizh-chat2api 2>&1 | grep -E 'Request proxy|Request token|chat2api' | tail -20",
    "chat2api 最近日志 (基线, 用户操作前)")

ssh.close()
print("\n=== done. 用户操作完后再跑一次此脚本看新日志, 或直接告诉我结果 ===")
