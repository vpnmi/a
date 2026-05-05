<template>
  <WbPageHeader title="订单管理" subtitle="Wildberries Marketplace FBS 订单、供货单与补发">
    <template #actions>
      <button class="wb-btn wb-btn--default" :disabled="loading" @click="load">
        <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i>
        刷新
      </button>
      <button class="wb-btn wb-btn--primary" :disabled="!shop.currentSid || syncing" @click="syncNew">
        <i class="fa" :class="syncing ? 'fa-spinner fa-spin' : 'fa-cloud-download'"></i>
        {{ syncing ? "同步中…" : "同步新单" }}
      </button>
    </template>
  </WbPageHeader>

  <div v-if="!shop.currentSid" class="wb-alert" style="margin-bottom: 14px;">
    <i class="fa fa-info-circle"></i>
    <span>请先在顶栏选择店铺。FBS 接口需要 Marketplace 卖家 Token。</span>
  </div>

  <div v-if="msg" class="wb-alert" :class="msg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin-bottom: 14px;">
    <i class="fa" :class="msg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
    <span>{{ msg.text }}</span>
  </div>

  <div class="wb-tabs">
    <button class="wb-tab" :class="{ 'is-active': tab === 'orders' }" @click="tab = 'orders'">
      <i class="fa fa-cube" style="margin-right: 4px;"></i> 订单
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'supplies' }" @click="tab = 'supplies'">
      <i class="fa fa-archive" style="margin-right: 4px;"></i> 供货单
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'reship' }" @click="tab = 'reship'">
      <i class="fa fa-undo" style="margin-right: 4px;"></i> 补发
    </button>
  </div>

  <!-- 订单 Tab -->
  <div v-if="tab === 'orders'">
    <WbCard body-class="wb-card-body--tight">
      <div class="wb-toolbar" style="margin: 0; border: 0; padding: 4px 0;">
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">状态</label>
          <select v-model="filter.status" class="wb-input" style="width: 140px;">
            <option value="">全部</option>
            <option value="new">新单 (new)</option>
            <option value="confirm">分拣中 (confirm)</option>
            <option value="complete">配送中 (complete)</option>
            <option value="cancel">已取消 (cancel)</option>
          </select>
        </div>
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">nm ID</label>
          <input v-model="filter.nm" class="wb-input" style="width: 120px;" placeholder="nm ID" />
        </div>
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">订单 ID</label>
          <input v-model="filter.oid" class="wb-input" style="width: 140px;" placeholder="订单 ID" />
        </div>
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">供货单</label>
          <input v-model="filter.sup" class="wb-input" style="width: 160px;" placeholder="WB-GI-..." />
        </div>
        <div class="wb-toolbar-grow"></div>
        <div class="wb-toolbar-group">
          <label class="wb-label" style="margin: 0;">每页</label>
          <select v-model.number="filter.pageSize" class="wb-input" style="width: 80px;" @change="load">
            <option :value="20">20</option>
            <option :value="50">50</option>
            <option :value="100">100</option>
          </select>
          <button class="wb-btn wb-btn--primary wb-btn--sm" @click="load">查询</button>
        </div>
      </div>
    </WbCard>

    <div style="margin-top: 12px; display: flex; gap: 8px; flex-wrap: wrap; align-items: center;">
      <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="!selectedOids.length" @click="refreshStatus">
        <i class="fa fa-refresh"></i> 刷新状态 ({{ selectedOids.length }})
      </button>
      <button class="wb-btn wb-btn--danger wb-btn--sm" :disabled="!selectedOids.length" @click="cancelSelected">
        <i class="fa fa-times-circle"></i> 取消选中
      </button>
      <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="!selectedOids.length" @click="downloadStickers('png')">
        <i class="fa fa-print"></i> PNG 面单
      </button>
      <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="!selectedOids.length" @click="downloadStickers('pdf')">
        <i class="fa fa-file-pdf-o"></i> PDF 贴纸
      </button>
      <span class="wb-badge" style="margin-left: auto;">{{ summary }}</span>
    </div>

    <WbCard body-class="wb-card-body--flush" style="margin-top: 12px;">
      <WbEmpty v-if="!loading && !orders.length" icon="inbox" title="暂无订单" desc="当前筛选条件下没有 FBS 订单" />
      <div v-else-if="loading" class="wb-empty">
        <i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div>
      </div>
      <table v-else class="wb-table">
        <thead>
          <tr>
            <th style="width: 36px;"><input type="checkbox" :checked="allSelected" @change="toggleAll" /></th>
            <th>订单</th>
            <th>状态</th>
            <th>卖家/WB</th>
            <th>仓库 / 供货单</th>
            <th style="width: 80px;">选择</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="o in orders" :key="o.wb_order_id">
            <td>
              <input type="checkbox" :checked="selSet.has(o.wb_order_id)" @change="toggleOne(o.wb_order_id)" />
            </td>
            <td>
              <div style="display: flex; align-items: center; gap: 8px;">
                <img v-if="o.product_main_image" :src="o.product_main_image" class="wb-mini-img" />
                <div>
                  <strong>#{{ o.wb_order_id }}</strong>
                  <div class="small text-muted">nm {{ o.nm_id || "—" }} · chrt {{ o.chrt_id || "—" }}</div>
                  <div class="small" style="margin-top: 2px;">{{ o.product_title || o.article || "—" }}</div>
                </div>
              </div>
            </td>
            <td>
              <div>
                <span class="wb-badge" :class="statusBadgeClass(o.supplier_status)">卖家 · {{ supplierZh(o.supplier_status) }}</span>
              </div>
              <div class="small text-muted" style="margin-top: 4px;">WB · {{ wbZh(o.wb_status) }}</div>
            </td>
            <td class="small">
              <div>仓库 {{ o.warehouse_id || "—" }}</div>
              <div class="text-muted">{{ o.supply_id || "—" }}</div>
            </td>
            <td class="small text-muted">
              {{ fmtTime(o.created_at || o.order_created_at) }}
            </td>
            <td></td>
          </tr>
        </tbody>
      </table>
    </WbCard>

    <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 12px;">
      <span class="small text-muted">{{ pageHint }}</span>
      <div style="display: flex; gap: 6px;">
        <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="filter.page <= 1 || loading" @click="prev">上一页</button>
        <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="filter.page >= totalPages || loading" @click="next">下一页</button>
      </div>
    </div>
  </div>

  <!-- 供货单 Tab -->
  <div v-else-if="tab === 'supplies'">
    <div style="margin-bottom: 12px; display: flex; gap: 8px; flex-wrap: wrap; align-items: center;">
      <button class="wb-btn wb-btn--default" :disabled="loadingSup" @click="loadSupplies">
        <i class="fa" :class="loadingSup ? 'fa-spinner fa-spin' : 'fa-refresh'"></i> 刷新
      </button>
      <button class="wb-btn wb-btn--primary" :disabled="supSyncing || !shop.currentSid" @click="syncSupplies">
        <i class="fa" :class="supSyncing ? 'fa-spinner fa-spin' : 'fa-cloud-download'"></i> 同步 WB
      </button>
      <label class="small" style="display: inline-flex; align-items: center; gap: 4px;">
        <input type="checkbox" v-model="supOpenOnly" @change="loadSupplies" /> 仅显示未关闭
      </label>
    </div>
    <WbCard body-class="wb-card-body--flush">
      <WbEmpty v-if="!loadingSup && !supplies.length" icon="archive" title="暂无供货单" />
      <table v-else class="wb-table">
        <thead>
          <tr>
            <th>供货单 ID</th>
            <th>名称</th>
            <th>状态</th>
            <th>创建时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="s in supplies" :key="s.supply_id">
            <td class="mono"><strong>{{ s.supply_id }}</strong></td>
            <td>{{ s.name || "—" }}</td>
            <td>
              <span class="wb-badge" :class="s.done ? 'wb-badge--success' : 'wb-badge--warning'">
                {{ s.done ? "已关闭" : "进行中" }}
              </span>
            </td>
            <td class="small text-muted">{{ fmtTime(s.created_at) }}</td>
          </tr>
        </tbody>
      </table>
    </WbCard>
  </div>

  <!-- 补发 Tab -->
  <div v-else>
    <div style="margin-bottom: 12px;">
      <button class="wb-btn wb-btn--primary" :disabled="loadingReship || !shop.currentSid" @click="loadReship">
        <i class="fa" :class="loadingReship ? 'fa-spinner fa-spin' : 'fa-download'"></i>
        加载补发
      </button>
    </div>
    <WbCard body-class="wb-card-body--flush">
      <WbEmpty v-if="!loadingReship && !reship.length" icon="undo" title="无补发记录" />
      <table v-else class="wb-table">
        <thead>
          <tr>
            <th>供货单 ID</th>
            <th>订单 ID</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(r, i) in reship" :key="i">
            <td class="mono">{{ r.supply_id }}</td>
            <td class="mono">{{ r.order_id }}</td>
          </tr>
        </tbody>
      </table>
    </WbCard>
  </div>
