<template>
  <WbPageHeader title="FBW 供应" subtitle="仓库接收系数 · 组货可行性校验 · 供货单列表(代理 supplies-api)">
    <template #actions>
      <button class="wb-btn wb-btn--default" :disabled="loading" @click="refreshAll">
        <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i> 刷新
      </button>
    </template>
  </WbPageHeader>

  <div v-if="!shop.currentSid" class="wb-alert" style="margin-bottom: 14px;">
    <i class="fa fa-info-circle"></i>
    <span>请先在顶栏选择店铺。FBW 供应接口需 Token 含 "Supplies" / "Marketplace" 权限。</span>
  </div>

  <div class="wb-tabs">
    <button class="wb-tab" :class="{ 'is-active': tab === 'options' }" @click="tab = 'options'">
      <i class="fa fa-cubes" style="margin-right: 4px;"></i> 组货校验
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'coefficients' }" @click="switchCoeff">
      <i class="fa fa-percent" style="margin-right: 4px;"></i> 仓库接收系数
    </button>
    <button class="wb-tab" :class="{ 'is-active': tab === 'supplies' }" @click="switchSupplies">
      <i class="fa fa-archive" style="margin-right: 4px;"></i> 供货单
    </button>
  </div>

  <div v-if="msg" class="wb-alert" :class="msg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin-bottom: 10px;">
    <i class="fa" :class="msg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
    <span>{{ msg.text }}</span>
  </div>

  <!-- ========== 组货校验 ========== -->
  <div v-if="tab === 'options'">
    <WbCard title="商品清单">
      <template #extra>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="addBarcodeRow">
          <i class="fa fa-plus"></i> 添加一行
        </button>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="bulkPasteDlg = true">
          <i class="fa fa-clipboard"></i> 粘贴 barcodes
        </button>
      </template>
      <table class="wb-table" v-if="items.length">
        <thead>
          <tr>
            <th style="width: 60%;">条形码 (barcode)</th>
            <th style="width: 30%;">数量</th>
            <th style="width: 60px;"></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(it, i) in items" :key="i">
            <td><input v-model="it.barcode" class="wb-input mono" placeholder="barcode" /></td>
            <td><input v-model.number="it.quantity" type="number" min="1" class="wb-input" /></td>
            <td><button class="wb-btn wb-btn--ghost wb-btn--sm" @click="removeBarcodeRow(i)"><i class="fa fa-trash"></i></button></td>
          </tr>
        </tbody>
      </table>
      <div v-else class="small text-muted">点击右上"添加一行"或"粘贴 barcodes"开始。</div>
    </WbCard>

    <WbCard title="目标仓库(可选)" style="margin-top: 12px;">
      <p class="small text-muted">
        留空表示查询全部可用仓库;指定仓库时只返回该仓库的装箱可行性。
      </p>
      <select v-model="optionsForm.warehouseID" class="wb-input" style="max-width: 360px;">
        <option value="">全部仓库</option>
        <option v-for="w in warehouses" :key="w.ID || w.id" :value="w.ID || w.id">
          {{ w.name || w.warehouseName || "—" }} · #{{ w.ID || w.id }}
        </option>
      </select>
      <div style="display: flex; gap: 8px; margin-top: 14px;">
        <button
          class="wb-btn wb-btn--primary"
          :disabled="checking || !items.length || !shop.currentSid"
          @click="checkAcceptance"
        >
          <i class="fa" :class="checking ? 'fa-spinner fa-spin' : 'fa-check-circle'"></i>
          {{ checking ? "校验中…" : "校验可接受性" }}
        </button>
        <button class="wb-btn wb-btn--ghost" @click="resetOptions">清空</button>
      </div>
    </WbCard>

    <WbCard v-if="optionsResult" title="校验结果" style="margin-top: 12px;" body-class="wb-card-body--flush">
      <table class="wb-table">
        <thead>
          <tr>
            <th>barcode</th>
            <th>数量</th>
            <th>结果</th>
            <th>错误</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(r, i) in optionsResult.result || []" :key="i">
            <td class="mono">{{ r.barcode || "—" }}</td>
            <td>{{ r.quantity || "—" }}</td>
            <td>
              <span v-if="!r.error || !r.error.title" class="wb-badge wb-badge--success"><i class="fa fa-check"></i> 可接受</span>
              <span v-else class="wb-badge wb-badge--danger"><i class="fa fa-times"></i> 不可接受</span>
            </td>
            <td class="small text-muted">
              <div v-if="r.error && r.error.title">{{ r.error.title }}</div>
              <div v-if="r.error && r.error.detail">{{ r.error.detail }}</div>
            </td>
          </tr>
          <tr v-if="!optionsResult.result || !optionsResult.result.length">
            <td colspan="4" class="small text-muted" style="padding: 20px; text-align: center;">
              无返回结果
            </td>
          </tr>
        </tbody>
      </table>
      <pre v-if="rawDebug" class="wb-debug">{{ JSON.stringify(optionsResult, null, 2).slice(0, 3000) }}</pre>
      <div style="padding: 8px 16px;">
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="rawDebug = !rawDebug">
          <i class="fa" :class="rawDebug ? 'fa-eye-slash' : 'fa-eye'"></i>
          {{ rawDebug ? "隐藏" : "显示" }} Raw JSON
        </button>
      </div>
    </WbCard>
  </div>

  <!-- ========== 仓库接收系数 ========== -->
  <div v-else-if="tab === 'coefficients'">
    <WbCard body-class="wb-card-body--tight">
      <div class="wb-toolbar" style="margin: 0; border: 0; padding: 4px 0;">
        <span class="small text-muted">查看未来 ~14 天各仓库接收能力 · 0=关闭 · 1=正常 · &gt;1=加价</span>
        <div style="flex: 1 1 auto;"></div>
        <button class="wb-btn wb-btn--primary wb-btn--sm" :disabled="loading" @click="loadCoefficients">
          <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i>
          加载
        </button>
      </div>
    </WbCard>
    <WbCard body-class="wb-card-body--flush" style="margin-top: 10px;">
      <WbEmpty v-if="!loading && !coeffRows.length" icon="percent" title="暂无数据" desc="点击上方加载,或切换店铺重试" />
      <div v-else-if="loading" class="wb-empty"><i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div></div>
      <table v-else class="wb-table">
        <thead>
          <tr>
            <th>仓库</th>
            <th>日期</th>
            <th style="width: 120px;">装箱类型</th>
            <th style="width: 110px; text-align: right;">系数</th>
            <th>备注</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(r, i) in coeffRows" :key="i">
            <td>
              <div style="font-weight: 600;">{{ r.warehouseName || "—" }}</div>
              <div class="small text-muted mono">#{{ r.warehouseID }}</div>
            </td>
            <td class="small">{{ (r.date || "").slice(0, 10) }}</td>
            <td class="small">{{ r.boxTypeName || r.boxType || "—" }}</td>
            <td style="text-align: right;">
              <span class="wb-badge" :class="coeffBadge(r.coefficient)">
                {{ r.coefficient }}
              </span>
            </td>
            <td class="small text-muted">{{ coeffLabel(r) }}</td>
          </tr>
        </tbody>
      </table>
    </WbCard>
  </div>

  <!-- ========== 供货单列表 ========== -->
  <div v-else-if="tab === 'supplies'">
    <WbCard body-class="wb-card-body--flush">
      <WbEmpty v-if="!loading && !supplies.length" icon="archive" title="无供货单" />
      <div v-else-if="loading" class="wb-empty"><i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div></div>
      <table v-else class="wb-table">
        <thead>
          <tr>
            <th>供货单 ID</th>
            <th>名称</th>
            <th>状态</th>
            <th>仓库</th>
            <th>创建时间</th>
            <th>商品数</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(s, i) in supplies" :key="i">
            <td class="mono">{{ s.supplyID || s.id || "—" }}</td>
            <td>{{ s.name || "—" }}</td>
            <td>
              <span class="wb-badge" :class="supplyStatusBadge(s)">
                {{ s.status || s.state || "—" }}
              </span>
            </td>
            <td class="small">{{ s.warehouseName || s.warehouseID || "—" }}</td>
            <td class="small text-muted">{{ fmtTime(s.createdAt || s.date) }}</td>
            <td>{{ s.cargoCount || s.itemCount || "—" }}</td>
          </tr>
        </tbody>
      </table>
    </WbCard>
    <p class="small text-muted" style="margin-top: 10px; text-align: center;">
      <i class="fa fa-info-circle"></i>
      这里是 FBW 供应 (Fulfilled by Wildberries,入库到 WB 仓);FBS 卖家自仓订单看 <router-link :to="{ name: 'fbs-orders' }">订单管理</router-link>。
    </p>
  </div>

  <!-- ========== 批量粘贴 barcodes ========== -->
  <div v-if="bulkPasteDlg" class="wb-modal-overlay" @click.self="bulkPasteDlg = false">
    <div class="wb-modal">
      <header class="wb-modal-head">
        <h3>批量粘贴 barcodes</h3>
        <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="bulkPasteDlg = false"><i class="fa fa-times"></i></button>
      </header>
      <div class="wb-modal-body">
        <p class="small text-muted">每行一个条形码;可选数量用制表符或空格分隔,如 <code class="mono">2000000123456 5</code>;不写数量默认 1。</p>
        <textarea v-model="bulkRaw" class="wb-input mono" rows="8" placeholder="2000000123456&#10;2000000123457 3" />
      </div>
      <footer class="wb-modal-foot">
        <button class="wb-btn wb-btn--ghost" @click="bulkPasteDlg = false">取消</button>
        <button class="wb-btn wb-btn--primary" @click="applyBulkPaste">导入</button>
      </footer>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, watch, onMounted } from "vue";
