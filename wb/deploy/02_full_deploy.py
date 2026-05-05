"""
One-shot deployment: WB ERP → wb.tejiaapi.com
Single SSH/SFTP connection: check → upload → deps → service → nginx → ssl
"""
import asyncio, asyncssh, os, sys, tarfile, io, tempfile

HOSTNAME = '130.94.30.195'
USERNAME = 'root'
KEY_PATH = os.path.expandvars(r'%USERPROFILE%\.ssh\bt_server')
DOMAIN = 'wb.tejiaapi.com'
DEPLOY_DIR = '/www/wwwroot/wb'
PORT = 8765
LOCAL_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))

EXCLUDE_NAMES = {
    '__pycache__', '.git', 'deploy', 'logs',
    'wb_desktop.log', 'wb_web_runtime.log', 'wb_web_runtime.log.1',
    'check_ports.py', 'check_http.py', 'check_bt.py',
    'ssh_test.py', 'ssh_test2.py', 'ssh_test3.py',
    'ssh_async.py', 'ssh_check_server.py', 'ssh_key_test.py',
    'desktop_auth_session.json', 'desktop_embed_shop_selection.json',
}
EXCLUDE_EXT = {'.pyc', '.log'}

def make_tarball():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tar:
        for root, dirs, files in os.walk(LOCAL_ROOT):
            dirs[:] = [d for d in dirs
                       if d not in EXCLUDE_NAMES and not d.startswith('.')]
            for fname in files:
                if fname in EXCLUDE_NAMES:
                    continue
                ext = os.path.splitext(fname)[1]
                if ext in EXCLUDE_EXT:
                    continue
                fpath = os.path.join(root, fname)
                arcname = os.path.relpath(fpath, LOCAL_ROOT).replace('\\', '/')
                tar.add(fpath, arcname=arcname)
    buf.seek(0)
    return buf.read()


async def r(conn, cmd, timeout=120):
    res = await conn.run(cmd, check=False, timeout=timeout)
    return res.stdout.strip(), res.stderr.strip(), res.returncode

async def step(conn, label, cmd, timeout=120, show_err=True):
    print(f"\n  [{label}]")
    out, err, rc = await r(conn, cmd, timeout)
    if out: print("  " + "\n  ".join(out[-2000:].splitlines()))
    if err and (rc != 0) and show_err:
        print("  ERR: " + err[-400:])
    status = "OK" if rc == 0 else f"FAILED(rc={rc})"
    print(f"  → {status}")
    return rc == 0

async def sftp_write(sftp, remote_path, content: str):
    """Write a text string to a remote file via SFTP."""
    async with sftp.open(remote_path, 'w') as f:
        await f.write(content)


