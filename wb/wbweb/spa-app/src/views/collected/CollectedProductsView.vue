<template>
  <WbPageHeader title="采集发布" subtitle="我的采集箱:草稿、已编辑、批量发布队列">
    <template #actions>
      <button class="wb-btn wb-btn--default" :disabled="loading" @click="load">
        <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i> 刷新
      </button>
      <router-link
        :to="{ name: 'collected-products-legacy' }"
        class="wb-btn wb-btn--ghost"
        title="使用 legacy 完整版(含批量发布队列调度、Excel 任务创建、AI 辅助等)"
      >
        <i class="fa fa-external-link"></i> Legacy 完整版
      </router-link>
    </template>
  </WbPageHeader>

  <div class="wb-tabs">
    <button
      v-for="t in tabs"
      :key="t.v"
      class="wb-tab"
      :class="{ 'is-active': tab === t.v }"
      @click="switchTab(t.v)"
    >
      <i v-if="t.icon" class="fa" :class="'fa-' + t.icon" style="margin-right: 4px;"></i>
      {{ t.label }}
      <span v-if="counts[t.v] != null" class="wb-badge" style="margin-left: 4px;">{{ counts[t.v] }}</span>
    </button>
  </div>

  <!-- 工具栏 -->
  <WbCard body-class="wb-card-body--tight">
    <div class="wb-toolbar" style="margin: 0; border: 0; padding: 4px 0;">
      <div class="wb-toolbar-group">
        <WbCategoryPicker v-model="filter.subject_ids" @apply="onCategoryApply" />
      </div>
      <div class="wb-toolbar-group">
        <label class="wb-label" style="margin: 0;">关键词</label>
        <input v-model="filter.q" class="wb-input" style="width: 200px;" placeholder="标题 / 品牌 / nm" @keyup.enter="load" />
      </div>
      <div class="wb-toolbar-grow"></div>
      <div class="wb-toolbar-group">
        <label class="wb-label" style="margin: 0;">每页</label>
        <select v-model.number="filter.pageSize" class="wb-input" style="width: 80px;" @change="load">
          <option :value="20">20</option>
          <option :value="50">50</option>
          <option :value="100">100</option>
        </select>
      </div>
    </div>
  </WbCard>

  <!-- 批量操作 -->
  <div v-if="tab !== 'queue'" style="margin-top: 10px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
    <span class="small text-muted">
      已选 <strong>{{ selectedIds.length }}</strong> / 当前 {{ items.length }} 条
    </span>
    <button class="wb-btn wb-btn--default wb-btn--sm" @click="toggleAll">
      <i class="fa fa-check-square-o"></i> {{ allSelected ? "取消全选" : "全选本页" }}
    </button>
    <div style="flex: 1 1 auto;"></div>
    <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="!selectedIds.length || batching" @click="openPriceDialog">
      <i class="fa fa-rub"></i> 批量改价
    </button>
    <button
      v-if="tab === 'edited'"
      class="wb-btn wb-btn--default wb-btn--sm"
      :disabled="!selectedIds.length || batching"
      @click="openQueueDialog"
      title="创建 Excel 批量任务,稍后统一发布"
    >
      <i class="fa fa-list-alt"></i> 加入批量队列
    </button>
    <button
      v-if="tab === 'edited'"
      class="wb-btn wb-btn--primary wb-btn--sm"
      :disabled="!selectedIds.length || batching || !shop.currentSid"
      @click="batchPublish"
    >
      <i class="fa" :class="batching ? 'fa-spinner fa-spin' : 'fa-rocket'"></i>
      批量发布
    </button>
    <button class="wb-btn wb-btn--danger wb-btn--sm" :disabled="!selectedIds.length || batching" @click="batchDelete">
      <i class="fa fa-trash"></i> 批量删除
    </button>
  </div>

  <div v-if="msg" class="wb-alert" :class="msg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin-top: 10px;">
    <i class="fa" :class="msg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
    <span>{{ msg.text }}</span>
  </div>

  <!-- 列表 -->
  <WbCard body-class="wb-card-body--flush" style="margin-top: 10px;">
    <WbEmpty v-if="!loading && !items.length" icon="inbox" :title="emptyTitle" :desc="emptyDesc" />
    <div v-else-if="loading" class="wb-empty">
      <i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div>
    </div>

    <table v-else-if="tab !== 'queue'" class="wb-table">
      <thead>
        <tr>
          <th style="width: 40px;">
            <input type="checkbox" :checked="allSelected" @change="toggleAll" />
          </th>
          <th>商品</th>
          <th style="width: 120px;">nm / 货号</th>
          <th style="width: 110px;">价格</th>
          <th style="width: 90px;">状态</th>
          <th style="width: 120px;">创建时间</th>
          <th style="width: 90px; text-align: right;">操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="it in items" :key="it.id || it.nm_id">
          <td>
            <input type="checkbox" :checked="selSet.has(it.nm_id)" @change="toggle(it.nm_id)" />
          </td>
          <td>
            <div style="display: flex; gap: 10px; align-items: center;">
              <img v-if="it.main_image_url || it.image_url" :src="it.main_image_url || it.image_url" class="wb-mini-img" />
              <div v-else class="wb-mini-img wb-mini-img--ph"><i class="fa fa-image"></i></div>
              <div style="min-width: 0;">
                <div class="text-clamp-2" style="font-weight: 500;">{{ it.title || "—" }}</div>
                <div class="small text-muted">{{ it.brand || "" }} · {{ it.subject_name_zh || it.subject_name || "—" }}</div>
              </div>
            </div>
          </td>
          <td>
            <div class="mono" style="font-weight: 600;">{{ it.nm_id || "—" }}</div>
            <div class="small text-muted mono">{{ it.vendor_code || "—" }}</div>
          </td>
          <td>
            <div style="font-weight: 600;">¥ {{ fmtPrice(it.publish_price_cny || it.price_product) }}</div>
            <div v-if="it.price_basic" class="small text-muted" style="text-decoration: line-through;">
              ¥ {{ fmtPrice(it.price_basic) }}
            </div>
          </td>
          <td><span class="wb-badge" :class="statusBadge(it)">{{ statusLabel(it) }}</span></td>
          <td class="small text-muted">{{ fmtDate(it.created_at) }}</td>
          <td style="text-align: right;">
            <router-link
              class="wb-btn wb-btn--ghost wb-btn--sm"
              :to="{ name: 'edit-product', query: { nm_id: it.nm_id } }"
            >
              <i class="fa fa-pencil"></i> 编辑
            </router-link>
          </td>
        </tr>
      </tbody>
    </table>

    <!-- 批量队列:跳到专门的 ExcelTasksView -->
    <div v-else class="wb-empty">
      <i class="fa fa-rocket"></i>
      <div class="title">批量发布队列</div>
      <div class="desc">所有批量任务在独立页面统一管理:进度跟踪 / 发布 / 删除 / 展开详情。</div>
      <div style="display: flex; gap: 8px; justify-content: center; margin-top: 14px;">
        <router-link :to="{ name: 'excel-tasks' }" class="wb-btn wb-btn--primary">
          <i class="fa fa-rocket"></i> 打开批量任务中心
        </router-link>
        <router-link :to="{ name: 'collected-products-legacy' }" class="wb-btn wb-btn--ghost">
          <i class="fa fa-external-link"></i> legacy 创建向导
        </router-link>
      </div>
    </div>
  </WbCard>

  <div v-if="tab !== 'queue'" style="display: flex; justify-content: space-between; align-items: center; margin-top: 12px;">
    <span class="small text-muted">共 {{ total || "—" }} 条 · 第 {{ filter.page }} / {{ totalPages || "?" }} 页</span>
    <div style="display: flex; gap: 6px;">
      <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="filter.page <= 1 || loading" @click="filter.page--; load()">上一页</button>
      <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="loading || (items.length < filter.pageSize)" @click="filter.page++; load()">下一页</button>
    </div>
  </div>

  <!-- 加入批量队列对话框 -->
  <div v-if="queueDlg.open" class="wb-modal-overlay" @click.self="queueDlg.open = false">
    <div class="wb-modal">
      <header class="wb-modal-head">
        <h3>加入批量队列</h3>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="queueDlg.open = false"><i class="fa fa-times"></i></button>
      </header>
      <div class="wb-modal-body">
        <p class="small text-muted">
          即将把所选 <strong>{{ selectedIds.length }}</strong> 件商品加入新的批量任务,稍后到
          <router-link :to="{ name: 'excel-tasks' }">批量任务中心</router-link>统一发布到店铺。
        </p>
        <div style="margin-top: 14px;">
          <label class="wb-label">任务标题 (可选)</label>
          <input
            v-model="queueDlg.title"
            class="wb-input"
            maxlength="120"
            :placeholder="`${selectedIds.length}条商品补图`"
          />
        </div>
      </div>
      <footer class="wb-modal-foot">
        <button class="wb-btn wb-btn--ghost" @click="queueDlg.open = false">取消</button>
        <button class="wb-btn wb-btn--primary" :disabled="batching" @click="submitCreateTask">
          <i class="fa" :class="batching ? 'fa-spinner fa-spin' : 'fa-plus'"></i> 创建任务
        </button>
      </footer>
    </div>
  </div>

  <!-- 批量改价对话框 -->
  <div v-if="priceDlg.open" class="wb-modal-overlay" @click.self="priceDlg.open = false">
    <div class="wb-modal">
      <header class="wb-modal-head">
        <h3>批量改价</h3>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="priceDlg.open = false"><i class="fa fa-times"></i></button>
      </header>
      <div class="wb-modal-body">
        <p class="small text-muted">即将对所选 <strong>{{ selectedIds.length }}</strong> 件商品的 <strong>所有尺码</strong>批量改价。</p>
        <div class="wb-ep-row" style="margin-top: 14px;">
          <div>
            <label class="wb-label">basic 标价 (¥)</label>
            <input v-model.number="priceDlg.basic" type="number" min="0" class="wb-input" placeholder="留空不改" />
          </div>
          <div>
            <label class="wb-label">product 售价 (¥)</label>
            <input v-model.number="priceDlg.product" type="number" min="0" class="wb-input" placeholder="留空不改" />
          </div>
        </div>
      </div>
      <footer class="wb-modal-foot">
        <button class="wb-btn wb-btn--ghost" @click="priceDlg.open = false">取消</button>
        <button class="wb-btn wb-btn--primary" :disabled="batching" @click="submitBatchPrice">
          <i class="fa" :class="batching ? 'fa-spinner fa-spin' : 'fa-check'"></i> 确定改价
        </button>
      </footer>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, watch, onMounted } from "vue";