import { useShopStore } from "../../stores/shop";
import { http } from "../../api/http";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";
import WbEmpty from "../../components/WbEmpty.vue";

const shop = useShopStore();

const tab = ref("options");
const loading = ref(false);
const checking = ref(false);
const msg = ref(null);

const items = ref([
  { barcode: "", quantity: 1 },
]);
const optionsForm = reactive({ warehouseID: "" });
const warehouses = ref([]);
const optionsResult = ref(null);
const rawDebug = ref(false);

const coeffRows = ref([]);
const supplies = ref([]);

const bulkPasteDlg = ref(false);
const bulkRaw = ref("");

function addBarcodeRow() {
  items.value.push({ barcode: "", quantity: 1 });
}
function removeBarcodeRow(i) {
  items.value.splice(i, 1);
  if (!items.value.length) items.value.push({ barcode: "", quantity: 1 });
}
function resetOptions() {
  items.value = [{ barcode: "", quantity: 1 }];
  optionsForm.warehouseID = "";
  optionsResult.value = null;
}

function applyBulkPaste() {
  const rows = [];
  String(bulkRaw.value || "")
    .split(/\r?\n/)
    .forEach((line) => {
      const t = line.trim();
      if (!t) return;
      const parts = t.split(/[\s\t]+/);
      const bc = (parts[0] || "").trim();
      let qty = parseInt(parts[1] || "1", 10);
      if (!isFinite(qty) || qty < 1) qty = 1;
      if (bc) rows.push({ barcode: bc, quantity: qty });
    });
  if (rows.length) items.value = rows;
  bulkPasteDlg.value = false;
  bulkRaw.value = "";
}

