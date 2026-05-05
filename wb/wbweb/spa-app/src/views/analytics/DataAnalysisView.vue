<template>
  <WbPageHeader title="数据分析" subtitle="销售漏斗明细:曝光 / 加购 / 下单 / 支付 / 取消 / 转化率">
    <template #actions>
      <button class="wb-btn wb-btn--ghost" :disabled="loading" @click="reset">
        <i class="fa fa-undo"></i> 重置
      </button>
      <button class="wb-btn wb-btn--primary" :disabled="loading || !shop.currentSid" @click="query">
        <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-search'"></i>
        {{ loading ? "查询中…" : "查询" }}
      </button>
    </template>
  </WbPageHeader>

  <div v-if="!shop.currentSid" class="wb-alert" style="margin-bottom: 14px;">
    <i class="fa fa-info-circle"></i>
    <span>请先在顶栏选择店铺。</span>
  </div>

  <!-- 查询表单 -->
  <WbCard title="查询条件">
    <div class="da-grid">
      <div>
        <label class="wb-label">统计区间</label>
        <div style="display: flex; gap: 6px; align-items: center;">
          <input type="date" v-model="form.selected_start" class="wb-input" />
          <span style="color: var(--wb2-text-4);">至</span>
          <input type="date" v-model="form.selected_end" class="wb-input" />
        </div>
      </div>
      <div>
        <label class="wb-label">快捷区间</label>
        <div style="display: flex; gap: 4px; flex-wrap: wrap;">
          <button v-for="q in quickRanges" :key="q.v"
            class="wb-btn wb-btn--ghost wb-btn--sm"
            @click="applyQuickRange(q.v)"
          >{{ q.label }}</button>
        </div>
      </div>
      <div>
        <label class="wb-label">
          <input type="checkbox" v-model="form.compareOn" />
          开启对比区间
        </label>
        <div style="display: flex; gap: 6px; align-items: center;">
          <input type="date" v-model="form.past_start" class="wb-input" :disabled="!form.compareOn" />
          <span style="color: var(--wb2-text-4);">至</span>
          <input type="date" v-model="form.past_end" class="wb-input" :disabled="!form.compareOn" />
        </div>
      </div>
    </div>

    <div class="da-grid" style="margin-top: 12px;">
      <div>
        <label class="wb-label">nm IDs</label>
        <input v-model="form.nm_ids" class="wb-input" placeholder="多个 nm 用逗号分隔" />
      </div>
      <div>
        <label class="wb-label">品牌</label>
        <input v-model="form.brand_names" class="wb-input" placeholder="多个品牌用逗号分隔" />
      </div>
      <div>
        <label class="wb-label">类目 ID</label>
        <input v-model="form.subject_ids" class="wb-input" placeholder="subject id,多个用逗号" />
      </div>
      <div>
        <label class="wb-label">标签 ID</label>
        <input v-model="form.tag_ids" class="wb-input" placeholder="tag id,多个用逗号" />
      </div>
    </div>

    <div class="da-grid" style="margin-top: 12px;">
      <div>
        <label class="wb-label">排序字段</label>
        <select v-model="form.order_by_field" class="wb-input">
          <option v-for="f in orderFields" :key="f.v" :value="f.v">{{ f.label }}</option>
        </select>
      </div>
      <div>
        <label class="wb-label">排序方向</label>
        <select v-model="form.order_by_mode" class="wb-input">
          <option value="desc">降序</option>
          <option value="asc">升序</option>
        </select>
      </div>
      <div>
        <label class="wb-label">每页条数</label>
        <input type="number" v-model.number="form.limit" min="1" max="1000" class="wb-input" />
      </div>
      <div>
        <label class="wb-label">
          <input type="checkbox" v-model="form.skip_deleted_nm" />
          排除已删除商品
        </label>
      </div>
    </div>
  </WbCard>

  <!-- 状态栏 / 分页 -->
  <div class="da-statbar">
    <span class="small" :class="err ? 'text-danger' : 'text-muted'">{{ status }}</span>
    <div style="flex: 1 1 auto;"></div>
    <button class="wb-btn wb-btn--ghost wb-btn--sm" :disabled="mode !== 'funnel' || !items.length" @click="loadTrash">
      <i class="fa fa-trash"></i> 回收站
    </button>
    <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="loading || form.offset <= 0" @click="prevPage">上一页</button>
    <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="loading || items.length < form.limit" @click="nextPage">下一页</button>
  </div>

  <!-- 明细表 -->
  <WbCard body-class="wb-card-body--flush" style="margin-top: 8px;">
    <WbEmpty v-if="!loading && !items.length && mode === 'idle'" icon="search" title="请先点击查询" desc="选择店铺、日期和筛选条件后再执行查询" />
    <WbEmpty v-else-if="!loading && !items.length" icon="inbox" title="暂无数据" desc="当前区间没有可展示的数据" />
    <div v-else-if="loading" class="wb-empty">
      <i class="fa fa-spinner fa-spin"></i><div class="title">查询中…</div>
    </div>
    <div v-else style="overflow-x: auto;">
      <table class="wb-table wb-table--dense">
        <thead>
          <tr>
            <th>商品</th>
            <th>类目</th>
            <th>发布</th>
            <th>曝光</th>
            <th>加购</th>
            <th>下单</th>
            <th>下单额</th>
            <th>支付</th>
            <th>支付额</th>
            <th>取消</th>
            <th>均价</th>
            <th>收藏</th>
            <th title="加购率">加购%</th>
            <th title="加购→下单">下单%</th>
            <th title="下单→支付">支付%</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(it, i) in items" :key="i">
            <td>
              <div style="display: flex; gap: 8px; align-items: center;">
                <img v-if="photoUrl(it)" :src="photoUrl(it)" class="da-thumb" />
                <div style="min-width: 0;">
                  <div class="text-clamp-2" style="font-weight: 500;">{{ prodTitle(it) || "—" }}</div>
                  <div class="small text-muted mono">nm {{ prodNm(it) }}</div>
                </div>
              </div>
            </td>
            <td class="small">{{ subjectName(it) }}</td>
            <td class="small text-muted">{{ releaseDate(it) }}</td>
            <td>{{ cell(it, "openCount") }}</td>
            <td>{{ cell(it, "cartCount") }}</td>
            <td>{{ cell(it, "orderCount") }}</td>
            <td>{{ cell(it, "orderSum") }}</td>
            <td>{{ cell(it, "buyoutCount") }}</td>
            <td>{{ cell(it, "buyoutSum") }}</td>
            <td>{{ cell(it, "cancelCount") }}</td>
            <td>{{ cell(it, "avgPrice") }}</td>
            <td>{{ cell(it, "addToWishlist") }}</td>
            <td>{{ conv(it, "addToCartPercent") }}</td>
            <td>{{ conv(it, "cartToOrderPercent") }}</td>
            <td>{{ conv(it, "buyoutPercent") }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </WbCard>

  <p class="small text-muted" style="margin-top: 10px; text-align: center;">
    <i class="fa fa-info-circle"></i>
    数据来自 Wildberries 销售漏斗 API。对比模式下每个单元格会显示"当前/对比/环比%"。
  </p>
</template>

<script setup>
import { reactive, ref, computed, watch, onMounted } from "vue";
import { useShopStore } from "../../stores/shop";
import { http } from "../../api/http";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";
import WbEmpty from "../../components/WbEmpty.vue";

const shop = useShopStore();

const items = ref([]);
const loading = ref(false);
const status = ref("请先点击查询");
const err = ref(false);
const mode = ref("idle"); // idle / funnel / trash

function today() {
  const d = new Date();
  return d.toISOString().slice(0, 10);
}
function daysAgo(n) {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return d.toISOString().slice(0, 10);
}

const form = reactive({
  selected_start: daysAgo(7),
  selected_end: today(),
  compareOn: false,
  past_start: "",
  past_end: "",
  nm_ids: "",
  brand_names: "",
  subject_ids: "",
  tag_ids: "",
  skip_deleted_nm: true,
  limit: 100,
  offset: 0,
  order_by_field: "openCard",
  order_by_mode: "desc",
});

const orderFields = [
  { v: "openCard", label: "打开商品页" },
  { v: "cartCount", label: "加购数" },
  { v: "orderCount", label: "下单数" },
  { v: "orderSum", label: "下单金额" },
  { v: "buyoutCount", label: "支付数" },
  { v: "buyoutSum", label: "支付金额" },
  { v: "cancelCount", label: "取消数" },
  { v: "avgPrice", label: "均价" },
  { v: "addToWishlist", label: "收藏数" },
];

const quickRanges = [
  { v: "today", label: "今天" },
  { v: "yesterday", label: "昨天" },
  { v: "d7", label: "近 7 天" },
  { v: "d14", label: "近 14 天" },
  { v: "d30", label: "近 30 天" },
];

function applyQuickRange(v) {
  if (v === "today") {
    form.selected_start = today();
    form.selected_end = today();
  } else if (v === "yesterday") {
    form.selected_start = daysAgo(1);
    form.selected_end = daysAgo(1);
  } else if (v === "d7") {
    form.selected_start = daysAgo(6);
    form.selected_end = today();
  } else if (v === "d14") {
    form.selected_start = daysAgo(13);
    form.selected_end = today();
  } else if (v === "d30") {
    form.selected_start = daysAgo(29);
    form.selected_end = today();
  }
}

function reset() {
  form.selected_start = daysAgo(7);
  form.selected_end = today();
  form.compareOn = false;
  form.past_start = "";
  form.past_end = "";
  form.nm_ids = "";
  form.brand_names = "";
  form.subject_ids = "";
  form.tag_ids = "";
  form.skip_deleted_nm = true;
  form.limit = 100;
  form.offset = 0;
  form.order_by_field = "openCard";
  form.order_by_mode = "desc";
  items.value = [];
  status.value = "请先点击查询";
  err.value = false;
  mode.value = "idle";
}

function csvText(s) {
  const t = String(s || "").trim();
  if (!t) return null;
  const arr = t.split(",").map((x) => x.trim()).filter(Boolean);
  return arr.length ? arr : null;
}
function csvInts(s) {
  const arr = csvText(s);
  if (!arr) return null;
  const out = arr.map((x) => parseInt(x, 10)).filter((n) => !isNaN(n));
  return out.length ? out : null;
}

function collectBody() {
  return {
    seller_sid: shop.currentSid,
    selected_start: form.selected_start,
    selected_end: form.selected_end,
    past_start: form.compareOn ? form.past_start || null : null,
    past_end: form.compareOn ? form.past_end || null : null,
    nm_ids: csvInts(form.nm_ids),
    brand_names: csvText(form.brand_names),
    subject_ids: csvInts(form.subject_ids),
    tag_ids: csvInts(form.tag_ids),
    skip_deleted_nm: form.skip_deleted_nm,
    limit: form.limit,
    offset: form.offset,
    order_by_field: form.order_by_field,
    order_by_mode: form.order_by_mode,
  };
}

async function query() {
  if (!shop.currentSid) {
    err.value = true;
    status.value = "请先选择店铺";
    return;
  }
  const body = collectBody();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(body.selected_start) || !/^\d{4}-\d{2}-\d{2}$/.test(body.selected_end)) {
    err.value = true;
    status.value = "统计区间格式错误";
    return;
  }
  if (form.compareOn && (!body.past_start || !body.past_end)) {
    err.value = true;
    status.value = "开启对比时必须填写对比区间";
    return;
  }
  loading.value = true;
  err.value = false;
  status.value = "查询中…";
  mode.value = "funnel";
  try {
    const data = await http.post("/api/analytics/funnel", body);
    if (!data || !data.ok) throw new Error((data && data.error) || "查询失败");
    items.value = ((data.data || {}).products) || [];
    status.value = `本页 ${items.value.length} 条${form.compareOn ? "(带对比)" : ""}`;
  } catch (e) {
    err.value = true;
    status.value = e.message || "查询失败";
    items.value = [];
  } finally {
    loading.value = false;
  }
}

