<template>
  <WbPageHeader title="商品管理" subtitle="当前店铺已发布的商品库存与价格">
    <template #actions>
      <button class="wb-btn wb-btn--default" :disabled="loading" @click="load">
        <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i> 刷新
      </button>
      <button class="wb-btn wb-btn--primary" :disabled="syncing || !shop.currentSid" @click="onSync">
        <i class="fa" :class="syncing ? 'fa-spinner fa-spin' : 'fa-cloud-download'"></i>
        {{ syncing ? "同步中…" : "同步 WB" }}
      </button>
    </template>
  </WbPageHeader>

  <div v-if="!shop.currentSid" class="wb-alert" style="margin-bottom: 14px;">
    <i class="fa fa-info-circle"></i>
    <span>请先在顶栏选择店铺。</span>
  </div>

  <WbCard body-class="wb-card-body--tight">
    <div class="wb-toolbar" style="margin: 0; border: 0; padding: 4px 0;">
      <div class="wb-toolbar-group">
        <label class="wb-label" style="margin: 0;">nm ID</label>
        <input v-model="filter.nm_id" class="wb-input" style="width: 140px;" placeholder="精确 nm ID" @keyup.enter="load" />
      </div>
      <div class="wb-toolbar-group">
        <label class="wb-label" style="margin: 0;">关键词</label>
        <input v-model="filter.q" class="wb-input" style="width: 200px;" placeholder="标题 / 商家货号" @keyup.enter="load" />
      </div>
      <div class="wb-toolbar-group">
        <label class="wb-label" style="margin: 0;">仓库</label>
        <select v-model="filter.warehouse_id" class="wb-input" style="width: 180px;" @change="load">
          <option value="">全部仓库</option>
          <option v-for="w in shop.warehouses" :key="w.id" :value="w.id">{{ w.address || w.name || w.id }}</option>
        </select>
      </div>
      <div class="wb-toolbar-group">
        <label class="wb-label" style="margin: 0;">排序</label>
        <select v-model="filter.sort" class="wb-input" style="width: 160px;" @change="load">
          <option value="time_desc">发布时间 ↓</option>
          <option value="time_asc">发布时间 ↑</option>
          <option value="update_desc">更新时间 ↓</option>
          <option value="price_asc">价格 ↑</option>
          <option value="price_desc">价格 ↓</option>
        </select>
      </div>
      <div class="wb-toolbar-grow"></div>
      <div class="wb-toolbar-group">
        <label class="wb-label" style="margin: 0;">每页</label>
        <select v-model.number="filter.page_size" class="wb-input" style="width: 80px;" @change="load">
          <option :value="20">20</option>
          <option :value="50">50</option>
          <option :value="100">100</option>
        </select>
        <button class="wb-btn wb-btn--primary wb-btn--sm" @click="load">查询</button>
      </div>
    </div>
  </WbCard>

  <WbCard body-class="wb-card-body--flush" style="margin-top: 12px;">
    <WbEmpty v-if="!loading && !items.length" icon="cube" title="暂无商品" :desc="shop.currentSid ? '当前店铺还没有商品,点击右上角同步' : '请先选择店铺'" />
    <div v-else-if="loading" class="wb-empty">
      <i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div>
    </div>
    <table v-else class="wb-table wb-table--products">
      <thead>
        <tr>
          <th>商品</th>
          <th style="width: 130px;">nm / 货号</th>
          <th style="width: 110px;">价格</th>
          <th style="width: 100px;">总库存</th>
          <th style="width: 110px;">状态</th>
          <th style="width: 140px;">发布时间</th>
          <th style="width: 90px; text-align: right;">操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="it in items" :key="it.nm_id">
          <td>
            <div style="display: flex; align-items: center; gap: 10px;">
              <img v-if="it.main_image_url || it.image_url" :src="it.main_image_url || it.image_url" class="wb-mini-img" />
              <div v-else class="wb-mini-img wb-mini-img--ph"><i class="fa fa-image"></i></div>
              <div style="min-width: 0; flex: 1 1 auto;">
                <div class="text-clamp-2" style="font-weight: 500; line-height: 1.4;">
                  {{ it.title || "—" }}
                </div>
                <div class="small text-muted" style="margin-top: 3px;">
                  {{ it.brand || "未知品牌" }} · {{ it.subject_name || "—" }}
                </div>
              </div>
            </div>
          </td>
          <td>
            <div class="mono" style="font-weight: 600;">{{ it.nm_id }}</div>
            <div class="small text-muted mono">{{ it.vendor_code || "—" }}</div>
          </td>
          <td>
            <div style="font-weight: 600;">₽ {{ fmtPrice(it.price) }}</div>
            <div v-if="it.price_before" class="small text-muted" style="text-decoration: line-through;">
              ₽ {{ fmtPrice(it.price_before) }}
            </div>
          </td>
          <td>
            <span
              class="wb-badge"
              :class="stockBadge(it.total_stock)"
              style="font-variant-numeric: tabular-nums;"
            >
              {{ it.total_stock != null ? it.total_stock : "—" }}
            </span>
          </td>
          <td>
            <span class="wb-badge" :class="it.is_deleted ? 'wb-badge--danger' : 'wb-badge--success'">
              {{ it.is_deleted ? "已下架" : "在售" }}
            </span>
          </td>
          <td class="small text-muted">{{ fmtTime(it.wb_created_at || it.created_at) }}</td>
          <td style="text-align: right;">
            <router-link
              class="wb-btn wb-btn--ghost wb-btn--sm"
              :to="{ name: 'edit-product', query: { nm: it.nm_id } }"
            >
              <i class="fa fa-pencil"></i> 编辑
            </router-link>
          </td>
        </tr>
      </tbody>
    </table>
  </WbCard>

  <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 12px;">
    <span class="small text-muted">共 {{ total }} 件 · 第 {{ filter.page }} / {{ totalPages }} 页</span>
    <div style="display: flex; gap: 6px;">
      <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="filter.page <= 1 || loading" @click="filter.page--; load()">上一页</button>
      <button class="wb-btn wb-btn--default wb-btn--sm" :disabled="filter.page >= totalPages || loading" @click="filter.page++; load()">下一页</button>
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