async function loadWarehouses() {
  if (!shop.currentSid) return;
  try {
    const data = await http.get("/api/wb/fbw/warehouses", { query: { seller_sid: shop.currentSid } });
    if (data.ok) {
      const inner = data.data;
      warehouses.value = Array.isArray(inner) ? inner : (inner.warehouses || inner.data || []);
    }
  } catch (e) {
    warehouses.value = [];
  }
}

async function checkAcceptance() {
  checking.value = true;
  msg.value = null;
  optionsResult.value = null;
  try {
    const valid = items.value.filter((x) => (x.barcode || "").trim());
    if (!valid.length) throw new Error("至少输入 1 个 barcode");
    const data = await http.post("/api/wb/fbw/acceptance/options", {
      seller_sid: shop.currentSid,
      warehouseID: optionsForm.warehouseID || undefined,
      items: valid.map((x) => ({
        barcode: x.barcode.trim(),
        quantity: Math.max(1, parseInt(x.quantity, 10) || 1),
      })),
    });
    if (!data.ok) throw new Error(data.error || "校验失败");
    optionsResult.value = data.data || {};
  } catch (e) {
    msg.value = { err: true, text: e.message || "校验失败" };
  } finally {
    checking.value = false;
  }
}

function coeffBadge(v) {
  const n = Number(v);
  if (n === 0) return "wb-badge--danger";
  if (n <= 1) return "wb-badge--success";
  return "wb-badge--warning";
}
function coeffLabel(r) {
  const n = Number(r.coefficient);
  if (n === 0) return "不接收";
  if (n <= 1) return "正常接收";
  if (n <= 3) return "加价接收";
  return `高溢价 ×${n}`;
}