async function loadTrash() {
  if (!shop.currentSid) return;
  loading.value = true;
  err.value = false;
  status.value = "加载回收站…";
  mode.value = "trash";
  try {
    const data = await http.get("/api/analytics/trash", {
      query: { seller_sid: shop.currentSid, limit: 200 },
    });
    if (!data || !data.ok) throw new Error((data && data.error) || "加载失败");
    items.value = data.items || [];
    status.value = `回收站 ${items.value.length} 条`;
  } catch (e) {
    err.value = true;
    status.value = e.message || "加载失败";
  } finally {
    loading.value = false;
  }
}

function prevPage() {
  if (form.offset <= 0) return;
  form.offset = Math.max(0, form.offset - form.limit);
  query();
}
function nextPage() {
  if (items.value.length < form.limit) return;
  form.offset += form.limit;
  query();
}

// --- 行解析 ---
function prodOf(it) {
  if (mode.value === "trash") return it.nomenclature || it.card || it || {};
  return it.product || it;
}
function prodNm(it) {
  const p = prodOf(it);
  return p.nmId ?? p.nmID ?? p.nm_id ?? "—";
}
function prodTitle(it) {
  const p = prodOf(it);
  return p.title || p.imt_name || p.imtName || "";
}
function photoUrl(it) {
  const p = prodOf(it);
  if (p.imageUrl) return p.imageUrl;
  if (Array.isArray(p.photos) && p.photos[0]) {
    const ph = p.photos[0];
    if (typeof ph === "string") return ph;
    if (ph.hq || ph.url || ph.tm) return ph.hq || ph.url || ph.tm;
  }
  return "";
}
function subjectName(it) {
  const p = prodOf(it);
  return p.subjectNameZh || p.subjectName || p.subject || "—";
}
function releaseDate(it) {
  const p = prodOf(it);
  return (p.publishDate || p.createdAt || "").slice(0, 10) || "—";
}
function toNum(v) {
  if (v == null || v === "") return null;
  const n = Number(v);
  return isFinite(n) ? n : null;
}
function fmtN(v) {
  const n = toNum(v);
  if (n == null) return "—";
  if (Math.abs(n) >= 10000) return (n / 10000).toFixed(1) + "万";
  return Number.isInteger(n) ? String(n) : n.toFixed(2);
}

