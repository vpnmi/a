# -*- coding: utf-8 -*-
import os
import sys
import hashlib
import time

_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_ROOT, ".env"))
    load_dotenv(os.path.join(_ROOT, ".env.local"))
except Exception:
    pass

BT_PANEL_URL = os.environ.get("BT_PANEL_URL", "").rstrip("/")
BT_API_KEY = os.environ.get("BT_API_KEY", "")
SSH_HOST = os.environ.get("SSH_HOST", "")
SSH_PORT = int(os.environ.get("SSH_PORT", "22"))
SSH_USER = os.environ.get("SSH_USER", "")
SSH_PASSWORD = os.environ.get("SSH_PASSWORD", "")
REMOTE_DIR = os.environ.get("DEPLOY_REMOTE_DIR", "/www/wwwroot/dingdan")


def _bt_token():
    t = int(time.time())
    m = hashlib.md5(f"{t}{hashlib.md5(BT_API_KEY.encode()).hexdigest()}".encode()).hexdigest()
    return t, m


def _add_bt_python_project():
    """尝试通过宝塔 API 创建 Python 项目；失败则返回 False，需手动添加。"""
    if not BT_PANEL_URL or not BT_API_KEY:
        return False
    try:
        import requests
        req_time, req_token = _bt_token()
        data = {
            "request_time": req_time,
            "request_token": req_token,
            "name": "dingdan",
            "path": REMOTE_DIR,
            "port": "5000",
            "main": "main.py",
        }
        for path in ["/plugin?action=add&name=python_project", "/python?action=add"]:
            try:
                r = requests.post(BT_PANEL_URL + path, data=data, timeout=10, verify=False)
                if r.status_code == 200:
                    j = r.json() if hasattr(r, "json") else {}
                    if j.get("status") is True or (isinstance(j, dict) and "status" not in j):
                        return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def run_auto_check():
    if not BT_PANEL_URL or not BT_API_KEY:
        return False, ""
    try:
        import requests
        req_time, req_token = _bt_token()
        r = requests.post(
            f"{BT_PANEL_URL}/system?action=GetSystemTotal",
            data={"request_time": req_time, "request_token": req_token},
            timeout=10,
            verify=False,
        )
        if r.status_code == 200 and r.json().get("status") is True:
            return True, "宝塔面板连通正常"
        return True, f"宝塔返回: {r.text[:200]}"
    except Exception as e:
        return True, f"宝塔检查异常: {e}"