</template>

<script setup>
import { ref, reactive, computed, watch, onMounted } from "vue";
import { useShopStore } from "../../stores/shop";
import { http } from "../../api/http";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";
import WbEmpty from "../../components/WbEmpty.vue";

const shop = useShopStore();

const tab = ref("orders");
const loading = ref(false);
const syncing = ref(false);
const msg = ref(null);

const filter = reactive({
  status: "",
  nm: "",
  oid: "",
  sup: "",
  page: 1,
  pageSize: 20,
});

const orders = ref([]);
const total = ref(0);
const selSet = ref(new Set());

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / filter.pageSize)));
const summary = computed(() => `共 ${total.value} 条 · 第 ${filter.page} / ${totalPages.value} 页`);
const pageHint = summary;
const selectedOids = computed(() => Array.from(selSet.value));
const allSelected = computed(() => orders.value.length > 0 && orders.value.every((o) => selSet.value.has(o.wb_order_id)));

function toggleAll(e) {
  const on = e.target.checked;
  const s = new Set(selSet.value);
  for (const o of orders.value) {
    if (on) s.add(o.wb_order_id);
    else s.delete(o.wb_order_id);
  }
  selSet.value = s;
}
function toggleOne(id) {
  const s = new Set(selSet.value);
  if (s.has(id)) s.delete(id);
  else s.add(id);
  selSet.value = s;
}