function cell(it, key) {
  if (mode.value === "trash") return "—";
  const st = it.statistic || it.statistics || {};
  const selected = st.selected || st || {};
  const past = st.past || {};
  const cur = selected[key];
  const p = past[key];
  if (!form.compareOn || p == null) return fmtN(cur);
  const c = toNum(cur);
  const pp = toNum(p);
  if (c == null) return "—";
  if (pp == null) return fmtN(cur);
  if (c === pp) return `${fmtN(c)} = ${fmtN(pp)}`;
  const pct = pp === 0 ? "∞" : (((c - pp) / pp) * 100).toFixed(1);
  const arrow = c > pp ? "↑" : "↓";
  return `${fmtN(c)} ${arrow} ${pct}%`;
}
function conv(it, key) {
  if (mode.value === "trash") return "—";
  const st = it.statistic || it.statistics || {};
  const selected = (st.selected || st || {}).conversions || {};
  const past = (st.past || {}).conversions || {};
  const cur = selected[key];
  const p = past[key];
  if (cur == null) return "—";
  if (!form.compareOn) return fmtN(cur) + "%";
  const c = toNum(cur);
  const pp = toNum(p);
  if (pp == null || c == null) return c != null ? fmtN(c) + "%" : "—";
  const delta = (c - pp).toFixed(1);
  const arrow = c >= pp ? "↑" : "↓";
  return `${fmtN(c)}% ${arrow} ${delta}pt`;
}