import { useShopStore } from "../../stores/shop";
import { http } from "../../api/http";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";
import WbEmpty from "../../components/WbEmpty.vue";
import WbCategoryPicker from "../../components/WbCategoryPicker.vue";

const shop = useShopStore();

const tabs = [
  { v: "draft", label: "我的采集", icon: "inbox" },
  { v: "edited", label: "已编辑", icon: "check-circle-o" },
  { v: "queue", label: "批量发布队列", icon: "rocket" },
];

const tab = ref("draft");
const items = ref([]);
const total = ref(0);
const loading = ref(false);
const batching = ref(false);
const msg = ref(null);
const selSet = ref(new Set());
const counts = reactive({ draft: null, edited: null });

const filter = reactive({
  q: "",
  subject_ids: [],
  page: 1,
  pageSize: 20,
});

const priceDlg = reactive({ open: false, basic: null, product: null });
const queueDlg = reactive({ open: false, title: "" });

const selectedIds = computed(() => Array.from(selSet.value));
const totalPages = computed(() => (total.value ? Math.max(1, Math.ceil(total.value / filter.pageSize)) : 0));
const allSelected = computed(() => items.value.length > 0 && items.value.every((x) => selSet.value.has(x.nm_id)));
const emptyTitle = computed(() => (tab.value === "draft" ? "采集箱空空如也" : "还没有已编辑的商品"));
const emptyDesc = computed(() =>
  tab.value === "draft"
    ? "到「选品市场」勾选商品后批量认领,商品会出现在这里"
    : "在「我的采集」里完善商品后会自动流转到已编辑",
);

