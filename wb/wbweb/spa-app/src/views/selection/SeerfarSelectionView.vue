<template>
  <WbPageHeader title="第三方选品 (Seerfar)" subtitle="通过 Seerfar 代理搜索 WB 热卖商品">
    <template #actions>
      <router-link :to="{ name: 'selection-market' }" class="wb-btn wb-btn--ghost">
        <i class="fa fa-arrow-left"></i> 返回精选市场
      </router-link>
      <button class="wb-btn wb-btn--default" @click="showCreds = !showCreds">
        <i class="fa" :class="showCreds ? 'fa-chevron-up' : 'fa-key'"></i>
        {{ showCreds ? "收起凭据" : "凭据设置" }}
      </button>
      <button class="wb-btn wb-btn--primary" :disabled="loading || !creds.bearer_token" @click="doSearch">
        <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-search'"></i>
        {{ loading ? "搜索中…" : "搜索" }}
      </button>
    </template>
  </WbPageHeader>

  <!-- 凭据 -->
  <WbCard v-if="showCreds" title="Seerfar 凭据">
    <div class="wb-alert" style="margin-bottom: 14px;">
      <i class="fa fa-info-circle"></i>
      <span>
        登录 <a href="https://seerfar.cn" target="_blank" rel="noreferrer">seerfar.cn</a>,
        在 Network 面板找任意 API 请求的 <code class="mono">Authorization: Bearer XXX</code> 头,
        复制 XXX 部分到下面。<code class="mono">visitorId</code> 可在同样的请求头找到,可选。
      </span>
    </div>
    <div class="wb-seer-grid">
      <div>
        <label class="wb-label">Bearer Token <span style="color: var(--wb2-danger);">*</span></label>
        <input v-model="creds.bearer_token" class="wb-input mono" placeholder="复制 seerfar.cn 请求头的 Bearer Token" />
      </div>
      <div>
        <label class="wb-label">Visitor ID</label>
        <input v-model="creds.visitor_id" class="wb-input mono" placeholder="可选,从同一请求头复制" />
      </div>
      <div>
        <label class="wb-label">登录账号 (可选)</label>
        <input v-model="creds.login_name" class="wb-input" placeholder="seerfar 账号" />
      </div>
      <div>
        <label class="wb-label">密码 (可选)</label>
        <input v-model="creds.password" type="password" class="wb-input" placeholder="用于后端代理登录获取新 bearer" />
      </div>
    </div>
    <div v-if="credsMsg" class="wb-alert" :class="credsMsg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin-top: 10px;">
      <i class="fa" :class="credsMsg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
      <span>{{ credsMsg.text }}</span>
    </div>
    <div style="display: flex; gap: 8px; margin-top: 12px;">
      <button class="wb-btn wb-btn--primary" :disabled="credsSaving" @click="saveCreds">
        <i class="fa" :class="credsSaving ? 'fa-spinner fa-spin' : 'fa-save'"></i> 保存
      </button>
      <button
        class="wb-btn wb-btn--default"
        :disabled="credsLoading || !creds.login_name || !creds.password"
        @click="refreshBearer"
        title="用账号密码代理登录,获取新 bearer"
      >
        <i class="fa" :class="credsLoading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i> 账密登录换 token
      </button>
    </div>
  </WbCard>

  <!-- 搜索表单 -->
  <WbCard title="搜索条件" style="margin-top: 14px;">
    <div class="wb-seer-grid">
      <div>
        <label class="wb-label">标题关键字 (AND 逗号分隔)</label>
        <input v-model="filter.titleKw" class="wb-input" placeholder="连衣裙,夏" />
      </div>
      <div>
        <label class="wb-label">排除关键字 (OR)</label>
        <input v-model="filter.excludeKw" class="wb-input" placeholder="童装,二手" />
      </div>
      <div>
        <label class="wb-label">价格区间 (₽)</label>
        <div style="display: flex; gap: 6px;">
          <input v-model.number="filter.priceMin" type="number" class="wb-input" placeholder="min" />
          <input v-model.number="filter.priceMax" type="number" class="wb-input" placeholder="max" />
        </div>
      </div>
      <div>
        <label class="wb-label">重量 (kg)</label>
        <div style="display: flex; gap: 6px;">
          <input v-model.number="filter.weightMin" type="number" step="0.1" class="wb-input" placeholder="min" />
          <input v-model.number="filter.weightMax" type="number" step="0.1" class="wb-input" placeholder="max" />
        </div>
      </div>
      <div>
        <label class="wb-label">卖家类型</label>
        <select v-model="filter.sellerType" class="wb-input">
          <option value="">全部</option>
          <option value="local">本土</option>
          <option value="crossBorder">跨境</option>
        </select>
      </div>
      <div>
        <label class="wb-label">搜索日期范围</label>
        <select v-model="filter.searchDate" class="wb-input">
          <option value="">近 30 天</option>
          <option value="LAST_7_DAYS">近 7 天</option>
          <option value="LAST_60_DAYS">近 60 天</option>
          <option value="LAST_90_DAYS">近 90 天</option>
        </select>
      </div>
      <div>
        <label class="wb-label">排序字段</label>
        <select v-model="filter.sortField" class="wb-input">
          <option value="revenue">销售额</option>
          <option value="salesVolume">销量</option>
          <option value="price">价格</option>
          <option value="grossMargin">毛利率</option>
          <option value="onlineDate">上线时间</option>
        </select>
      </div>
      <div>
        <label class="wb-label">排序方向</label>
        <select v-model="filter.sortDir" class="wb-input">
          <option value="DESC">降序</option>
          <option value="ASC">升序</option>
        </select>
      </div>
      <div>
        <label class="wb-label">每页</label>
        <select v-model.number="filter.pageSize" class="wb-input">
          <option :value="20">20</option>
          <option :value="50">50</option>
          <option :value="100">100</option>
        </select>
      </div>
    </div>
  </WbCard>

  <div v-if="msg" class="wb-alert" :class="msg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin-top: 12px;">
    <i class="fa" :class="msg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
    <span>{{ msg.text }}</span>
  </div>

  <!-- 结果 -->
  <WbCard body-class="wb-card-body--flush" style="margin-top: 12px;">
    <WbEmpty v-if="!loading && !results.length" icon="search" title="未执行搜索" desc="填写条件后点击右上角「搜索」" />
    <div v-else-if="loading" class="wb-empty">
      <i class="fa fa-spinner fa-spin"></i><div class="title">搜索中…</div>
    </div>
    <table v-else class="wb-table">
      <thead>
        <tr>
          <th>商品</th>
          <th style="width: 120px;">价格</th>
          <th style="width: 110px;">销量</th>
          <th style="width: 130px;">销售额 (₽)</th>
          <th style="width: 100px;">毛利率</th>
          <th style="width: 120px;">卖家</th>
          <th style="width: 120px;">上线</th>
          <th style="width: 60px; text-align: right;">链接</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="r in results" :key="r.nmId || r.skuId">
          <td>
            <div style="display: flex; gap: 10px; align-items: center;">
              <img v-if="r.image || r.imageUrl" :src="r.image || r.imageUrl" class="wb-mini-img" />
              <div v-else class="wb-mini-img wb-mini-img--ph"><i class="fa fa-image"></i></div>
              <div style="min-width: 0;">
                <div class="text-clamp-2" style="font-weight: 500;">{{ r.title || r.name || "—" }}</div>
                <div class="small text-muted mono">nm {{ r.nmId || r.skuId || "—" }} · {{ r.brand || "—" }}</div>
              </div>
            </div>
          </td>
          <td><span style="font-weight: 600;">₽ {{ fmtRub(r.price) }}</span></td>
          <td>{{ fmtNum(r.salesVolume) }}</td>
          <td><span style="font-weight: 600; color: var(--wb2-brand);">₽ {{ fmtRub(r.revenue) }}</span></td>
          <td>
            <span v-if="r.grossMargin != null" class="wb-badge" :class="marginBadge(r.grossMargin)">
              {{ (Number(r.grossMargin) * 100).toFixed(1) }}%
            </span>
            <span v-else class="small text-muted">—</span>
          </td>
          <td class="small">
            <div>{{ r.sellerName || "—" }}</div>
            <div class="text-muted">{{ r.sellerType === 0 ? "本土" : r.sellerType === 1 ? "跨境" : "—" }}</div>
          </td>
          <td class="small text-muted">{{ fmtDate(r.onlineDate) }}</td>
          <td style="text-align: right;">
            <a
              v-if="r.nmId || r.skuId"
              :href="'https://www.wildberries.ru/catalog/' + (r.nmId || r.skuId) + '/detail.aspx'"
              target="_blank"
              rel="noreferrer"
              class="wb-btn wb-btn--ghost wb-btn--sm"
              title="在 Wildberries 打开"
            >
              <i class="fa fa-external-link"></i>
            </a>
          </td>
        </tr>
      </tbody>
    </table>
  </WbCard>

  <div v-if="results.length" style="display: flex; justify-content: space-between; align-items: center; margin-top: 12px;">
    <span class="small text-muted">共 {{ total || "—" }} 条 · 第 {{ filter.page }} 页</span>
    <div style="display: flex; gap: 6px;">
      <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="filter.page <= 1 || loading" @click="filter.page--; doSearch()">上一页</button>
      <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="loading || results.length < filter.pageSize" @click="filter.page++; doSearch()">下一页</button>
    </div>
  </div>

  <p style="margin-top: 16px; font-size: 12px; color: var(--wb2-text-4); text-align: center;">
    <i class="fa fa-info-circle"></i>
    所有请求经本机 <code class="mono">/api/seerfar/wb/search</code> 代理转发,凭据保存在本机数据库。
    部分高级筛选(类目树、SKU 批量、FBS 类型)暂未实现,可到
    <router-link :to="{ name: 'selection-market-legacy' }">legacy 完整版</router-link>使用。
  </p>
