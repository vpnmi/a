"""通过 SSH 拉 gateway admin 全部 platforms + models 数据, 生成本地 HTML 报表.
不需要公网入口, 不需要 SSH tunnel. 直接看本地 HTML 文件即可."""
import io, sys, json, paramiko, webbrowser, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect("130.94.30.195", username="root", password="Vpn@070809", timeout=30)


def fetch_json(label, cmd):
    print(f"[+] {label}", flush=True)
    _, out, _ = ssh.exec_command(cmd, get_pty=True, timeout=30)
    raw = out.read().decode(errors="replace").strip()
    try: return json.loads(raw)
    except Exception as e:
        print(f"  [err] parse fail: {e}\n  raw: {raw[:300]}")
        return None


# 通过容器内 curl 调 gateway admin API (需要 admin token, 但内网调直接通过)
# 直接 SQL 更稳, 不依赖 admin token 拿什么
plat_sql = (
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -B -e "
    "\"SELECT JSON_OBJECT('platforms', JSON_ARRAYAGG(JSON_OBJECT("
    "'code',code, 'display_name',display_name, 'enabled',enabled, "
    "'monthly_price_cents',monthly_price_cents, 'daily_cost_cents',daily_cost_cents, "
    "'upstream_url',upstream_url, 'upstream_key_set',upstream_key IS NOT NULL))) "
    "FROM platforms\""
)
mod_sql = (
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -B -e "
    "\"SELECT JSON_OBJECT('models', JSON_ARRAYAGG(JSON_OBJECT("
    "'model_code',model_code, 'platform_code',platform_code, 'type',type, "
    "'display_name',display_name, 'enabled',enabled, 'sort_order',sort_order))) "
    "FROM model_pricing ORDER BY platform_code, sort_order\""
)
usr_sql = (
    "MYSQL_PWD=cahttejiaapi mysql -uchat chat -B -e "
    "\"SELECT JSON_OBJECT('balances', JSON_ARRAYAGG(JSON_OBJECT("
    "'user_id',user_id, 'platform',platform, 'balance_cents',balance_cents, "
    "'total_recharged_cents',total_recharged_cents))) "
    "FROM user_platform_balance WHERE total_recharged_cents > 0\""
)

# 用容器跑 (有些 mysql 客户端在 host 没装)
def via_docker(sql_cmd):
    return f"docker exec aizh-mysql sh -c {json.dumps(sql_cmd)} 2>&1 | tail -1"

# 直接 host 跑
plats_data = fetch_json("拉 platforms", plat_sql + " 2>/dev/null | tail -1")
mods_data = fetch_json("拉 models", mod_sql + " 2>/dev/null | tail -1")
usrs_data = fetch_json("拉 user balances", usr_sql + " 2>/dev/null | tail -1")
ssh.close()

plats = plats_data.get("platforms", []) if plats_data else []
mods = mods_data.get("models", []) if mods_data else []
usrs = usrs_data.get("balances", []) if usrs_data else []

