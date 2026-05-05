# Gateway 自测手册

Gateway 监听在 VPS 的 `127.0.0.1:9000`，没暴露公网。所有测试**在 VPS shell 里跑** `curl` 即可。

```bash
ssh root@130.94.30.195
```

## 凭据

```bash
# 复制下面整段到 SSH 终端，一次性导入环境变量
export ADMIN_TOKEN='AxdgdxoF6bnnC_bv9dozmKf3bhCSgoMtvJiZtC5ZcQI'
export TRUST_TOKEN='oA78FKM-GviDeRnOoauaShRZNWnNkljpRUYK8KskPYA'
export GW='http://127.0.0.1:9000'

# 测试码（已写入数据库，3 张）
export CODE_GROK='GROK-TZSH-FZD2-4NT6-WAXE'      # ¥10
export CODE_GEMINI='GEMINI-4H4E-FEZ5-MAYL-6CSG'  # ¥19
export CODE_CLAUDE='CLAUDE-4HY9-LBY2-M4FT-XNKF'  # ¥30

# 假装一个测试用户 ID（生产时这是 OpenWebUI 的真实 user_id）
export TEST_USER='alice-test-001'
```

---

## 测试 1：健康检查 / 公开端点（无需鉴权）

```bash
# 网关存活
curl -sS $GW/health

# 平台列表（公开）
curl -sS $GW/platforms | python3 -m json.tool
```

预期：`{"status":"ok"}`，平台列表 4 个（grok/gemini/claude/openai）。

---

## 测试 2：未充值用户

```bash
# 看 alice 的状态（什么都没充）
curl -sS $GW/me \
  -H "Authorization: Bearer $TRUST_TOKEN" \
  -H "X-OpenWebUI-User-Id: $TEST_USER" | python3 -m json.tool

# 看 alice 的可见模型（应该 0 个）
curl -sS $GW/v1/models \
  -H "Authorization: Bearer $TRUST_TOKEN" \
  -H "X-OpenWebUI-User-Id: $TEST_USER" | python3 -m json.tool

# 直接尝试调用（应该 402 余额不足）
curl -sS -X POST $GW/v1/chat/completions \
  -H "Authorization: Bearer $TRUST_TOKEN" \
  -H "X-OpenWebUI-User-Id: $TEST_USER" \
  -H "Content-Type: application/json" \
  -d '{"model":"grok-4.20-0309","messages":[{"role":"user","content":"hi"}]}' | python3 -m json.tool
```

预期：`/me` 4 个平台，余额都是 0；`/v1/models` 空数组；调用返回 402 `PLATFORM_INACTIVE`。

---

## 测试 3：兑换激活码

```bash
# 兑换 grok ¥10
curl -sS -X POST $GW/redeem \
  -H "Authorization: Bearer $TRUST_TOKEN" \
  -H "X-OpenWebUI-User-Id: $TEST_USER" \
  -H "Content-Type: application/json" \
  -d "{\"code\":\"$CODE_GROK\"}" | python3 -m json.tool
```

预期：`{"success":true,"platform":"grok","amount_cents":1000,"balance_after_cents":1000}`

```bash
# 同一码再兑一次（应该报 ALREADY_REDEEMED）
curl -sS -X POST $GW/redeem \
  -H "Authorization: Bearer $TRUST_TOKEN" \
  -H "X-OpenWebUI-User-Id: $TEST_USER" \
  -H "Content-Type: application/json" \
  -d "{\"code\":\"$CODE_GROK\"}" | python3 -m json.tool

# 不存在的码
curl -sS -X POST $GW/redeem \
  -H "Authorization: Bearer $TRUST_TOKEN" \
  -H "X-OpenWebUI-User-Id: $TEST_USER" \
  -d '{"code":"GROK-XXXX-XXXX-XXXX-XXXX"}' \
  -H "Content-Type: application/json" | python3 -m json.tool
```

预期：第一条 409，第二条 404。

---

## 测试 4：兑换后查状态

```bash
# 兑了 ¥10 grok 后看 alice
curl -sS $GW/me \
  -H "Authorization: Bearer $TRUST_TOKEN" \
  -H "X-OpenWebUI-User-Id: $TEST_USER" | python3 -m json.tool

# 看可见模型（应该 14 个 grok 模型）
curl -sS $GW/v1/models \
  -H "Authorization: Bearer $TRUST_TOKEN" \
  -H "X-OpenWebUI-User-Id: $TEST_USER" | python3 -c "import json,sys; d=json.load(sys.stdin); print(len(d['data']), 'models'); [print(' ', m['id']) for m in d['data']]"

# 看流水
curl -sS $GW/me/transactions \
  -H "Authorization: Bearer $TRUST_TOKEN" \
  -H "X-OpenWebUI-User-Id: $TEST_USER" | python3 -m json.tool
```

