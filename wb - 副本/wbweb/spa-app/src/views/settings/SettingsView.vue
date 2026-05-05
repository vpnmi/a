<template>
  <WbPageHeader title="全局设置" subtitle="账号信息、店铺 Token 与仓库同步">
    <template #actions>
      <button class="wb-btn wb-btn--default" @click="onLogout">
        <i class="fa fa-sign-out"></i> 退出登录
      </button>
    </template>
  </WbPageHeader>

  <!-- 用户信息 -->
  <WbCard title="账号信息">
    <template #extra>
      <span class="wb-badge" :class="session.isAdmin ? 'wb-badge--warning' : 'wb-badge--brand'">
        {{ session.isAdmin ? "超级管理员" : "普通用户" }}
      </span>
    </template>
    <div v-if="!session.user" class="wb-empty">
      <i class="fa fa-spinner fa-spin"></i>
      <div class="title">加载中…</div>
    </div>
    <div v-else class="wb-kv-grid">
      <div class="wb-kv-cell">
        <div class="k">用户 ID</div>
        <div class="v">{{ session.user.id ?? "—" }}</div>
      </div>
      <div class="wb-kv-cell">
        <div class="k">用户名</div>
        <div class="v">{{ session.user.username || "—" }}</div>
      </div>
      <div class="wb-kv-cell">
        <div class="k">昵称</div>
        <div class="v">{{ session.user.display_name || "—" }}</div>
      </div>
      <div class="wb-kv-cell">
        <div class="k">邮箱</div>
        <div class="v">{{ session.user.email || "—" }}</div>
      </div>
    </div>
  </WbCard>

  <!-- 已绑定店铺 -->
  <WbCard title="已绑定店铺" body-class="wb-card-body--flush" style="margin-top: 16px;">
    <template #extra>
      <button class="wb-btn wb-btn--default" :disabled="syncingAll" @click="onSyncAll">
        <i class="fa" :class="syncingAll ? 'fa-spinner fa-spin' : 'fa-refresh'"></i>
        同步所有店铺仓库
      </button>
    </template>

    <div v-if="syncMsg" class="wb-alert" :class="syncMsg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin: 16px 20px 0;">
      <i class="fa" :class="syncMsg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
      <span>{{ syncMsg.text }}</span>
    </div>

    <WbEmpty
      v-if="!shopsLoading && shops.length === 0"
      icon="shopping-bag"
      title="暂无绑定店铺"
      desc="请在下方粘贴 WB API Token 完成绑定"
    />
    <div v-else-if="shopsLoading" class="wb-empty">
      <i class="fa fa-spinner fa-spin"></i>
      <div class="title">加载中…</div>
    </div>
    <table v-else class="wb-table">
      <thead>
        <tr>
          <th>店铺名称</th>
          <th>注册公司主体</th>
          <th>店铺 ID (sid)</th>
          <th>Token 掩码</th>
          <th>绑定时间</th>
          <th style="width: 100px; text-align: right;">操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="s in shops" :key="s.id || s.seller_sid">
          <td><strong>{{ s.shop_name || "—" }}</strong></td>
          <td>{{ s.seller_company || s.registered_company || "—" }}</td>
          <td class="mono">{{ s.seller_sid || "—" }}</td>
          <td class="mono">{{ s.token_tail ? "…" + s.token_tail : "—" }}</td>
          <td>{{ fmtTime(s.created_at || s.updated_at) }}</td>
          <td style="text-align: right;">
            <button class="wb-btn wb-btn--ghost wb-btn--sm" :disabled="syncingSid === s.seller_sid" @click="onSyncOne(s)">
              <i class="fa" :class="syncingSid === s.seller_sid ? 'fa-spinner fa-spin' : 'fa-refresh'"></i>
              同步
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </WbCard>

  <!-- 添加 / 更新店铺 -->
  <WbCard title="添加或更新店铺" style="margin-top: 16px;">
    <template #title>
      <h3 class="wb-card-title">
        <i class="fa fa-plus-circle" style="color: var(--wb2-brand); margin-right: 6px;"></i>
        添加或更新店铺
      </h3>
    </template>
    <p style="font-size: 13px; color: var(--wb2-text-3); margin: 0 0 14px;">
      粘贴 Wildberries <strong>API Token</strong>,点击"验证并保存"后会先调用 <code class="mono">seller-info</code> 拉店铺信息,
      通过后写入数据库并自动同步仓库列表。同一个 Token 再次提交会覆盖原纪录。
    </p>

    <label class="wb-label" for="wb-token-input">WB API Token</label>
    <textarea
      id="wb-token-input"
      v-model="form.token"
      class="wb-input mono"
      rows="4"
      placeholder="粘贴 Token,例如 eyJhbGciOiJFUzI1NiIs... 或 ApiKey..."
      autocomplete="off"
      spellcheck="false"
    />

    <div v-if="form.seller" class="wb-seller-preview">
      <div class="wb-badge wb-badge--success" style="margin-bottom: 10px;">
        <i class="fa fa-check"></i> Token 校验通过
      </div>
      <div class="wb-kv-grid">
        <div v-for="(v, k) in sellerDisplayFields" :key="k" class="wb-kv-cell">
          <div class="k">{{ zhLabel(k) }}</div>
          <div class="v mono">{{ v }}</div>
        </div>
      </div>
    </div>

    <div v-if="form.error" class="wb-alert wb-alert--danger" style="margin-top: 12px;">
      <i class="fa fa-exclamation-circle"></i>
      <span>{{ form.error }}</span>
    </div>
    <div v-if="form.success" class="wb-alert wb-alert--success" style="margin-top: 12px;">
      <i class="fa fa-check-circle"></i>
      <span>{{ form.success }}</span>
    </div>

    <div style="display: flex; gap: 8px; margin-top: 14px; flex-wrap: wrap;">
      <button class="wb-btn wb-btn--default" :disabled="form.verifying || !form.token.trim()" @click="onVerify">
        <i class="fa" :class="form.verifying ? 'fa-spinner fa-spin' : 'fa-search'"></i>
        验证 Token
      </button>
      <button
        class="wb-btn wb-btn--primary"
        :disabled="form.saving || !form.token.trim()"
        @click="onSave"
      >
        <i class="fa" :class="form.saving ? 'fa-spinner fa-spin' : 'fa-save'"></i>
        {{ form.saving ? "保存中…" : "验证并保存" }}
      </button>
      <button class="wb-btn wb-btn--ghost" @click="resetForm">
        <i class="fa fa-times"></i> 清空
      </button>
    </div>
  </WbCard>