function toggle(id) {
  const s = new Set(selSet.value);
  if (s.has(id)) s.delete(id);
  else s.add(id);
  selSet.value = s;
}
function toggleAll() {
  if (allSelected.value) selSet.value = new Set();
  else selSet.value = new Set(items.value.map((x) => x.nm_id));
}
function onCategoryApply() {
  filter.page = 1;
  load();
}
function switchTab(v) {
  tab.value = v;
  filter.page = 1;
  selSet.value = new Set();
  if (v !== "queue") load();
}

function statusBadge(it) {
  const s = it.status || it.collect_status;
  if (s === 4 || s === "4" || s === "collecting") return "wb-badge--info";
  if (s === 0 || s === "0" || s === "edited") return "wb-badge--success";
  if (s === 5 || s === "5") return "wb-badge--warning";
  if (it.publish_failed || s === "failed") return "wb-badge--danger";
  return "";
}
function statusLabel(it) {
  const s = it.status || it.collect_status;
  if (s === 4 || s === "4" || s === "collecting") return "采集中";
  if (s === 0 || s === "0" || s === "edited") return "已编辑";
  if (s === 5 || s === "5") return "列队中";
  if (it.publish_failed || s === "failed") return "发布失败";
  if (it.wb_published) return "已发布";
  return "—";
}
function fmtPrice(p) {
  if (p == null || p === "") return "—";
  const n = Number(p);
  if (!isFinite(n)) return String(p);
  return n.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
}
function fmtDate(t) {
  if (!t) return "—";
  try {
    const d = new Date(t);
    if (isNaN(d.getTime())) return String(t);
    return d.toLocaleDateString("zh-CN");
  } catch (e) {
    return String(t);
  }
}