# 生成 HTML
html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>Gateway Admin · 数据快照 (本地查看)</title>
<style>
* {{ box-sizing:border-box; margin:0; padding:0; font-family:-apple-system,"PingFang SC",sans-serif; }}
body {{ background:#f5f6fa; padding:20px; max-width:1400px; margin:0 auto; }}
h1 {{ font-size:22px; margin-bottom:6px; }}
.sub {{ color:#666; font-size:13px; margin-bottom:20px; }}
.card {{ background:#fff; padding:18px; border-radius:8px; box-shadow:0 1px 3px rgba(0,0,0,.06); margin-bottom:16px; }}
.card h2 {{ font-size:16px; margin-bottom:12px; color:#1f2937; }}
table {{ width:100%; border-collapse:collapse; font-size:13px; }}
th, td {{ padding:8px 10px; text-align:left; border-bottom:1px solid #f0f0f0; vertical-align:middle; }}
th {{ background:#f9fafb; font-weight:600; color:#4b5563; font-size:12px; }}
tr:hover td {{ background:#fafafa; }}
.tag {{ display:inline-block; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:500; }}
.tag.gemini {{ background:#dbeafe; color:#1e40af; }}
.tag.grok {{ background:#fef3c7; color:#92400e; }}
.tag.claude {{ background:#ede9fe; color:#5b21b6; }}
.tag.openai {{ background:#d1fae5; color:#065f46; }}
.tag.null {{ background:#f3f4f6; color:#6b7280; }}
.tag.text {{ background:#e0f2fe; color:#075985; }}
.tag.image {{ background:#fce7f3; color:#9f1239; }}
.tag.video {{ background:#fef3c7; color:#92400e; }}
.tag.audio {{ background:#ddd6fe; color:#5b21b6; }}
.disabled {{ opacity:0.45; }}
.upstream-url {{ font-family:ui-monospace,monospace; font-size:11px; color:#0369a1; }}
.empty {{ color:#9ca3af; }}
.stat {{ display:inline-block; padding:6px 12px; background:#fff; border:1px solid #e5e7eb; border-radius:6px; font-size:12px; margin-right:8px; }}
.stat b {{ color:#4f46e5; font-size:14px; }}
.muted {{ color:#9ca3af; font-size:11px; }}
.status-ok {{ color:#065f46; font-weight:600; }}
.status-off {{ color:#9ca3af; }}
</style></head><body>

<h1>🏢 Gateway 管理后台 · 数据快照</h1>
<div class="sub">从 chat MySQL 库实时拉取 · 修改请走 admin UI (SSH tunnel) 或 SQL · 生成时间: <span id="ts"></span></div>

<div class="card">
  <h2>📊 总览</h2>
  <span class="stat">平台总数 <b>{len(plats)}</b></span>
  <span class="stat">模型总数 <b>{len(mods)}</b></span>
  <span class="stat">启用模型 <b>{sum(1 for m in mods if m.get('enabled'))}</b></span>
  <span class="stat">已激活用户(余额>0) <b>{len(usrs)}</b></span>
</div>

<div class="card">
  <h2>🌐 平台 (含 直连上游 配置)</h2>
  <table>
    <thead><tr>
      <th>code</th><th>显示名</th><th>启用</th><th>月价</th><th>日费</th>
      <th>路由方式</th><th>upstream_url</th><th>key</th>
    </tr></thead>
    <tbody>
"""
for p in plats:
    cls = '' if p.get('enabled') else 'disabled'
    upstream = p.get('upstream_url') or ''
    route_tag = ('<span class="status-ok">✓ 直连上游</span>' if upstream
                 else '<span class="status-off">→ 走 newapi</span>')
    html += f"""      <tr class="{cls}">
        <td><span class="tag {p['code']}">{p['code']}</span></td>
        <td>{p['display_name']}</td>
        <td>{'✓' if p.get('enabled') else '✗'}</td>
        <td>¥{(p.get('monthly_price_cents') or 0)/100:.2f}</td>
        <td>¥{(p.get('daily_cost_cents') or 0)/100:.2f}</td>
        <td>{route_tag}</td>
        <td class="upstream-url">{upstream or '<span class="empty">(空)</span>'}</td>
        <td>{'🔑 已配' if p.get('upstream_key_set') else '<span class="empty">-</span>'}</td>
      </tr>
"""

# 模型分组按平台
plat_groups = {}
for m in mods:
    pc = m.get('platform_code') or 'NULL'
    plat_groups.setdefault(pc, []).append(m)

html += "</tbody></table></div>"

for pc in sorted(plat_groups.keys()):
    rows = plat_groups[pc]
    enabled_n = sum(1 for m in rows if m.get('enabled'))
    html += f"""
<div class="card">
  <h2><span class="tag {pc if pc != 'NULL' else 'null'}">{pc}</span> 模型清单 ({enabled_n}/{len(rows)} 启用)</h2>
  <table>
    <thead><tr>
      <th>排序</th><th>model_code (调用 ID)</th><th>display_name</th><th>type</th><th>启用</th>
    </tr></thead>
    <tbody>
"""
    for m in sorted(rows, key=lambda x: (x.get('sort_order') or 0, x.get('model_code') or '')):
        cls = '' if m.get('enabled') else 'disabled'
        typ = m.get('type') or 'text'
        html += f"""      <tr class="{cls}">
        <td>{m.get('sort_order') or 0}</td>
        <td><code>{m.get('model_code')}</code></td>
        <td>{m.get('display_name') or '<span class="empty">(无)</span>'}</td>
        <td><span class="tag {typ}">{typ}</span></td>
        <td>{'✓' if m.get('enabled') else '<span class="empty">-</span>'}</td>
      </tr>
"""
    html += "</tbody></table></div>"

html += f"""
<div class="card">
  <h2>👥 已激活用户余额 (total_recharged_cents > 0, 即"曾经付过钱"的)</h2>
  <table>
    <thead><tr><th>user_id</th><th>平台</th><th>当前余额</th><th>累计充值</th></tr></thead>
    <tbody>
"""
for u in usrs[:50]:
    html += f"""      <tr>
        <td><code>{u['user_id'][:8]}...</code></td>
        <td><span class="tag {u['platform']}">{u['platform']}</span></td>
        <td>¥{(u.get('balance_cents') or 0)/100:.2f}</td>
        <td>¥{(u.get('total_recharged_cents') or 0)/100:.2f}</td>
      </tr>
"""
html += f"""    </tbody></table>
  <div class="muted" style="margin-top:8px;">显示前 50 条 (共 {len(usrs)} 条)</div>
</div>

<script>document.getElementById('ts').textContent = new Date().toLocaleString('zh-CN');</script>
</body></html>
"""

OUT = r"c:\Users\li\Desktop\curosr\cs2\gateway\_gateway_admin_snapshot.html"
with open(OUT, "w", encoding="utf-8") as f: f.write(html)
print(f"\n✅ 写入 {OUT}")
print(f"   平台 {len(plats)} 个, 模型 {len(mods)} 个 (启用 {sum(1 for m in mods if m.get('enabled'))} 个), 激活用户 {len(usrs)} 个")
print("\n[*] 自动用浏览器打开...")
webbrowser.open("file:///" + OUT.replace("\\", "/"))
