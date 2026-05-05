"""Diagnose why OpenAI models don't show in chat dropdown."""
import paramiko
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

def run(cmd, label=None):
    print(f"\n>>> {label or cmd[:80]}")
    _, stdout, stderr = ssh.exec_command(cmd, timeout=30)
    print(stdout.read().decode(errors='ignore').rstrip())
    e = stderr.read().decode(errors='ignore').strip()
    if e: print("STDERR:", e)

# 1. platforms 表里 openai 是不是 enabled
run("mysql -uchat -pcahttejiaapi chat -e\"SELECT code, display_name, enabled, sort_order, upstream_url, IF(upstream_key IS NULL OR upstream_key='', 'EMPTY', CONCAT(LEFT(upstream_key,8),'...')) AS key_preview FROM platforms WHERE code='openai' \\\\G\" 2>&1",
    "platform openai 配置")

# 2. model_pricing 表里 openai 模型有几个 + enabled 数
run("mysql -uchat -pcahttejiaapi chat -e\"SELECT platform_code, COUNT(*) AS total, SUM(enabled) AS enabled_cnt FROM model_pricing GROUP BY platform_code\" 2>&1",
    "各平台模型数 + enabled 数")

run("mysql -uchat -pcahttejiaapi chat -e\"SELECT model_code, type, display_name, enabled FROM model_pricing WHERE platform_code='openai' ORDER BY enabled DESC, model_code LIMIT 30\" 2>&1",
    "openai 模型清单")

# 3. 用户账户里 openai 平台余额 (你账户名是? 看 user_profiles 表)
run("mysql -uchat -pcahttejiaapi chat -e\"SELECT user_id, platform, balance_cents, total_recharged_cents, total_spent_cents FROM user_platform_balance WHERE platform='openai' LIMIT 20\" 2>&1",
    "用户在 openai 平台的余额状态")

# 4. gateway 是否真识别到这个 platform 配置 (从内部 view)
run("docker exec aizh-gateway python3 -c 'import requests; r=requests.get(\"http://127.0.0.1:9000/admin/platforms\", timeout=5); print(\"status=\",r.status_code); import json; d=r.json() if r.status_code==200 else {}; [print(\"  \",p[\"code\"],\"enabled=\",p.get(\"enabled\"),\"upstream_url=\",p.get(\"upstream_url\")) for p in d.get(\"platforms\", []) if p.get(\"code\")==\"openai\"]' 2>&1 | head -20",
    "gateway 进程内看 openai 配置")

# 5. gateway 调 list_models 看返回
run("docker exec aizh-gateway python3 -c '"
    "from app.services.upstream import list_models_from_upstream; "
    "import asyncio; "
    "from sqlalchemy.orm import Session; from app.models import Platform; from app.db import SessionLocal; "
    "db=SessionLocal(); p=db.query(Platform).filter(Platform.code==\"openai\").first(); "
    "print(\"openai upstream_url=\",p.upstream_url if p else None); "
    "print(\"openai upstream_key=\", (p.upstream_key[:12]+\"...\" if (p and p.upstream_key) else None))' 2>&1",
    "gateway 进程内: openai 上游配置")

ssh.close()
