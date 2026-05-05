# FastGPT 部署指引(本地 docker)

千牛 AI 客服项目混合架构 —— **FastGPT 干 KB / RAG / Prompt 编排,我们干千牛连接器**。

## 🎯 一次性安装(Win11 + Docker Desktop)

### 1. 装 Docker Desktop(已装跳过)

下载:<https://www.docker.com/products/docker-desktop/> · 装完启动 · 系统托盘看到鲸鱼图标 = OK。

### 2. 拉 FastGPT 镜像 + 起服务

打开 PowerShell:

```powershell
mkdir C:\fastgpt
cd C:\fastgpt

# FastGPT 官方 docker-compose(pgvector 向量库版本,中等配置 8G 内存够用)
curl.exe -O https://raw.githubusercontent.com/labring/FastGPT/main/deploy/docker/docker-compose-pgvector.yml
Rename-Item docker-compose-pgvector.yml docker-compose.yml

# 应用层默认配置
mkdir config
curl.exe -o config/config.json https://raw.githubusercontent.com/labring/FastGPT/main/projects/app/data/config.json

# 拉镜像 + 后台启动
docker compose pull
docker compose up -d
```

> 国内拉镜像慢的话,用阿里云镜像源:Docker Desktop → Settings → Docker Engine → 加 `"registry-mirrors": ["https://docker.mirrors.ustc.edu.cn"]`,重启。

启动后 ~30 秒访问:**http://localhost:3000**

默认账号:`root` / 密码:`1234`

### 3. 在 FastGPT 里建一个客服 App

1. 登录 → 左侧 [应用] → [+ 新建] → 选「简易模板 / 知识库 + 对话」
2. 起名比如「从玉服务旗舰店客服」
3. 在 [关联知识库] 里点 [+] → 创建知识库 → 上传你的:
   - 商品 FAQ Excel / PDF
   - 退款政策文档
   - 商品介绍页面截图
   - 历史好的客服对话(导出成 txt)
4. 等待 FastGPT 自动 chunk + 向量化(进度条)
5. 在 App 配置里写 prompt(角色 + 规则 + 输出格式 —— 把我们之前在 sidebar 里写的搬过来)
6. **打开「外部使用」→ 「API 访问」→ 复制 `apikey`**(以 `fastgpt-` 开头)
7. 应用 ID 在浏览器地址栏拿:`/app/detail?appId=xxxxxxxx` 那串 `xxxxxxxx`

### 4. 配置吸附栏 AI Provider 指向 FastGPT

打开吸附栏 → ⚙ 设置 → AI Provider → ➕ 添加 Provider:

| 字段 | 值 |
|---|---|
| **预设** | (自定义) |
| **名称** | `FastGPT-从玉服务` |
| **Base URL** | `http://localhost:3000/api/v1` |
| **API Key** | `fastgpt-xxxxxxxxxxxxxxxxxx`(刚才复制的) |
| **Model** | (留空 / 或写 `gpt-4o-mini` —— FastGPT 内部按 App 配置的模型,这里 model 名只是占位) |

点 [🧪 测试连接] —— 应该几秒内返回 `OK`。Save → 该 provider 自动激活。

### 5. 验证整链路

1. 吸附栏 [💬 待回复] 选一个买家
2. 在回复区点 **[🤖 AI 草稿]**(下一步实现)
3. AI 通过 FastGPT(自动用你 KB 里的内容)生成回复 → 填进输入框
4. 你审一下 → 发送

---

## 🔄 日常使用

| 操作 | 在哪做 |
|---|---|
| **加新商品 FAQ / 政策文档** | FastGPT 网页 → 知识库 → 上传 |
| **改 prompt(语气/规则)** | FastGPT 网页 → App → 编辑 prompt |
| **试调试效果** | FastGPT 网页 → App → 测试聊天框(直接对话,不发千牛) |
| **千牛入站 → 接入 AI** | 我们的吸附栏 → AI 草稿 / AI 直发 |
| **加店铺业务字段(SKU 关键字 / 淘宝 item_id)** | 我们的吸附栏 → 📚 知识库 → 商品树 |

## 🛑 停止 / 重启 / 备份

```powershell
cd C:\fastgpt

# 停止
docker compose down

# 重启
docker compose up -d

# 备份(数据卷在 C:\fastgpt 子目录下)
# 完整备份就备份整个 C:\fastgpt 文件夹
```

## ⚠ 资源消耗

- 内存:常驻 ~3-4GB(FastGPT + Postgres + MongoDB)
- 磁盘:~5GB 镜像 + 知识库数据(看你上传多少)
- CPU:idle 时 <5%,推理 burst 上去

## 📚 参考

- [FastGPT 官方部署文档](https://doc.fastgpt.io/zh/docs/development/docker/)
- [API 接入指南](https://doc.fastgpt.io/zh/docs/development/openapi/)
- [GitHub Repo](https://github.com/labring/FastGPT)
