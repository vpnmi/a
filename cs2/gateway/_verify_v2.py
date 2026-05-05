"""快速验证 v2 部署成功 (一次连接, 跑完就退)"""
import io
import sys
import paramiko

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def run(label, cmd):
    print(f"\n==== {label} ====", flush=True)
    _, out, err = ssh.exec_command(cmd, get_pty=True, timeout=60)
    text = out.read().decode(errors="replace").rstrip()
    if text:
        print(text)
    e = err.read().decode(errors="replace").strip()
    if e:
        print(f"[err] {e}")


run("gateway 容器状态",
    "docker ps --filter name=aizh-gateway --format '{{.Image}}  {{.Status}}'")

run("gateway 日志 (最近 25 行)",
    "docker logs aizh-gateway --tail 25 2>&1")

run("/health",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' http://127.0.0.1:9000/health")

run("/v1/models 模型数",
    "curl -s http://127.0.0.1:9000/v1/models "
    "-H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: deploy_test' "
    "| python3 -c 'import sys,json; d=json.load(sys.stdin); print(len(d[\"data\"]))'")

run("/admin/platforms 头 3 行",
    "curl -s http://127.0.0.1:9000/admin/platforms "
    "-H 'Authorization: Bearer AxdgdxoF6bnnC_bv9dozmKf3bhCSgoMtvJiZtC5ZcQI' "
    "| python3 -c 'import sys,json; d=json.load(sys.stdin); "
    "[print(p[\"code\"], p[\"display_name\"], \"img_lim=\"+str(p[\"daily_image_limit\"]), \"vid_lim=\"+str(p[\"daily_video_limit\"]), \"models=\"+str(p[\"model_count\"])) for p in d[\"platforms\"]]'")

run("/admin/models 文本模型 limit",
    "curl -s http://127.0.0.1:9000/admin/models "
    "-H 'Authorization: Bearer AxdgdxoF6bnnC_bv9dozmKf3bhCSgoMtvJiZtC5ZcQI' "
    "| python3 -c 'import sys,json; d=json.load(sys.stdin); "
    "tx = [m for m in d[\"models\"] if m[\"type\"]==\"text\"]; "
    "[print(m[\"model_code\"], \"limit=\"+str(m[\"daily_text_limit\"]), \"enabled=\"+str(m[\"enabled\"])) for m in tx[:8]]'")

run("/me 含 models 列表",
    "curl -s http://127.0.0.1:9000/me "
    "-H 'Authorization: Bearer oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA' "
    "-H 'X-OpenWebUI-User-Id: deploy_test' "
    "| python3 -c 'import sys,json; d=json.load(sys.stdin); "
    "p = next((x for x in d[\"platforms\"] if x[\"platform\"]==\"grok\"), None); "
    "print(\"grok limits:\", p[\"limits\"]); "
    "print(\"grok models 数:\", len(p[\"models\"])); "
    "tx = next((m for m in p[\"models\"] if m[\"type\"]==\"text\"), None); "
    "print(\"sample text model:\", tx)'")

run("https /admin/platforms (Apache 反代是否好)",
    "curl -s -o /dev/null -w 'http_code=%{http_code}\\n' "
    "https://admin.tejiaapi.com/admin/platforms "
    "-H 'Authorization: Bearer AxdgdxoF6bnnC_bv9dozmKf3bhCSgoMtvJiZtC5ZcQI'")

ssh.close()