async function loadCounts() {
  try {
    const data = await http.get("/api/collected-counts");
    if (data && data.ok) {
      counts.draft = data.draft ?? data.collecting ?? 0;
      counts.edited = data.edited ?? data.unclaimed ?? 0;
    }
  } catch (e) {}
}

async function load() {
  if (tab.value === "queue") return;
  loading.value = true;
  msg.value = null;
  try {
    const view = tab.value; // draft | edited
    const q = {
      view,
      omit_total: 1,
      page: filter.page,
      page_size: filter.pageSize,
      list_search: filter.q || undefined,
      subject_ids:
        filter.subject_ids && filter.subject_ids.length
          ? filter.subject_ids.join(",")
          : undefined,
    };
    const data = await http.get("/api/collected-products", { query: q });
    if (!data.ok) throw new Error(data.error || "加载失败");
    items.value = data.items || [];
    // 每次加载后顺便拉一次 counts
    if (filter.page === 1) loadCounts();
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    items.value = [];
  } finally {
    loading.value = false;
  }
}

async function batchDelete() {
  if (!selectedIds.value.length) return;
  if (!confirm(`确认从采集箱删除 ${selectedIds.value.length} 件商品?(不删除选品市场总表)`)) return;
  batching.value = true;
  msg.value = null;
  try {
    const data = await http.post("/api/collected-products/delete", {
      nm_ids: selectedIds.value.map(Number),
    });
    if (!data.ok) throw new Error(data.error || "删除失败");
    msg.value = { err: false, text: `已删除 ${data.deleted || selectedIds.value.length} 件` };
    selSet.value = new Set();
    await load();
  } catch (e) {
    msg.value = { err: true, text: e.message || "删除失败" };
  } finally {
    batching.value = false;
  }
}