</template>

<script setup>
import { reactive, ref, onMounted } from "vue";
import { http } from "../../api/http";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";
import WbEmpty from "../../components/WbEmpty.vue";

const showCreds = ref(false);
const credsLoading = ref(false);
const credsSaving = ref(false);
const credsMsg = ref(null);
const creds = reactive({
  bearer_token: "",
  visitor_id: "",
  login_name: "",
  password: "",
});

const loading = ref(false);
const msg = ref(null);
const results = ref([]);
const total = ref(0);

const filter = reactive({
  titleKw: "",
  excludeKw: "",
  priceMin: null,
  priceMax: null,
  weightMin: null,
  weightMax: null,
  sellerType: "",
  searchDate: "",
  sortField: "revenue",
  sortDir: "DESC",
  page: 1,
  pageSize: 20,
});

function tokenize(s) {
  return String(s || "").split(/[,,，、]/).map((x) => x.trim()).filter(Boolean);
}
function fmtNum(n) {
  if (n == null) return "—";
  const x = Number(n);
  return isFinite(x) ? x.toLocaleString() : String(n);
}
function fmtRub(n) {
  if (n == null) return "—";
  const x = Number(n);
  if (!isFinite(x)) return String(n);
  return Math.round(x).toLocaleString("ru-RU");
}
function fmtDate(t) {
  if (!t) return "—";
  try {
    const d = new Date(t);
    if (isNaN(d.getTime())) return String(t).slice(0, 10);
    return d.toLocaleDateString("zh-CN");
  } catch (e) {
    return String(t).slice(0, 10);
  }
}
function marginBadge(m) {
  const n = Number(m);
  if (!isFinite(n)) return "";
  if (n >= 0.3) return "wb-badge--success";
  if (n >= 0.15) return "wb-badge--warning";
  return "wb-badge--danger";
}