const shop = useShopStore();

const items = ref([]);
const total = ref(0);
const loading = ref(false);
const syncing = ref(false);

const filter = reactive({
  page: 1,
  page_size: 20,
  nm_id: "",
  q: "",
  warehouse_id: "",
  sort: "time_desc",
});

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / filter.page_size)));

function stockBadge(s) {
  if (s == null) return "";
  if (s === 0) return "wb-badge--danger";
  if (s < 10) return "wb-badge--warning";
  return "wb-badge--success";
}
function fmtPrice(p) {
  if (p == null) return "—";
  const n = Number(p);
  if (!isFinite(n)) return String(p);
  return n.toLocaleString("zh-CN", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
}
function fmtTime(t) {
  if (!t) return "—";
  try {
    const d = new Date(t);
    if (isNaN(d.getTime())) return String(t);
    return d.toLocaleDateString("zh-CN");
  } catch (e) {
    return String(t);
  }
}

async function load() {
  if (!shop.currentSid) return;
  loading.value = true;
  try {
    const s = filter.sort || "";
    const q = {
      seller_sid: shop.currentSid,
      page: filter.page,
      page_size: filter.page_size,
      nm_id: filter.nm_id || undefined,
      list_search: filter.q || undefined,
      warehouse_id: filter.warehouse_id || undefined,
    };
    if (s.startsWith("time_")) {
      q.sort_time = s.endsWith("asc") ? "asc" : "desc";
      q.sort_time_field = "publish";
    } else if (s.startsWith("update_")) {
      q.sort_time = s.endsWith("asc") ? "asc" : "desc";
      q.sort_time_field = "update";
    } else if (s.startsWith("price_")) {
      q.sort_price = s.endsWith("asc") ? "asc" : "desc";
    }
    const data = await http.get("/api/wb/all-products/db", { query: q });
    if (!data.ok) throw new Error(data.error || "加载失败");
    items.value = data.items || [];
    total.value = data.total || 0;
  } catch (e) {
    items.value = [];
    total.value = 0;
  } finally {
    loading.value = false;
  }
}

async function onSync() {
  if (!shop.currentSid) return;
  syncing.value = true;
  try {
    await http.post("/api/wb/all-products/sync", { seller_sid: shop.currentSid });
    await load();
  } catch (e) {
    // ignore
  } finally {
    syncing.value = false;
  }
}

watch(() => shop.currentSid, () => { filter.page = 1; load(); });

onMounted(() => {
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
.text-clamp-2 {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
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
</style>