async function loadCoefficients() {
  if (!shop.currentSid) return;
  loading.value = true;
  msg.value = null;
  try {
    const data = await http.get("/api/wb/fbw/acceptance/coefficients", {
      query: { seller_sid: shop.currentSid },
    });
    if (!data.ok) throw new Error(data.error || "加载失败");
    const inner = data.data;
    coeffRows.value = Array.isArray(inner) ? inner : (inner.data || inner.coefficients || []);
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    coeffRows.value = [];
  } finally {
    loading.value = false;
  }
}

function switchCoeff() {
  tab.value = "coefficients";
  if (!coeffRows.value.length) loadCoefficients();
}
function switchSupplies() {
  tab.value = "supplies";
  if (!supplies.value.length) loadSupplies();
}

async function loadSupplies() {
  if (!shop.currentSid) return;
  loading.value = true;
  msg.value = null;
  try {
    const data = await http.get("/api/wb/fbw/supplies/list", {
      query: { seller_sid: shop.currentSid, limit: 50 },
    });
    if (!data.ok) throw new Error(data.error || "加载失败");
    const inner = data.data;
    supplies.value = Array.isArray(inner) ? inner : (inner.supplies || inner.data || []);
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    supplies.value = [];
  } finally {
    loading.value = false;
  }
}

function supplyStatusBadge(s) {
  const st = String(s.status || s.state || "").toLowerCase();
  if (st.includes("close") || st.includes("done") || st.includes("accept")) return "wb-badge--success";
  if (st.includes("plan") || st.includes("draft")) return "wb-badge--info";
  if (st.includes("cancel") || st.includes("reject")) return "wb-badge--danger";
  return "wb-badge--warning";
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

async function refreshAll() {
  await loadWarehouses();
  if (tab.value === "options") {
    // nothing auto
  } else if (tab.value === "coefficients") await loadCoefficients();
  else if (tab.value === "supplies") await loadSupplies();
}

watch(() => shop.currentSid, () => {
  if (!shop.currentSid) return;
  loadWarehouses();
  if (tab.value === "coefficients") loadCoefficients();
  if (tab.value === "supplies") loadSupplies();
});
onMounted(() => {
  if (shop.currentSid) loadWarehouses();
});
</script>

<style scoped>
.wb-toolbar { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
.wb-toolbar-group { display: flex; gap: 6px; align-items: center; }

.wb-table { width: 100%; border-collapse: collapse; font-size: 13px; }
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
}
.wb-table tbody tr:hover { background: var(--wb2-bg-hover); }

.mono { font-family: ui-monospace, Consolas, monospace; }
.small { font-size: 12px; }
.text-muted { color: var(--wb2-text-3); }

.wb-empty { padding: 48px 20px; text-align: center; color: var(--wb2-text-3); }
.wb-empty i.fa { font-size: 38px; color: var(--wb2-text-4); margin-bottom: 10px; display: block; }
.wb-empty .title { font-size: 14px; }
.wb-empty .desc { font-size: 12px; color: var(--wb2-text-4); margin-top: 4px; }

.wb-debug {
  margin: 8px 16px;
  padding: 10px;
  background: var(--wb2-bg-subtle);
  border-radius: 6px;
  font-size: 11px;
  max-height: 320px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
}

.wb-modal-overlay {
  position: fixed; inset: 0;
  background: rgba(17, 24, 39, 0.4);
  z-index: 1050;
  display: flex; align-items: center; justify-content: center;
  padding: 40px;
}
.wb-modal {
  width: min(520px, 100%);
  background: #fff;
  border-radius: 14px;
  box-shadow: var(--wb2-shadow-lg);
  overflow: hidden;
}
.wb-modal-head {
  padding: 14px 18px;
  border-bottom: 1px solid var(--wb2-border);
  display: flex; align-items: center; justify-content: space-between;
}
.wb-modal-head h3 { margin: 0; font-size: 15px; font-weight: 600; }
.wb-modal-body { padding: 18px; }
.wb-modal-foot {
  padding: 12px 18px;
  border-top: 1px solid var(--wb2-border);
  display: flex; gap: 8px; justify-content: flex-end;
}
</style>