async function loadCreds() {
  try {
    const data = await http.get("/api/seerfar/credentials");
    if (data && data.ok) {
      creds.bearer_token = data.bearer_token || "";
      creds.visitor_id = data.visitor_id || "";
      creds.login_name = data.login_name || "";
      creds.password = data.password || "";
    }
  } catch (e) {}
}

async function saveCreds() {
  credsSaving.value = true;
  credsMsg.value = null;
  try {
    const data = await http.post("/api/seerfar/credentials", {
      login_name: creds.login_name,
      password: creds.password,
      bearer_token: creds.bearer_token,
      visitor_id: creds.visitor_id,
    });
    if (!data.ok) throw new Error(data.error || "保存失败");
    credsMsg.value = { err: false, text: "已保存" };
  } catch (e) {
    credsMsg.value = { err: true, text: e.message || "保存失败" };
  } finally {
    credsSaving.value = false;
  }
}

async function refreshBearer() {
  if (!creds.login_name || !creds.password) return;
  credsLoading.value = true;
  credsMsg.value = null;
  try {
    const data = await http.post("/api/seerfar/login", {
      login_name: creds.login_name,
      password: creds.password,
    });
    if (!data.ok) throw new Error(data.error || "登录失败");
    if (data.bearer_token) creds.bearer_token = data.bearer_token;
    if (data.visitor_id) creds.visitor_id = data.visitor_id;
    credsMsg.value = { err: false, text: "已获取新 bearer,记得点保存" };
  } catch (e) {
    credsMsg.value = { err: true, text: e.message || "登录失败" };
  } finally {
    credsLoading.value = false;
  }
}