async function batchPublish() {
  if (!shop.currentSid) {
    msg.value = { err: true, text: "请先在顶栏选择店铺" };
    return;
  }
  if (!selectedIds.value.length) return;
  if (!confirm(`确认把 ${selectedIds.value.length} 件商品批量发布到店铺 ${shop.currentShopName}?`)) return;
  batching.value = true;
  msg.value = null;
  try {
    const data = await http.post("/api/collected-products/publish", {
      seller_sid: shop.currentSid,
      nm_ids: selectedIds.value.map(Number),
    });
    if (!data.ok) throw new Error(data.error || "发布失败");
    msg.value = {
      err: false,
      text: `发布请求已提交:${data.submitted || selectedIds.value.length} 件。请在 legacy 队列页观察进度。`,
    };
    selSet.value = new Set();
    await load();
  } catch (e) {
    msg.value = { err: true, text: e.message || "发布失败" };
  } finally {
    batching.value = false;
  }
}

function openPriceDialog() {
  priceDlg.basic = null;
  priceDlg.product = null;
  priceDlg.open = true;
}
function openQueueDialog() {
  queueDlg.title = "";
  queueDlg.open = true;
}
async function submitCreateTask() {
  if (!selectedIds.value.length) return;
  batching.value = true;
  msg.value = null;
  try {
    const data = await http.post("/api/excel-tasks/create", {
      nm_ids: selectedIds.value.map(Number),
      title: queueDlg.title.trim() || undefined,
    });
    if (!data.ok) throw new Error(data.error || "创建失败");
    msg.value = { err: false, text: `任务 ${data.task_id} 已创建,前往批量任务中心跟踪进度` };
    queueDlg.open = false;
    selSet.value = new Set();
    await load();
  } catch (e) {
    msg.value = { err: true, text: e.message || "创建失败" };
  } finally {
    batching.value = false;
  }
}
async function submitBatchPrice() {
  if (priceDlg.basic == null && priceDlg.product == null) {
    msg.value = { err: true, text: "请至少填写一个价格字段" };
    return;
  }
  batching.value = true;
  msg.value = null;
  try {
    const body = { nm_ids: selectedIds.value.map(Number) };
    if (priceDlg.basic != null && priceDlg.basic !== "") body.price_basic = Number(priceDlg.basic);
    if (priceDlg.product != null && priceDlg.product !== "") body.price_product = Number(priceDlg.product);
    const data = await http.post("/api/collected-products/batch-price-stock", body);
    if (!data.ok) throw new Error(data.error || "改价失败");
    msg.value = { err: false, text: `已更新 ${data.updated || selectedIds.value.length} 件` };
    priceDlg.open = false;
    await load();
  } catch (e) {
    msg.value = { err: true, text: e.message || "改价失败" };
  } finally {
    batching.value = false;
  }
}

watch(() => shop.currentSid, () => {
  selSet.value = new Set();
  load();
});

onMounted(() => {
  console.log("[wb-view] CollectedProductsView mounted, calling load()");
  loadCounts();
  load();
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
.text-clamp-2 { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.wb-mini-img {
  width: 48px;
  height: 48px;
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
  font-size: 18px;
}
.wb-empty {
  padding: 48px 20px;
  text-align: center;
  color: var(--wb2-text-3);
}
.wb-empty i.fa { font-size: 38px; color: var(--wb2-text-4); margin-bottom: 10px; display: block; }
.wb-empty .title { font-size: 14px; }
.wb-empty .desc { font-size: 12px; color: var(--wb2-text-4); margin-top: 4px; }

/* Modal */
.wb-modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(17, 24, 39, 0.4);
  z-index: 1050;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 40px;
}
.wb-modal {
  width: min(480px, 100%);
  background: #fff;
  border-radius: 14px;
  box-shadow: var(--wb2-shadow-lg);
  overflow: hidden;
}
.wb-modal-head {
  padding: 14px 18px;
  border-bottom: 1px solid var(--wb2-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.wb-modal-head h3 { margin: 0; font-size: 15px; font-weight: 600; }
.wb-modal-body { padding: 18px; }
.wb-modal-foot {
  padding: 12px 18px;
  border-top: 1px solid var(--wb2-border);
  display: flex;
  gap: 8px;
  justify-content: flex-end;
}
.wb-ep-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.wb-ep-row .wb-label { margin-bottom: 6px; }
</style>