function statusBadgeClass(s) {
  if (s === "new") return "wb-badge--info";
  if (s === "confirm") return "wb-badge--warning";
  if (s === "complete") return "wb-badge--success";
  if (s === "cancel") return "wb-badge--danger";
  return "";
}
function supplierZh(s) {
  return { new: "新单", confirm: "分拣中", complete: "配送中", cancel: "已取消" }[s] || s || "—";
}
function wbZh(s) {
  return { waiting: "待分配", sorted: "已分拣", sold: "已送达", canceled: "已取消", canceled_by_client: "买家取消" }[s] || s || "—";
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

async function load() {
  if (!shop.currentSid) {
    msg.value = { err: true, text: "请先选择店铺" };
    orders.value = [];
    return;
  }
  loading.value = true;
  msg.value = null;
  try {
    const q = {
      seller_sid: shop.currentSid,
      page: filter.page,
      page_size: filter.pageSize,
      supplier_status: filter.status || undefined,
      nm_id: filter.nm || undefined,
      wb_order_id: filter.oid || undefined,
      supply_id: filter.sup || undefined,
    };
    const data = await http.get("/api/wb/fbs/orders/db", { query: q });
    if (!data.ok) throw new Error(data.error || "加载失败");
    orders.value = data.items || [];
    total.value = data.total || 0;
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    orders.value = [];
  } finally {
    loading.value = false;
  }
}

function prev() { if (filter.page > 1) { filter.page--; load(); } }
function next() { if (filter.page < totalPages.value) { filter.page++; load(); } }

async function syncNew() {
  if (!shop.currentSid) return;
  syncing.value = true;
  msg.value = null;
  try {
    const data = await http.post("/api/wb/fbs/orders/sync-new", { seller_sid: shop.currentSid });
    msg.value = { err: !data.ok, text: data.ok ? `同步完成,新增 ${data.added ?? "?"} 单` : (data.error || "同步失败") };
    if (data.ok) await load();
  } catch (e) {
    msg.value = { err: true, text: e.message || "同步失败" };
  } finally {
    syncing.value = false;
  }
}

async function refreshStatus() {
  if (!selectedOids.value.length) return;
  msg.value = null;
  try {
    await http.post("/api/wb/fbs/orders/status-refresh", {
      seller_sid: shop.currentSid,
      order_ids: selectedOids.value,
    });
    msg.value = { err: false, text: "状态已刷新" };
    await load();
  } catch (e) {
    msg.value = { err: true, text: e.message || "刷新失败" };
  }
}
async function cancelSelected() {
  if (!selectedOids.value.length) return;
  if (!confirm(`确认取消所选 ${selectedOids.value.length} 个订单?`)) return;
  msg.value = null;
  let ok = 0;
  for (const oid of selectedOids.value) {
    try {
      await http.post("/api/wb/fbs/orders/cancel", { seller_sid: shop.currentSid, order_id: oid });
      ok++;
    } catch (e) {}
  }
  msg.value = { err: ok < selectedOids.value.length, text: `取消完成:${ok}/${selectedOids.value.length}` };
  await load();
}
async function downloadStickers(fmt) {
  if (!selectedOids.value.length) return;
  msg.value = null;
  try {
    const data = await http.post("/api/wb/fbs/orders/stickers", {
      seller_sid: shop.currentSid,
      order_ids: selectedOids.value,
      type: fmt,
    });
    if (data && data.url) window.open(data.url, "_blank");
    else msg.value = { err: false, text: "已请求面单,请稍候" };
  } catch (e) {
    msg.value = { err: true, text: e.message || "下载失败" };
  }
}

// --- 供货单 ---
const loadingSup = ref(false);
const supSyncing = ref(false);
const supplies = ref([]);
const supOpenOnly = ref(true);
async function loadSupplies() {
  if (!shop.currentSid) return;
  loadingSup.value = true;
  try {
    const data = await http.get("/api/wb/fbs/supplies/db", {
      query: { seller_sid: shop.currentSid, done: supOpenOnly.value ? "0" : undefined, page: 1, page_size: 100 },
    });
    supplies.value = (data && data.items) || [];
  } catch (e) {
    supplies.value = [];
  } finally {
    loadingSup.value = false;
  }
}
async function syncSupplies() {
  if (!shop.currentSid) return;
  supSyncing.value = true;
  try {
    await http.post("/api/wb/fbs/supplies/sync", { seller_sid: shop.currentSid });
    await loadSupplies();
  } catch (e) {
    msg.value = { err: true, text: e.message || "同步失败" };
  } finally {
    supSyncing.value = false;
  }
}

// --- 补发 ---
const loadingReship = ref(false);
const reship = ref([]);
async function loadReship() {
  if (!shop.currentSid) return;
  loadingReship.value = true;
  try {
    const data = await http.get("/api/wb/fbs/reshipment", { query: { seller_sid: shop.currentSid } });
    reship.value = (data && data.items) || [];
  } catch (e) {
    reship.value = [];
  } finally {
    loadingReship.value = false;
  }
}

watch(
  () => shop.currentSid,
  (sid) => {
    if (!sid) return;
    selSet.value = new Set();
    if (tab.value === "orders") load();
    else if (tab.value === "supplies") loadSupplies();
  },
);
watch(tab, (v) => {
  if (v === "supplies" && !supplies.value.length) loadSupplies();
});

onMounted(() => {
  if (shop.currentSid) load();
});
</script>

<style scoped>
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
  padding: 12px 16px;
  border-bottom: 1px solid var(--wb2-divider);
  vertical-align: middle;
}
.wb-table tbody tr:last-child td { border-bottom: 0; }
.wb-table tbody tr:hover { background: var(--wb2-bg-hover); }
.mono { font-family: ui-monospace, Consolas, Monaco, monospace; }
.small { font-size: 12px; }
.text-muted { color: var(--wb2-text-3); }
.wb-mini-img { width: 40px; height: 40px; object-fit: cover; border-radius: 6px; flex-shrink: 0; }
</style>