</template>

<script setup>
import { reactive, ref, computed, onMounted } from "vue";
import { useRouter } from "vue-router";
import { useSessionStore } from "../../stores/session";
import { useShopStore } from "../../stores/shop";
import { http } from "../../api/http";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";
import WbEmpty from "../../components/WbEmpty.vue";

const router = useRouter();
const session = useSessionStore();
const shopStore = useShopStore();

const shops = ref([]);
const shopsLoading = ref(false);
const syncingAll = ref(false);
const syncingSid = ref("");
const syncMsg = ref(null);

const form = reactive({
  token: "",
  seller: null,
  verifying: false,
  saving: false,
  error: "",
  success: "",
});

const sellerDisplayFields = computed(() => {
  if (!form.seller) return {};
  const keys = Object.keys(form.seller).sort((a, b) => {
    if (a === "sid") return -1;
    if (b === "sid") return 1;
    return a.localeCompare(b);
  });
  const out = {};
  for (const k of keys) {
    const v = form.seller[k];
    if (v == null) continue;
    out[k] = typeof v === "object" ? JSON.stringify(v) : String(v);
  }
  return out;
});

function zhLabel(k) {
  if (k === "sid" || k === "SID") return "店铺 ID (sid)";
  if (k === "name") return "注册公司主体";
  if (k === "tradeMark") return "商标/店铺名";
  return k;
}

function fmtTime(t) {
  if (!t) return "—";
  try {
    const d = new Date(t);
    if (isNaN(d.getTime())) return String(t);
    return d.toLocaleString("zh-CN", { hour12: false });
  } catch (e) {
    return String(t);
  }
}

async function loadShops() {
  shopsLoading.value = true;
  try {
    const data = await http.get("/api/user/shops");
    shops.value = (data && data.shops) || [];
  } catch (e) {
    if (e.status === 401) router.replace({ name: "login" });
  } finally {
    shopsLoading.value = false;
  }
}

async function onSyncAll() {
  syncingAll.value = true;
  syncMsg.value = null;
  try {
    let ok = 0;
    let fail = 0;
    for (const s of shops.value) {
      if (!s.seller_sid) continue;
      try {
        await http.post("/api/user/shops/warehouses-sync", { seller_sid: s.seller_sid });
        ok++;
      } catch (e) {
        fail++;
      }
    }
    syncMsg.value = { err: fail > 0 && ok === 0, text: `同步完成:成功 ${ok} 间,失败 ${fail} 间` };
    await shopStore.loadShops({ force: true });
  } finally {
    syncingAll.value = false;
  }
}

