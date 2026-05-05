"""Diagnose webapi.tejiaapi.com (aizh-token-manager) -> chat2api connectivity."""
import paramiko, sys

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)

def run(cmd, label=None):
    label = label or cmd
    print(f"\n========== {label} ==========")
    _, stdout, stderr = ssh.exec_command(cmd, timeout=30)
    out = stdout.read().decode(errors="ignore")
    err = stderr.read().decode(errors="ignore")
    if out: print(out.rstrip())
    if err: print("STDERR:", err.rstrip())

run("docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}' | grep -E 'token|chat2api|grok'", "running token/chat/grok containers")
run("docker inspect aizh-token-manager --format '{{json .Config.Env}}' 2>&1", "token-manager env")
run("docker inspect aizh-token-manager --format '{{range .NetworkSettings.Networks}}{{.NetworkID}} {{end}}' 2>&1", "token-manager network")
run("docker network ls", "all docker networks")
run("docker ps -a --format 'table {{.Names}}\\t{{.Image}}\\t{{.Status}}' | head -40", "all containers (running + stopped)")
run("docker logs --tail 50 aizh-token-manager 2>&1 | tail -50", "token-manager last 50 log lines")
run("docker exec aizh-token-manager sh -c 'env | grep -iE \"chat2api|proxy|http\"' 2>&1", "token-manager runtime env greppable")
run("docker exec aizh-token-manager sh -c 'apt-get install -y curl >/dev/null 2>&1 || true; which curl wget python3 || true; cat /etc/resolv.conf' 2>&1", "diag tools available + DNS")
run("docker exec aizh-token-manager python3 -c 'import os,httpx; url=(os.environ.get(\"CHAT2API_BASE_URL\") or \"http://127.0.0.1:5005\")+\"/v1/chat/completions\"; print(\"target=\",url); r=httpx.post(url, headers={\"Authorization\":\"Bearer test\",\"Content-Type\":\"application/json\"}, json={\"model\":\"gpt-4o-mini\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"stream\":False,\"max_tokens\":5}, timeout=10.0); print(\"status=\",r.status_code); print(r.text[:300])' 2>&1", "ACTUAL httpx call from token-manager → chat2api")

ssh.close()