预期：grok 余额 1000 cents (¥10)，days_left=30，14 个模型可见，流水有 1 条 redeem +1000。

---

## 测试 5：兑换其他平台 + 多平台并存

```bash
curl -sS -X POST $GW/redeem -H "Authorization: Bearer $TRUST_TOKEN" -H "X-OpenWebUI-User-Id: $TEST_USER" -H "Content-Type: application/json" -d "{\"code\":\"$CODE_GEMINI\"}"
curl -sS -X POST $GW/redeem -H "Authorization: Bearer $TRUST_TOKEN" -H "X-OpenWebUI-User-Id: $TEST_USER" -H "Content-Type: application/json" -d "{\"code\":\"$CODE_CLAUDE\"}"

# 看现在的状态
curl -sS $GW/me -H "Authorization: Bearer $TRUST_TOKEN" -H "X-OpenWebUI-User-Id: $TEST_USER" | python3 -m json.tool
```

预期：4 个平台中 grok/gemini/claude 都有钱，OpenAI 还是 0。

---

## 测试 6：模拟调用聊天（**注意**：因为 newapi master key 没配，可能 502）

```bash
# 调一次 grok 文字
curl -sS -X POST $GW/v1/chat/completions \
  -H "Authorization: Bearer $TRUST_TOKEN" \
  -H "X-OpenWebUI-User-Id: $TEST_USER" \
  -H "Content-Type: application/json" \
  -d '{"model":"grok-4.20-0309","messages":[{"role":"user","content":"hi"}]}'
```

可能返回：
- 200 → newapi 路由 OK，上游 grok 返回（理想）
- 502 UPSTREAM_ERROR → newapi 拒绝（因为我们 NEWAPI_MASTER_KEY 没配）

如果是 502：不影响 gateway 本身，只是接 newapi 那一段还需要配 master key。

调一次后再看 alice 状态（应该有 daily_charge -33 cents 流水，余额变成 967 cents）：

```bash
curl -sS $GW/me -H "Authorization: Bearer $TRUST_TOKEN" -H "X-OpenWebUI-User-Id: $TEST_USER" | python3 -m json.tool
```

如果上游 502 也会有 daily_charge（日费已扣），但没有套餐内 usage 记录。

---

## 测试 7：admin API

```bash
# Dashboard
curl -sS $GW/admin/dashboard -H "Authorization: Bearer $ADMIN_TOKEN" | python3 -m json.tool

# 看所有用户聚合余额
curl -sS $GW/admin/users -H "Authorization: Bearer $ADMIN_TOKEN" | python3 -m json.tool

# 看 alice 的详细
curl -sS "$GW/admin/users/$TEST_USER" -H "Authorization: Bearer $ADMIN_TOKEN" | python3 -m json.tool

# 列所有激活码
curl -sS "$GW/admin/codes?limit=20" -H "Authorization: Bearer $ADMIN_TOKEN" | python3 -m json.tool

# 给 alice 手动 +100 元 grok 余额
curl -sS -X POST "$GW/admin/users/$TEST_USER/adjust" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"platform":"grok","amount_cents":10000,"note":"客服补偿"}' | python3 -m json.tool

# 批量生成 5 张 ¥10 grok 码
curl -sS -X POST "$GW/admin/codes/batch" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"platform":"grok","amount_cents":1000,"count":5,"note":"淘宝-测试批次"}' | python3 -m json.tool

# 手动触发日扣费（生产是 0:00 自动）
curl -sS -X POST "$GW/admin/cron/run-daily-charge" \
  -H "Authorization: Bearer $ADMIN_TOKEN" | python3 -m json.tool
```

---

## 测试 8：清理 alice 测试数据

测完想清掉 alice 的痕迹：

```bash
MYSQL_PWD='cahttejiaapi' mysql -uchat chat <<EOF
DELETE FROM balance_transactions WHERE user_id='$TEST_USER';
DELETE FROM user_platform_balance WHERE user_id='$TEST_USER';
DELETE FROM activation_codes WHERE used_by_user_id='$TEST_USER';
EOF
```

---

## 看日志

```bash
# 实时
docker logs aizh-gateway -f

# 最近 50 行
docker logs aizh-gateway --tail 50
```

---

## 发现 bug 怎么改

1. 改本机代码 `c:\Users\li\Desktop\curosr\cs2\gateway\app\...`
2. 让我重新 build + 推 VPS + 重启容器
3. 重测

# 全部测试通过后

回我 "测试 OK"，我就执行 OpenWebUI 切换（把 chat 真实流量从 newapi 切到 gateway），从那一刻起所有用户必须充值才能聊天。