watch(() => shop.currentSid, () => {
  items.value = [];
  status.value = "请先点击查询";
  mode.value = "idle";
  form.offset = 0;
});
onMounted(() => {
  // 不自动查询,等用户点查询
});
</script>

<style scoped>
.da-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 12px;
}
.da-statbar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: var(--wb2-bg-subtle);
  border-radius: 8px;
  margin-top: 12px;
}
.wb-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}
.wb-table--dense thead th {
  background: var(--wb2-bg-subtle);
  padding: 8px 10px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--wb2-text-3);
  border-bottom: 1px solid var(--wb2-border);
  text-align: right;
  white-space: nowrap;
}
.wb-table--dense thead th:first-child,
.wb-table--dense thead th:nth-child(2),
.wb-table--dense thead th:nth-child(3) { text-align: left; }
.wb-table--dense tbody td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--wb2-divider);
  vertical-align: middle;
  font-variant-numeric: tabular-nums;
  text-align: right;
  white-space: nowrap;
}
.wb-table--dense tbody td:first-child,
.wb-table--dense tbody td:nth-child(2),
.wb-table--dense tbody td:nth-child(3) { text-align: left; white-space: normal; }
.wb-table--dense tbody tr:hover { background: var(--wb2-bg-hover); }
.da-thumb { width: 36px; height: 36px; object-fit: cover; border-radius: 4px; flex-shrink: 0; }
.mono { font-family: ui-monospace, Consolas, monospace; }
.small { font-size: 11.5px; }
.text-muted { color: var(--wb2-text-3); }
.text-danger { color: var(--wb2-danger); }
.text-clamp-2 { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
</style>