async def main():
    print(f"Connecting to {HOSTNAME} with key {KEY_PATH}...")
    conn = None
    for attempt in range(10):
        try:
            conn = await asyncssh.connect(
                HOSTNAME, port=22, username=USERNAME,
                client_keys=[KEY_PATH], known_hosts=None, connect_timeout=30,
                keepalive_interval=15, keepalive_count_max=10,
            )
            break
        except Exception as e:
            print(f"  Attempt {attempt+1} failed: {e}. Retrying in 15s...")
            await asyncio.sleep(15)
    if conn is None:
        print("Could not connect after 10 attempts.")
        return
    print("Connected!\n")

    # ── 1. Server check ────────────────────────────────────────────────────
    print("=" * 56)
    print("STEP 1/8  Server environment")
    print("=" * 56)
    out, _, _ = await r(conn,
        'cat /etc/os-release | grep PRETTY_NAME; '
        'python3 --version; '
        'nginx -v 2>&1; '
        'apache2 -v 2>&1 | head -1; '
        f'ls /www/wwwroot/ 2>/dev/null || echo "(no /www)"'
    )
    print(out)
    _, _, nginx_rc   = await r(conn, 'which nginx')
    _, _, apache_rc  = await r(conn, 'which apache2')
    has_nginx  = nginx_rc == 0
    has_apache = apache_rc == 0
    print(f"  nginx={has_nginx}  apache2={has_apache}")

    # ── 2. System packages ─────────────────────────────────────────────────
    print("\n" + "=" * 56)
    print("STEP 2/8  Install system packages")
    print("=" * 56)
    # Kill any stuck apt processes and remove locks
    await step(conn, "clear apt locks",
        "killall apt apt-get 2>/dev/null || true; "
        "rm -f /var/lib/apt/lists/lock /var/cache/apt/archives/lock /var/lib/dpkg/lock* 2>/dev/null || true; "
        "dpkg --configure -a 2>/dev/null || true",
        timeout=60, show_err=False)
    await step(conn, "apt-get update",
        "apt-get update 2>&1 | tail -5",
        timeout=600)
    extra = "" if has_nginx else " nginx"
    await step(conn,
        "install pkgs",
        f"DEBIAN_FRONTEND=noninteractive apt-get install -y -q "
        f"python3 python3-pip python3-dev curl wget{extra} "
        f"certbot python3-certbot-nginx 2>&1 | tail -30",
        timeout=600,
    )

    # ── 3. Python packages ─────────────────────────────────────────────────
    print("\n" + "=" * 56)
    print("STEP 3/8  Python dependencies")
    print("=" * 56)
    await step(conn, "pip install",
        "pip3 install -q -i https://pypi.tuna.tsinghua.edu.cn/simple "
        "pymysql requests openpyxl pillow aiohttp xlrd python-dateutil 2>&1 | tail -15",
        timeout=600,
    )

    # ── 4. Upload project ──────────────────────────────────────────────────
    print("\n" + "=" * 56)
    print("STEP 4/8  Upload project files")
    print("=" * 56)

    await step(conn, "mkdir deploy dir", f"mkdir -p {DEPLOY_DIR}")

    print("  Building local tarball...")
    tardata = make_tarball()
    print(f"  Size: {len(tardata)/1024:.0f} KB")

    # Save to temp file for upload
    tmp = tempfile.NamedTemporaryFile(suffix='.tar.gz', delete=False)
    tmp.write(tardata)
    tmp.close()

    print("  Uploading via base64 SSH exec (avoids SFTP VPN issues)...")
    import base64
    remote_tar = f"{DEPLOY_DIR}/_upload.tar.gz"
    # Clear any previous partial upload
    await conn.run(f"rm -f {remote_tar}", check=False)

    CHUNK = 32 * 1024  # 32 KB raw = ~44 KB base64 per command
    total_chunks = (len(tardata) + CHUNK - 1) // CHUNK
    for i in range(total_chunks):
        chunk = tardata[i*CHUNK:(i+1)*CHUNK]
        b64 = base64.b64encode(chunk).decode('ascii')
        cmd = f"echo '{b64}' | base64 -d >> {remote_tar}"
        res = await conn.run(cmd, check=False, timeout=30)
        if res.returncode != 0:
            print(f"  Chunk {i+1}/{total_chunks} FAILED: {res.stderr}")
            break
        if (i+1) % 20 == 0 or i+1 == total_chunks:
            print(f"  {(i+1)*CHUNK//1024} KB / {len(tardata)//1024} KB ({i+1}/{total_chunks})")

    os.unlink(tmp.name)
    # Verify remote file size
    out2, _, _ = await r(conn, f"wc -c < {remote_tar}")
    print(f"  Remote file size: {out2} bytes (expected: {len(tardata)})")
    print("  Upload complete.")

    await step(conn, "extract",
        f"cd {DEPLOY_DIR} && tar -xzf _upload.tar.gz && rm _upload.tar.gz")
    await step(conn, "permissions",
        f"chmod -R 755 {DEPLOY_DIR}; "
        f"chmod 600 {DEPLOY_DIR}/wb_config.json 2>/dev/null || true")
    await step(conn, "verify",
        f"ls {DEPLOY_DIR}/wbweb/api_server.py && echo 'api_server.py OK'")

    # ── 5. Systemd service ─────────────────────────────────────────────────
    print("\n" + "=" * 56)
    print("STEP 5/8  Systemd service")
    print("=" * 56)

    service_content = f"""[Unit]
Description=WB ERP Web Service
After=network.target

[Service]
Type=simple
WorkingDirectory={DEPLOY_DIR}
ExecStart=/usr/bin/python3 {DEPLOY_DIR}/wbweb/api_server.py
Environment=WB_WEB_PORT={PORT}
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
"""
    async with conn.start_sftp_client() as sftp:
        await sftp_write(sftp, '/etc/systemd/system/wb-web.service', service_content)
    print("  Service file written.")

    await step(conn, "systemctl daemon-reload", "systemctl daemon-reload")
    await step(conn, "enable + start",
        "systemctl enable wb-web.service && systemctl restart wb-web.service")
    await asyncio.sleep(4)
    await step(conn, "service status",
        "systemctl status wb-web.service --no-pager | head -12")
    await step(conn, "check port",
        f"ss -tlnp | grep {PORT} || echo 'port {PORT} not yet listening'")
    out, _, _ = await r(conn,
        f"curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:{PORT}/ 2>/dev/null")
    print(f"  Local HTTP test: {out or 'no response'}")

    # ── 6. Nginx ───────────────────────────────────────────────────────────
    print("\n" + "=" * 56)
    print("STEP 6/8  Nginx configuration")
    print("=" * 56)

    if has_apache:
        await step(conn, "stop apache", "systemctl stop apache2; systemctl disable apache2", show_err=False)

    # HTTP-only config first (needed for certbot ACME challenge)
    nginx_http = f"""server {{
    listen 80;
    server_name {DOMAIN};
    root /var/www/html;

    location /.well-known/acme-challenge/ {{
        root /var/www/html;
    }}

    location / {{
        proxy_pass http://127.0.0.1:{PORT};
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 120;
        client_max_body_size 200m;
    }}
}}
"""
    conf_path = f"/etc/nginx/sites-available/{DOMAIN}"
    async with conn.start_sftp_client() as sftp:
        await sftp_write(sftp, conf_path, nginx_http)

    await step(conn, "enable site",
        f"ln -sf {conf_path} /etc/nginx/sites-enabled/{DOMAIN}")
    await step(conn, "disable default",
        "rm -f /etc/nginx/sites-enabled/default", show_err=False)
    await step(conn, "nginx -t", "nginx -t 2>&1")
    await step(conn, "nginx restart",
        "systemctl enable nginx && systemctl restart nginx")
    await asyncio.sleep(2)

    out, _, _ = await r(conn, f"curl -s -o /dev/null -w '%{{http_code}}' http://{DOMAIN}/ 2>/dev/null || echo 'DNS not resolved yet'")
    print(f"  HTTP test {DOMAIN}: {out}")

    # ── 7. SSL certificate ─────────────────────────────────────────────────
    print("\n" + "=" * 56)
    print("STEP 7/8  SSL certificate (Let's Encrypt)")
    print("=" * 56)
    print("  Running certbot (may take ~60s)...")
    out, err, rc = await r(conn,
        f"certbot --nginx -d {DOMAIN} --non-interactive --agree-tos "
        f"--email admin@tejiaapi.com --redirect 2>&1",
        timeout=120,
    )
    print(out[-2000:] if out else '')
    if err and rc != 0: print("  ERR:", err[-300:])

    if rc == 0:
        print("\n  SSL cert obtained! Reloading nginx...")
        await step(conn, "nginx reload", "systemctl reload nginx")
    else:
        print("\n  SSL cert failed (DNS may not have propagated yet).")
        print(f"  Run manually later: certbot --nginx -d {DOMAIN}")

    # ── 8. Final check ─────────────────────────────────────────────────────
    print("\n" + "=" * 56)
    print("STEP 8/8  Final status")
    print("=" * 56)
    await step(conn, "wb-web",
        "systemctl status wb-web.service --no-pager | head -6")
    await step(conn, "nginx",
        "systemctl status nginx --no-pager | head -4")
    await step(conn, "ports",
        "ss -tlnp | grep -E ':80 |:443 |:8765'")

    print("\n" + "=" * 56)
    print("DEPLOYMENT DONE")
    print(f"  → http://{DOMAIN}/collected-products.html")
    print(f"  → https://{DOMAIN}/collected-products.html  (after SSL)")
    print("=" * 56)

    conn.close()


asyncio.run(main())