async function onSyncOne(s) {
  syncingSid.value = s.seller_sid;
  syncMsg.value = null;
  try {
    await http.post("/api/user/shops/warehouses-sync", { seller_sid: s.seller_sid });
    syncMsg.value = { err: false, text: `已同步:${s.shop_name || s.seller_sid}` };
  } catch (e) {
    syncMsg.value = { err: true, text: `同步失败:${e.message || e}` };
  } finally {
    syncingSid.value = "";
  }
}

function resetForm() {
  form.token = "";
  form.seller = null;
  form.error = "";
  form.success = "";
}

async function onVerify() {
  form.error = "";
  form.success = "";
  form.seller = null;
  form.verifying = true;
  try {
    // 调用后端 /api/wb/seller-info,由服务端用 token 去请求 WB 并把字段返回
    const data = await http.post("/api/wb/seller-info", { token: form.token.trim() });
    if (data && (data.ok || data.success) && (data.seller || data.user || data.data)) {
      form.seller = data.seller || data.user || data.data;
    } else if (data && data.sid != null) {
      form.seller = data;
    } else {
      throw new Error((data && data.error) || "未取得有效店铺信息");
    }
  } catch (e) {
    form.error = e.message || "验证失败";
  } finally {
    form.verifying = false;
  }
}

async function onSave() {
  form.error = "";
  form.success = "";
  form.saving = true;
  try {
    // 不强制先验证,POST /api/user/shops 后端会自己拉 seller-info 再存
    const body = { token: form.token.trim() };
    if (form.seller) body.seller = form.seller;
    const data = await http.post("/api/user/shops", body);
    if (!data || data.ok === false) throw new Error((data && data.error) || "保存失败");
    form.success = "保存成功,正在同步仓库…";
    const sid = (form.seller && form.seller.sid) || (data.seller && data.seller.sid) || "";
    if (sid) {
      try {
        await http.post("/api/user/shops/warehouses-sync", { seller_sid: sid });
        form.success = "保存并同步仓库完成";
      } catch (e) {
        form.success = "保存成功,但仓库同步失败:" + (e.message || e);
      }
    }
    await Promise.all([loadShops(), shopStore.loadShops({ force: true })]);
    setTimeout(() => {
      resetForm();
    }, 1200);
  } catch (e) {
    form.error = e.message || "保存失败";
  } finally {
    form.saving = false;
  }
}

async function onLogout() {
  await session.logout();
  router.push({ name: "login" });
}

onMounted(async () => {
  await session.loadProfile();
  await loadShops();
});
</script>

<style scoped>
.wb-kv-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 12px;
}
.wb-kv-cell {
  background: var(--wb2-bg-subtle);
  border-radius: 8px;
  padding: 10px 14px;
}
.wb-kv-cell .k {
  font-size: 11px;
  color: var(--wb2-text-3);
  letter-spacing: 0.5px;
  text-transform: uppercase;
  margin-bottom: 3px;
}
.wb-kv-cell .v {
  font-size: 14px;
  color: var(--wb2-text-1);
  font-weight: 500;
  word-break: break-all;
}

.wb-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
.wb-table thead th {
  background: var(--wb2-bg-subtle);
  color: var(--wb2-text-3);
  font-size: 12px;
  font-weight: 600;
  text-align: left;
  padding: 10px 16px;
  border-bottom: 1px solid var(--wb2-border);
  letter-spacing: 0.3px;
}
.wb-table tbody td {
  padding: 12px 16px;
  border-bottom: 1px solid var(--wb2-divider);
  vertical-align: middle;
}
.wb-table tbody tr:last-child td { border-bottom: 0; }
.wb-table tbody tr:hover { background: var(--wb2-bg-hover); }
.wb-table .mono {
  font-family: ui-monospace, "SF Mono", Consolas, Monaco, monospace;
  font-size: 12.5px;
}

.mono { font-family: ui-monospace, "SF Mono", Consolas, Monaco, monospace; }

.wb-seller-preview {
  margin-top: 14px;
  padding: 14px;
  border: 1px solid var(--wb2-success-soft);
  background: #f7fdf8;
  border-radius: 10px;
}
</style>