def run_deploy():
    if not SSH_HOST or not SSH_USER or not SSH_PASSWORD:
        return "未配置 SSH_HOST / SSH_USER / SSH_PASSWORD（可在 .env.local 中设置）"
    try:
        import paramiko
    except ImportError:
        return "请先安装: pip install paramiko"

    local_reply = os.path.join(_ROOT, "reply_server.py")
    local_main = os.path.join(_ROOT, "main.py")
    local_login = os.path.join(_ROOT, "web", "login.html")
    local_index = os.path.join(_ROOT, "web", "index.html")
    if not os.path.isfile(local_reply):
        return f"本地文件不存在: {local_reply}"
    if not os.path.isfile(local_login):
        return f"本地文件不存在: {local_login}"

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        ssh.connect(SSH_HOST, port=SSH_PORT, username=SSH_USER, password=SSH_PASSWORD, timeout=15)
    except Exception as e:
        return f"SSH 连接失败: {e}"

    try:
        sftp = ssh.open_sftp()
        tmp_reply = "/tmp/reply_server.py"
        tmp_main = "/tmp/main.py"
        tmp_login = "/tmp/login.html"
        tmp_index = "/tmp/index.html"
        try:
            sftp.put(local_reply, tmp_reply)
        except Exception as e:
            return f"上传 reply_server.py 到 /tmp 失败: {e}"
        try:
            sftp.put(local_login, tmp_login)
        except Exception as e:
            return f"上传 login.html 到 /tmp 失败: {e}"
        if os.path.isfile(local_main):
            sftp.put(local_main, tmp_main)
        if os.path.isfile(local_index):
            sftp.put(local_index, tmp_index)
        try:
            sftp.mkdir("/tmp/deploy_db")
        except Exception:
            pass
        db_dir = os.path.join(_ROOT, "db")
        if os.path.isdir(db_dir):
            for name in os.listdir(db_dir):
                if name.endswith(".py"):
                    sftp.put(os.path.join(db_dir, name), f"/tmp/deploy_db/{name}")
        for name in ("cookie_manager.py", "file_log_collector.py", "ai_reply_engine.py", "auth_local.py", "ui_tab_settings.py"):
            path = os.path.join(_ROOT, name)
            if os.path.isfile(path):
                sftp.put(path, f"/tmp/{name}")
        env_path = os.path.join(_ROOT, ".env")
        if os.path.isfile(env_path):
            sftp.put(env_path, "/tmp/deploy_env")
        req_path = os.path.join(_ROOT, "requirements.txt")
        if os.path.isfile(req_path):
            sftp.put(req_path, "/tmp/requirements.txt")
        sftp.close()

        esc_dir = REMOTE_DIR.replace("'", "'\"'\"'")
        copy_parts = [
            f"cp /tmp/reply_server.py {esc_dir}/",
            f"mkdir -p {esc_dir}/web",
            f"cp /tmp/login.html {esc_dir}/web/",
            f"mkdir -p {esc_dir}/db",
            f"cp /tmp/deploy_db/*.py {esc_dir}/db/ 2>/dev/null || true",
        ]
        if os.path.isfile(local_main):
            copy_parts.append(f"cp /tmp/main.py {esc_dir}/")
        if os.path.isfile(local_index):
            copy_parts.append(f"cp /tmp/index.html {esc_dir}/web/")
        for name in ("cookie_manager.py", "file_log_collector.py", "ai_reply_engine.py", "auth_local.py", "ui_tab_settings.py"):
            if os.path.isfile(os.path.join(_ROOT, name)):
                copy_parts.append(f"cp /tmp/{name} {esc_dir}/")
        if os.path.isfile(env_path):
            copy_parts.append(f"cp /tmp/deploy_env {esc_dir}/.env")
        if os.path.isfile(req_path):
            copy_parts.append(f"cp /tmp/requirements.txt {esc_dir}/")
        copy_cmd = f"echo '{SSH_PASSWORD}' | sudo -S bash -c '{'; '.join(copy_parts)}'"
        stdin, stdout, stderr = ssh.exec_command(copy_cmd, timeout=30)
        exit_status = stdout.channel.recv_exit_status()
        err = (stdout.read() + stderr.read()).decode().strip()
        if exit_status != 0:
            return f"复制到 {REMOTE_DIR} 失败: {err}"
        if os.path.isfile(req_path):
            pip_cmd = f"echo '{SSH_PASSWORD}' | sudo -S bash -c 'pip3 install -r {esc_dir}/requirements.txt'"
            stdin, stdout, stderr = ssh.exec_command(pip_cmd, timeout=120)
            pip_exit = stdout.channel.recv_exit_status()
            if pip_exit != 0:
                pip_err = (stdout.read() + stderr.read()).decode().strip()
                return f"复制完成，但安装依赖失败（可在服务器执行 pip3 install -r {REMOTE_DIR}/requirements.txt）：{pip_err[:300]}"
            venv_pip = f"echo '{SSH_PASSWORD}' | sudo -S bash -c 'for v in {esc_dir}/*_venv; do [ -d \"$v\" ] && \"$v/bin/pip\" install -r {esc_dir}/requirements.txt && break; done'"
            stdin, stdout, stderr = ssh.exec_command(venv_pip, timeout=180)
            stdout.channel.recv_exit_status()

        redis_cmd = "echo '%s' | sudo -S bash -c 'which redis-server >/dev/null 2>&1 || (apt-get update -qq && apt-get install -y redis-server 2>/dev/null) || true; (systemctl start redis-server 2>/dev/null || systemctl start redis 2>/dev/null || redis-server --daemonize yes 2>/dev/null) || true'" % SSH_PASSWORD.replace("'", "'\"'\"'")
        stdin_r, stdout_r, stderr_r = ssh.exec_command(redis_cmd, timeout=60)
        stdout_r.channel.recv_exit_status()

        # 仅用宝塔管理：停用 systemd 的 reply-server，释放 5000 端口，由宝塔启动 dingdan
        esc_pass = SSH_PASSWORD.replace("'", "'\"'\"'")
        stop_bt_only = (
            f"echo '{esc_pass}' | sudo -S bash -c '"
            "systemctl stop reply-server 2>/dev/null; "
            "systemctl disable reply-server 2>/dev/null; "
            "for p in $(lsof -t -i:5000 2>/dev/null); do kill -9 $p; done; "
            "fuser -k 5000/tcp 2>/dev/null; "
            "sleep 1; "
            "echo done'"
        )
        stdin, stdout, stderr = ssh.exec_command(stop_bt_only, timeout=15)
        stdout.channel.recv_exit_status()

        if _add_bt_python_project():
            return "部署完成，已停用 systemd，仅由宝塔管理。请到宝塔点击 dingdan 的「启动」，启动文件 main.py，端口 5000。"
        return "部署完成，已停用 systemd，仅由宝塔管理。请到宝塔添加 Python 项目：路径 " + REMOTE_DIR + "，启动文件 main.py，端口 5000，添加后点「启动」。"
    finally:
        ssh.close()


def run_status():
    """查看或启动 reply-server 服务（不部署文件）。"""
    if not SSH_HOST or not SSH_USER or not SSH_PASSWORD:
        return "未配置 SSH，无法查看状态"
    try:
        import paramiko
    except ImportError:
        return "请先安装: pip install paramiko"
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        ssh.connect(SSH_HOST, port=SSH_PORT, username=SSH_USER, password=SSH_PASSWORD, timeout=15)
    except Exception as e:
        return f"SSH 连接失败: {e}"
    try:
        esc = SSH_PASSWORD.replace("'", "'\"'\"'")
        stdin, stdout, stderr = ssh.exec_command(
            f"echo '{esc}' | sudo -S systemctl status reply-server --no-pager", timeout=10
        )
        out = (stdout.read() + stderr.read()).decode().strip()
        if "active (running)" not in out and "could not be found" not in out:
            stdin, stdout, stderr = ssh.exec_command(
                f"echo '{esc}' | sudo -S systemctl start reply-server", timeout=10
            )
            stdout.channel.recv_exit_status()
            return out + "\n\n已执行 start，请再访问 81.68.81.201:5000"
        return out
    finally:
        ssh.close()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "deploy":
        print(run_deploy())
    elif len(sys.argv) > 1 and sys.argv[1] == "status":
        print(run_status())
    else:
        did_run, msg = run_auto_check()
        print(msg if did_run and msg else "未配置 BT_PANEL_URL/BT_API_KEY")
