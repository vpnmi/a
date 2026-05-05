<template>
  <WbPageHeader title="选品市场" subtitle="从全量采集池中挑选货源,一键批量认领到你的草稿">
    <template #actions>
      <button class="wb-btn wb-btn--default" :disabled="loading" @click="load">
        <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i> 刷新
      </button>
      <button class="wb-btn wb-btn--primary" :disabled="!selectedIds.length || importing" @click="batchImport">
        <i class="fa" :class="importing ? 'fa-spinner fa-spin' : 'fa-download'"></i>
        {{ importing ? "认领中…" : `批量认领 (${selectedIds.length})` }}
      </button>
    </template>
  </WbPageHeader>

  <div class="wb-tabs">
    <button class="wb-tab is-active">精选市场</button>
    <router-link class="wb-tab" :to="{ name: 'selection-seerfar' }">
      第三方选品 (Seerfar)
    </router-link>
  </div>

  <WbCard body-class="wb-card-body--tight">
    <div class="wb-toolbar" style="margin: 0; border: 0; padding: 4px 0;">
      <div class="wb-toolbar-group">
        <label class="wb-label" style="margin: 0;">关键词</label>
        <input v-model="filter.q" class="wb-input" style="width: 220px;" placeholder="标题 / 品牌 / nm" @keyup.enter="load" />
      </div>
      <div class="wb-toolbar-group">
        <WbCategoryPicker v-model="filter.subject_ids" @apply="onCategoryApply" />
      </div>
      <div class="wb-toolbar-group">
        <label class="wb-label" style="margin: 0;">仓库</label>
        <select v-model="filter.warehouse_name" class="wb-input" style="width: 180px;" @change="load">
          <option value="">全部发货仓</option>
          <option value="俄罗斯">俄罗斯本土</option>
          <option value="中国">中国发货</option>
        </select>
      </div>
      <div class="wb-toolbar-group">
        <label class="wb-label" style="margin: 0;">排序</label>
        <select v-model="filter.sort" class="wb-input" style="width: 150px;" @change="load">
          <option value="time_desc">入库时间 ↓</option>
          <option value="price_asc">价格 ↑</option>
          <option value="price_desc">价格 ↓</option>
        </select>
      </div>
      <label class="small" style="display: inline-flex; align-items: center; gap: 4px; margin-left: 8px;">
        <input type="checkbox" v-model="filter.hideImported" @change="load" />
        过滤已归集
      </label>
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

  <div v-if="msg" class="wb-alert" :class="msg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin-top: 12px;">
    <i class="fa" :class="msg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
    <span>{{ msg.text }}</span>
  </div>

  <WbCard body-class="wb-card-body--flush" style="margin-top: 12px;">
    <WbEmpty v-if="!loading && !items.length" icon="search" title="没有匹配的商品" desc="调整筛选条件再试" />
    <div v-else-if="loading" class="wb-empty">
      <i class="fa fa-spinner fa-spin"></i>
      <div class="title">加载中…</div>
    </div>
    <div v-else class="wb-sm-grid">
      <div
        v-for="it in items"
        :key="it.id || it.nm_id"
        class="wb-sm-card"
        :class="{ 'is-selected': selSet.has(it.id || it.nm_id) }"
        @click="toggle(it.id || it.nm_id)"
      >
        <div class="wb-sm-check">
          <input type="checkbox" :checked="selSet.has(it.id || it.nm_id)" @click.stop />
        </div>
        <div class="wb-sm-img">
          <img v-if="it.main_image_url || it.image_url" :src="it.main_image_url || it.image_url" />
          <i v-else class="fa fa-image" style="font-size: 28px; color: var(--wb2-text-4);"></i>
        </div>
        <div class="wb-sm-body">
          <div class="wb-sm-title text-clamp-2">{{ it.title || "—" }}</div>
          <div class="wb-sm-meta">
            <span class="mono">nm {{ it.nm_id || "—" }}</span>
            <span v-if="it.brand"> · {{ it.brand }}</span>
          </div>
          <div class="wb-sm-foot">
            <div class="wb-sm-price">
              <span class="cur">₽</span>
              <span class="num">{{ fmtPrice(it.price) }}</span>
              <span v-if="it.price_before" class="old">₽{{ fmtPrice(it.price_before) }}</span>
            </div>
            <span v-if="it.warehouse_display || it.warehouse_name" class="wb-badge wb-badge--brand">
              <i class="fa fa-truck" style="font-size: 9px;"></i>
              {{ it.warehouse_display || it.warehouse_name }}
            </span>
          </div>
        </div>
      </div>
    </div>
  </WbCard>

  <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 12px;">
    <span class="small text-muted">
      共 {{ total || "—" }} 条 · 第 {{ filter.page }} 页 · 已选 {{ selectedIds.length }}
    </span>
    <div style="display: flex; gap: 6px;">
      <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="filter.page <= 1 || loading" @click="filter.page--; load()">上一页</button>
      <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="loading || (total > 0 && filter.page * filter.pageSize >= total)" @click="filter.page++; load()">下一页</button>
    </div>
  </div>

  <p style="margin-top: 16px; font-size: 12px; color: var(--wb2-text-4); text-align: center;">
    <i class="fa fa-info-circle"></i>
    目前展示核心列表视图;类目多级筛选、第三方 Seerfar 选品等仍在 legacy 模块中,
    <router-link :to="{ name: 'selection-market-legacy' }">打开 legacy 完整版</router-link>使用全部功能。
  </p>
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