function buildSearchBody() {
  const body = {};
  if (filter.priceMin != null || filter.priceMax != null) {
    body.price = { min: filter.priceMin, max: filter.priceMax };
  }
  if (filter.weightMin != null || filter.weightMax != null) {
    body.weight = { min: filter.weightMin, max: filter.weightMax };
  }
  if (filter.sellerType === "local") body.sellerType = 0;
  else if (filter.sellerType === "crossBorder") body.sellerType = 1;

  const tk = tokenize(filter.titleKw);
  if (tk.length) body.titleKeywords = tk;
  const ex = tokenize(filter.excludeKw);
  if (ex.length) body.excludeTitleKeywords = ex;

  if (filter.searchDate) body.searchDate = filter.searchDate;

  body.page = {
    pageNumber: filter.page,
    pageSize: filter.pageSize,
    orders: [{ field: filter.sortField || "revenue", direction: filter.sortDir || "DESC" }],
  };
  return body;
}

async function doSearch() {
  if (!creds.bearer_token) {
    msg.value = { err: true, text: "请先配置 Seerfar Bearer Token" };
    showCreds.value = true;
    return;
  }
  loading.value = true;
  msg.value = null;
  try {
    const data = await http.post("/api/seerfar/wb/search", {
      seerfar_bearer: creds.bearer_token,
      seerfar_visitor_id: creds.visitor_id,
      search_body: buildSearchBody(),
    });
    if (!data.ok) throw new Error(data.error || "搜索失败");
    const inner = data.data || {};
    // Seerfar 不同接口返回字段不同,兼容 list / records / content
    const arr =
      (inner.data && (inner.data.list || inner.data.records || inner.data.content)) ||
      inner.list || inner.records || inner.content || [];
    results.value = Array.isArray(arr) ? arr : [];
    total.value =
      (inner.data && (inner.data.total || inner.data.totalElements)) ||
      inner.total || inner.totalElements || 0;
  } catch (e) {
    msg.value = { err: true, text: e.message || "搜索失败" };
    results.value = [];
  } finally {
    loading.value = false;
  }
}

onMounted(loadCreds);
</script>

<style scoped>
.wb-seer-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 12px;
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
}
.wb-table tbody td {
  padding: 10px 16px;
  border-bottom: 1px solid var(--wb2-divider);
  vertical-align: middle;
}
.wb-table tbody tr:hover { background: var(--wb2-bg-hover); }
.mono { font-family: ui-monospace, Consolas, monospace; }
.small { font-size: 12px; }
.text-muted { color: var(--wb2-text-3); }
.text-clamp-2 { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.wb-mini-img {
  width: 44px;
  height: 44px;
  object-fit: cover;
  border-radius: 6px;
  flex-shrink: 0;
  background: var(--wb2-bg-subtle);
}
.wb-mini-img--ph {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--wb2-text-4);
  font-size: 16px;
}
</style>
