# 服务器部署指南 — kf.tejiaapi.com

## 🎯 目标

把 FastGPT 全套(14 容器)装到 `130.94.30.195` 服务器,
对外通过 `https://kf.tejiaapi.com` 访问,多店铺都连同一个站。

---

## 📋 前置检查(在服务器上做)

确保:
- ✅ Ubuntu / Debian 系统(脚本走 apt-get)
- ✅ 至少 4GB RAM,40GB 磁盘可用
- ✅ DNS `kf.tejiaapi.com` 真解析到 `130.94.30.195`(用 `dig kf.tejiaapi.com @8.8.8.8` 验)
- ✅ 80 / 443 端口对外开放(Let's Encrypt 验证 + HTTPS 流量)

## 🚀 部署步骤

### 1. 把 deploy 脚本上传到服务器

**方式 A(从 Windows 本地)**:
```powershell
scp c:\Users\li\Desktop\curosr\qianiu\deploy\server-setup.sh root@130.94.30.195:/root/
```

**方式 B(直接 SSH 在服务器上 paste)**:
SSH 上去,然后:
```bash
nano /root/server-setup.sh
# 粘贴脚本全部内容,Ctrl+O 保存,Ctrl+X 退出
```

### 2. SSH 上服务器跑脚本

```bash
ssh root@130.94.30.195
chmod +x /root/server-setup.sh
bash /root/server-setup.sh 2>&1 | tee /root/deploy.log
```

整个流程 ~10-20 分钟(看网速):
- 1-2 分钟:装 Docker
- 5-10 分钟:拉 14 个 FastGPT 镜像
- 1 分钟:容器启动
- 30 秒:Let's Encrypt 拿证书
- 30 秒:防火墙

### 3. 看终端输出的凭证

脚本最后会打印:
```
═══════════════════════════════════════════════════════════════
              FastGPT 部署完成
═══════════════════════════════════════════════════════════════

访问地址:  https://kf.tejiaapi.com

默认账号:
  用户: root
  密码: <随机生成 24 位>

所有强密码: cat /opt/fastgpt/.env
```

**保存好这些凭证!** `.env` 含 12+ 个 token,泄露 = 别人控你 KB。

---

## 🔐 部署完成后的 5 件事(必做)

### 1. 改 SSH root 密码
你之前发我的密码已经流过聊天 = 公开。立刻改:
```bash
passwd
# 输入新密码
```

### 2. 关掉 SSH 密码登录(改用 key)

在本地生成 key:
```bash
ssh-keygen -t ed25519 -C "qianniu-deploy"   # 一路回车
ssh-copy-id root@130.94.30.195               # 一次密码,之后免密
```

服务器关密码登录:
```bash
sed -i 's/^#*PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
systemctl restart sshd
```

### 3. 改 FastGPT 弱默认 cookie

打开 `https://kf.tejiaapi.com`,用脚本输出的 root 密码登录。
立刻改:**头像 → 账号设置 → 修改密码**

### 4. 备份 `.env`

```bash
scp root@130.94.30.195:/opt/fastgpt/.env ~/Desktop/fastgpt-secrets.env
```
存到密码管理器(1Password / Bitwarden)。

### 5. 更新本地吸附栏 provider 指向

脚本部署后,本地 sidebar 还在指 `localhost:3300`(你 Win 本地的 FastGPT)。改:

吸附栏 ⚙ 设置 → AI Provider → 编辑 `FastGPT-从玉旗舰店`:
```
Base URL: https://kf.tejiaapi.com/api/v1
API Key:  ← 在 https://kf.tejiaapi.com 应用 → API 访问 重新生成,贴这里
```

---

## 🔧 日常运维

### 看服务状态
```bash
cd /opt/fastgpt
docker compose ps
```

### 看日志
```bash
docker compose logs -f fastgpt-app
```

### 重启
```bash
docker compose restart
```

### 升级 FastGPT
```bash
cd /opt/fastgpt
docker compose pull
docker compose up -d
```

### 备份数据
```bash
tar czf /root/fastgpt-backup-$(date +%Y%m%d).tar.gz /opt/fastgpt
```

---

## 🆘 常见问题

### Let's Encrypt 失败

通常是 DNS 没真解析到本机 OR 80 端口被防火墙挡。检查:
```bash
dig kf.tejiaapi.com @8.8.8.8     # 期望解析到 130.94.30.195
curl http://kf.tejiaapi.com         # 能通就说明 80 开
ufw status                          # 看防火墙
```

确认 OK 后:
```bash
certbot --nginx -d kf.tejiaapi.com -m admin@tejiaapi.com --agree-tos
```

### 内存不够

14 个容器最低 4GB,推荐 8GB。看用量:
```bash
docker stats --no-stream
free -h
```

不够就加 swap:
```bash
fallocate -l 4G /swapfile
chmod 600 /swapfile
mkswap /swapfile
swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
```

### 某容器频繁重启

```bash
docker compose ps                       # 看哪个 restarting
docker compose logs --tail 50 <name>    # 看具体错
```

---

## 📞 接入多店铺

部署完后,**所有店铺的吸附栏**都改 AI Provider 指向 `https://kf.tejiaapi.com/api/v1`。

每个店可以:
- 共用同一个 FastGPT App(简单)
- 或在 FastGPT 建多个 App(每店一个 prompt + KB 隔离)

后者推荐 — 在 FastGPT:
1. 复制 千牛客服 - 从玉旗舰店 应用 → 改名 千牛客服 - 别的店
2. 改 prompt + 关联该店专属 KB
3. 拿新 API key
4. 给那个店的 sidebar 配 这个 API key