const items = ref([]);
const total = ref(0);
const loading = ref(false);
const importing = ref(false);
const msg = ref(null);
const selSet = ref(new Set());

const filter = reactive({
  q: "",
  warehouse_name: "",
  sort: "time_desc",
  hideImported: false,
  subject_ids: [],
  page: 1,
  pageSize: 20,
});

function onCategoryApply() {
  filter.page = 1;
  load();
}

const selectedIds = computed(() => Array.from(selSet.value));

function toggle(id) {
  const s = new Set(selSet.value);
  if (s.has(id)) s.delete(id);
  else s.add(id);
  selSet.value = s;
}

function fmtPrice(p) {
  if (p == null) return "—";
  const n = Number(p);
  if (!isFinite(n)) return String(p);
  return n.toLocaleString("zh-CN", { maximumFractionDigits: 0 });
}

async function load() {
  loading.value = true;
  msg.value = null;
  try {
    const q = {
      view: "all",
      scope: "all_accounts",
      page: filter.page,
      page_size: filter.pageSize,
      omit_total: 1,
      omit_wh_display: 1,
      list_search: filter.q || undefined,
      warehouse_name: filter.warehouse_name || undefined,
      hide_imported: filter.hideImported ? 1 : undefined,
      subject_ids: filter.subject_ids && filter.subject_ids.length
        ? filter.subject_ids.join(",")
        : undefined,
    };
    if (filter.sort.startsWith("time_")) q.sort_time = filter.sort.endsWith("asc") ? "asc" : "desc";
    else if (filter.sort.startsWith("price_")) q.sort_price = filter.sort.endsWith("asc") ? "asc" : "desc";

    const data = await http.get("/api/collected-products", { query: q });
    if (!data.ok) throw new Error(data.error || "加载失败");
    items.value = data.items || [];

    // 首页额外去取 total
    if (filter.page === 1) {
      try {
        const c = await http.get("/api/collected-products", {
          query: { ...q, count_only: 1, omit_total: undefined, page: 1, page_size: 1 },
        });
        if (c && typeof c.total === "number") total.value = c.total;
      } catch (e) {}
    }
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    items.value = [];
  } finally {
    loading.value = false;
  }
}

async function batchImport() {
  if (!selectedIds.value.length) return;
  if (!shop.currentSid) {
    msg.value = { err: true, text: "请先在顶栏选择店铺" };
    return;
  }
  importing.value = true;
  msg.value = null;
  try {
    const data = await http.post("/api/collected-products/batch-import-from-market", {
      seller_sid: shop.currentSid,
      ids: selectedIds.value,
    });
    if (!data.ok) throw new Error(data.error || "认领失败");
    msg.value = { err: false, text: `认领成功:${data.imported || selectedIds.value.length} 件` };
    selSet.value = new Set();
    await load();
  } catch (e) {
    msg.value = { err: true, text: e.message || "认领失败" };
  } finally {
    importing.value = false;
  }
}

watch(() => shop.currentSid, () => {
  selSet.value = new Set();
});

onMounted(() => {
  console.log("[wb-view] SelectionMarketView mounted, calling load()");
  load();
});
</script>

<style scoped>
.wb-sm-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
  padding: 16px;
}
.wb-sm-card {
  background: #fff;
  border: 2px solid var(--wb2-border);
  border-radius: 10px;
  overflow: hidden;
  cursor: pointer;
  transition: all 180ms ease;
  position: relative;
  display: flex;
  flex-direction: column;
}
.wb-sm-card:hover {
  border-color: var(--wb2-brand);
  transform: translateY(-2px);
  box-shadow: var(--wb2-shadow-md);
}
.wb-sm-card.is-selected {
  border-color: var(--wb2-brand);
  box-shadow: 0 0 0 3px var(--wb2-brand-soft);
}
.wb-sm-check {
  position: absolute;
  top: 8px;
  left: 8px;
  z-index: 2;
  background: rgba(255, 255, 255, 0.9);
  border-radius: 4px;
  padding: 2px 6px;
}
.wb-sm-img {
  width: 100%;
  aspect-ratio: 1 / 1;
  background: var(--wb2-bg-subtle);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}
.wb-sm-img img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.wb-sm-body {
  padding: 10px 12px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex: 1 1 auto;
  min-height: 0;
}
.wb-sm-title {
  font-size: 13px;
  font-weight: 500;
  line-height: 1.4;
  color: var(--wb2-text-1);
  min-height: 36px;
}
.wb-sm-meta {
  font-size: 11px;
  color: var(--wb2-text-3);
  font-family: ui-monospace, Consolas, monospace;
}
.wb-sm-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: auto;
  gap: 6px;
  flex-wrap: wrap;
}
.wb-sm-price {
  display: inline-flex;
  align-items: baseline;
  gap: 2px;
  font-weight: 600;
}
.wb-sm-price .cur {
  font-size: 11px;
  color: var(--wb2-text-3);
}
.wb-sm-price .num {
  font-size: 16px;
  color: var(--wb2-brand);
  font-variant-numeric: tabular-nums;
}
.wb-sm-price .old {
  font-size: 11px;
  color: var(--wb2-text-4);
  text-decoration: line-through;
  margin-left: 4px;
}
.mono { font-family: ui-monospace, Consolas, Monaco, monospace; }
.small { font-size: 12px; }
.text-muted { color: var(--wb2-text-3); }
.text-clamp-2 {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
</style>
