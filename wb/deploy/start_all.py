import asyncio, asyncssh, os

KEY_PATH = os.path.expandvars(r'%USERPROFILE%\.ssh\bt_server')

async def main():
    conn = None
    for attempt in range(15):
        try:
            conn = await asyncssh.connect(
                '130.94.30.195', port=22, username='root',
                client_keys=[KEY_PATH], known_hosts=None,
                connect_timeout=30, keepalive_interval=10,
            )
            print(f"Connected (attempt {attempt+1})")
            break
        except Exception as e:
            print(f"  attempt {attempt+1} failed: {e}, retry 15s...")
            await asyncio.sleep(15)
    if not conn:
        print("Cannot connect"); return

    async def cmd(c, t=120):
        r = await conn.run(c, check=False, timeout=t)
        out = r.stdout.strip()
        err = r.stderr.strip()
        return out, err

    # ── 1. Apache ────────────────────────────────────────────────
    print("\n[1/6] Apache (httpd)...")
    out, err = await cmd("/www/server/apache/bin/httpd -t 2>&1 && systemctl restart httpd 2>&1 || /etc/init.d/httpd restart 2>&1", 30)
    print(out or err or "done")
    await asyncio.sleep(2)
    out, _ = await cmd("systemctl is-active httpd 2>/dev/null || echo unknown")
    print("  status:", out)

    # ── 2. Baota Panel ────────────────────────────────────────────
    print("\n[2/6] Baota BT-Panel...")
    out, err = await cmd("/etc/init.d/bt restart 2>&1 | tail -3", 20)
    print(out or err)

    # ── 3. Prune dead containers ──────────────────────────────────
    print("\n[3/6] Prune exited containers...")
    out, _ = await cmd("docker container prune -f 2>&1 | tail -3", 20)
    print(out)

    # ── 4. FastGPT ────────────────────────────────────────────────
    print("\n[4/6] FastGPT containers...")
    out, err = await cmd("cd /opt/fastgpt && docker compose up -d 2>&1 | tail -15", 180)
    print(out or err)

    # ── 5. aizhenghe (aizh-*) ─────────────────────────────────────
    print("\n[5/6] aizhenghe containers...")
    out, err = await cmd("cd /opt/ai-platform/aizhenghe && docker compose up -d 2>&1 | tail -15", 180)
    print(out or err)

    # ── 6. clove & webtoapi ───────────────────────────────────────
    print("\n[6/6] Other compose stacks...")
    out, err = await cmd("cd /opt/ai-platform/clove && docker compose up -d 2>&1 | tail -5", 60)
    print("clove:", out or err)
    out, err = await cmd("cd /opt/webtoapi && docker compose up -d 2>&1 | tail -5", 60)
    print("webtoapi:", out or err)

    # ── Wait & status ─────────────────────────────────────────────
    print("\nWaiting 15s for all services to initialize...")
    await asyncio.sleep(15)

    print("\n============================================================")
    print("FINAL STATUS")
    print("============================================================")

    print("\n[Apache]")
    out, _ = await cmd("systemctl is-active httpd; ss -tlnp | grep -E ':80 |:443 '", 10)
    print(out)

    print("\n[Baota BT-Panel]")
    out, _ = await cmd("ss -tlnp | grep 35581 | awk '{print $4, $6}'", 10)
    print(out or "35581 not listening!")

    print("\n[All Docker containers]")
    out, _ = await cmd("docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}'", 15)
    print(out)

    print("\n[Exited containers remaining]")
    out, _ = await cmd("docker ps -a --filter status=exited --format 'table {{.Names}}\\t{{.Status}}' 2>/dev/null", 10)
    print(out or "(none - all running!)")

    print("\n[All listening ports]")
    out, _ = await cmd("ss -tlnp | awk 'NR>1{print $4}' | sort -t: -k2 -n | uniq", 10)
    print(out)

    conn.close()
    print("\nDone. All services started.")

asyncio.run(main())
