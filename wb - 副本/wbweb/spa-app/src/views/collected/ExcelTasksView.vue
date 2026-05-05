<template>
  <WbPageHeader title="批量发布队列" subtitle="Excel 批量任务:创建、进度、发布、删除">
    <template #actions>
      <button class="wb-btn wb-btn--default" :disabled="loading" @click="load">
        <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i>
        刷新
      </button>
      <router-link class="wb-btn wb-btn--ghost" :to="{ name: 'collected-products' }">
        <i class="fa fa-arrow-left"></i> 返回采集箱
      </router-link>
    </template>
  </WbPageHeader>

  <div v-if="msg" class="wb-alert" :class="msg.err ? 'wb-alert--danger' : 'wb-alert--success'" style="margin-bottom: 14px;">
    <i class="fa" :class="msg.err ? 'fa-exclamation-circle' : 'fa-check-circle'"></i>
    <span>{{ msg.text }}</span>
  </div>

  <!-- 汇总 -->
  <div class="wb-stat-grid">
    <WbStatCard label="总任务数" :value="summary.total" icon="th-list" />
    <WbStatCard label="未发布" :value="summary.pending" icon="clock-o" tone="info" />
    <WbStatCard label="发布中" :value="summary.publishing" icon="spinner" tone="warning" />
    <WbStatCard label="失败" :value="summary.failed" icon="exclamation-triangle" tone="danger" />
  </div>

  <WbCard body-class="wb-card-body--flush">
    <WbEmpty
      v-if="!loading && !tasks.length"
      icon="rocket"
      title="暂无批量任务"
      desc="在采集发布 → 已编辑 Tab 勾选商品后,使用 legacy 完整版的批量发布向导创建任务;所有任务会在这里统一管理。"
    />
    <div v-else-if="loading" class="wb-empty">
      <i class="fa fa-spinner fa-spin"></i><div class="title">加载中…</div>
    </div>
    <table v-else class="wb-table">
      <thead>
        <tr>
          <th style="width: 170px;">任务 ID</th>
          <th>标题 / 备注</th>
          <th style="width: 110px;">商品数</th>
          <th style="width: 140px;">状态</th>
          <th style="width: 140px;">进度</th>
          <th style="width: 160px;">发布到店铺</th>
          <th style="width: 160px;">创建时间</th>
          <th style="width: 220px; text-align: right;">操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="t in tasks" :key="t.task_id">
          <td class="mono"><strong>{{ t.task_id }}</strong></td>
          <td>
            <div style="font-weight: 500;">{{ t.title || "—" }}</div>
            <div v-if="t.manual_remark" class="small text-muted">
              <i class="fa fa-comment-o"></i> {{ t.manual_remark }}
            </div>
          </td>
          <td>
            <span class="wb-badge">{{ t.total || t.nm_count || 0 }}</span>
          </td>
          <td>
            <span class="wb-badge" :class="statusBadge(t.status)">
              <i v-if="t.status === 'publishing'" class="fa fa-spinner fa-spin" style="margin-right: 3px;"></i>
              {{ statusLabel(t.status) }}
            </span>
          </td>
          <td>
            <div v-if="t.total > 0" class="wb-progress">
              <div class="wb-progress-bar" :style="{ width: pct(t) + '%' }" :class="progBarClass(t)"></div>
              <span class="wb-progress-label">{{ t.success_count || 0 }}/{{ t.total || 0 }}</span>
            </div>
            <span v-else class="small text-muted">—</span>
            <div v-if="t.fail_count" class="small" style="color: var(--wb2-danger); margin-top: 2px;">
              失败 {{ t.fail_count }} · 库存失败 {{ t.inventory_fail_count || 0 }}
            </div>
          </td>
          <td class="mono small text-muted">{{ t.published_seller_sid || "—" }}</td>
          <td class="small text-muted">{{ fmtTime(t.created_at) }}</td>
          <td style="text-align: right;">
            <button class="wb-btn wb-btn--ghost wb-btn--sm" @click="toggleExpand(t.task_id)">
              <i class="fa" :class="expanded.has(t.task_id) ? 'fa-chevron-up' : 'fa-chevron-down'"></i>
              {{ expanded.has(t.task_id) ? "收起" : "详情" }}
            </button>
            <button
              v-if="isPublishable(t)"
              class="wb-btn wb-btn--primary wb-btn--sm"
              :disabled="!shop.currentSid || busyTid === t.task_id"
              :title="shop.currentSid ? '发布到当前店铺' : '请先选择店铺'"
              @click="publishTask(t)"
            >
              <i class="fa" :class="busyTid === t.task_id ? 'fa-spinner fa-spin' : 'fa-rocket'"></i>
              发布
            </button>
            <button
              class="wb-btn wb-btn--danger wb-btn--sm"
              :disabled="busyTid === t.task_id || t.status === 'publishing'"
              @click="deleteTask(t)"
            >
              <i class="fa fa-trash"></i>
            </button>
          </td>
        </tr>
        <tr v-for="t in tasks.filter((x) => expanded.has(x.task_id))" :key="'x-' + t.task_id">
          <td :colspan="8" style="background: var(--wb2-bg-subtle); padding: 12px 16px;">
            <div v-if="!itemsMap[t.task_id]" class="small text-muted">
              <i class="fa fa-spinner fa-spin"></i> 加载任务项…
            </div>
            <div v-else-if="!itemsMap[t.task_id].length" class="small text-muted">(空任务)</div>
            <table v-else class="wb-subtable">
              <thead>
                <tr>
                  <th>商品</th>
                  <th>nm</th>
                  <th>发布状态</th>
                  <th>信息</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="it in itemsMap[t.task_id].slice(0, 50)" :key="it.nm_id">
                  <td>
                    <div style="display: flex; gap: 8px; align-items: center;">
                      <img v-if="it.main_image_url || it.image_url" :src="it.main_image_url || it.image_url" class="mini-thumb" />
                      <div class="text-clamp-2" style="font-size: 12px;">{{ it.title || "—" }}</div>
                    </div>
                  </td>
                  <td class="mono">{{ it.nm_id }}</td>
                  <td>
                    <span class="wb-badge" :class="itemStatusBadge(it)">{{ itemStatusLabel(it) }}</span>
                  </td>
                  <td class="small text-muted">{{ it.last_message || it.publish_error || "—" }}</td>
                </tr>
              </tbody>
            </table>
            <div v-if="itemsMap[t.task_id] && itemsMap[t.task_id].length > 50" class="small text-muted" style="margin-top: 6px;">
              … 共 {{ itemsMap[t.task_id].length }} 条,仅显示前 50。
              <router-link :to="{ name: 'collected-products-legacy' }">在 legacy 打开完整</router-link>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
  </WbCard>

  <p style="margin-top: 14px; text-align: center; font-size: 12px; color: var(--wb2-text-4);">
    <i class="fa fa-info-circle"></i>
    发布中的任务每 <strong>5 秒</strong> 自动刷新。创建新任务请在采集发布 → 已编辑 Tab 选中商品后点"批量发布"(进入 legacy 向导),任务完成后会出现在这里。
  </p>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount, watch } from "vue";
import { useShopStore } from "../../stores/shop";
import { http } from "../../api/http";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";
import WbStatCard from "../../components/WbStatCard.vue";
import WbEmpty from "../../components/WbEmpty.vue";

const shop = useShopStore();

const tasks = ref([]);
const loading = ref(false);
const msg = ref(null);
const busyTid = ref("");
const expanded = ref(new Set());
const itemsMap = reactive({}); // task_id -> items[]

let pollTimer = null;

const summary = computed(() => {
  const s = { total: tasks.value.length, pending: 0, publishing: 0, failed: 0 };
  for (const t of tasks.value) {
    const st = String(t.status || "").toLowerCase();
    if (st === "publishing") s.publishing++;
    else if (st === "failed") s.failed++;
    else if (st === "created" || st === "prepared" || st === "assembled") s.pending++;
  }
  return s;
});

function statusLabel(s) {
  const st = String(s || "").toLowerCase();
  return (
    {
      created: "已创建",
      prepared: "已准备",
      assembled: "已装配",
      publishing: "发布中",
      success: "已完成",
      partial_success: "部分成功",
      failed: "失败",
    }[st] || s || "—"
  );
}
function statusBadge(s) {
  const st = String(s || "").toLowerCase();
  if (st === "success") return "wb-badge--success";
  if (st === "partial_success") return "wb-badge--warning";
  if (st === "failed") return "wb-badge--danger";
  if (st === "publishing") return "wb-badge--info";
  return "";
}
function pct(t) {
  const tot = Number(t.total) || 0;
  const succ = Number(t.success_count) || 0;
  if (tot <= 0) return 0;
  return Math.min(100, Math.round((succ / tot) * 100));
}
function progBarClass(t) {
  const st = String(t.status || "").toLowerCase();
  if (st === "failed") return "wb-progress-bar--danger";
  if (st === "partial_success") return "wb-progress-bar--warning";
  if (st === "success") return "wb-progress-bar--success";
  return "";
}
function isPublishable(t) {
  const st = String(t.status || "").toLowerCase();
  return st === "created" || st === "prepared" || st === "assembled";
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

function itemStatusLabel(it) {
  if (it.wb_published) return "已发布";
  if (it.publish_failed || it.publish_error) return "失败";
  if (it.wb_pending) return "发布中";
  return "待处理";
}
function itemStatusBadge(it) {
  if (it.wb_published) return "wb-badge--success";
  if (it.publish_failed || it.publish_error) return "wb-badge--danger";
  if (it.wb_pending) return "wb-badge--info";
  return "";
}

async function load() {
  loading.value = true;
  msg.value = null;
  try {
    const q = shop.currentSid ? { seller_sid: shop.currentSid } : {};
    const data = await http.get("/api/excel-tasks/list", { query: q });
    if (!data.ok) throw new Error(data.error || "加载失败");
    tasks.value = data.tasks || [];
  } catch (e) {
    msg.value = { err: true, text: e.message || "加载失败" };
    tasks.value = [];
  } finally {
    loading.value = false;
  }
}

async function toggleExpand(tid) {
  const s = new Set(expanded.value);
  if (s.has(tid)) {
    s.delete(tid);
  } else {
    s.add(tid);
    if (!itemsMap[tid]) await loadItems(tid);
  }
  expanded.value = s;
}
async function loadItems(tid) {
  try {
    const data = await http.post("/api/excel-tasks/items", {
      task_id: tid,
      seller_sid: shop.currentSid || "",
    });
    if (data && data.ok && Array.isArray(data.items)) {
      itemsMap[tid] = data.items;
    } else {
      itemsMap[tid] = [];
    }
  } catch (e) {
    itemsMap[tid] = [];
  }
}

async function publishTask(t) {
  if (!shop.currentSid) {
    msg.value = { err: true, text: "请先在顶栏选择店铺" };
    return;
  }
  if (!confirm(`把任务 ${t.task_id}(共 ${t.total || t.nm_count || 0} 件)发布到店铺 ${shop.currentShopName}?`)) return;
  busyTid.value = t.task_id;
  msg.value = null;
  try {
    const data = await http.post("/api/excel-tasks/publish", {
      task_id: t.task_id,
      seller_sid: shop.currentSid,
    });
    if (!data.ok) throw new Error(data.error || "发布请求失败");
    msg.value = { err: false, text: `任务 ${t.task_id} 已提交发布,正在跟踪进度` };
    await load();
  } catch (e) {
    msg.value = { err: true, text: e.message || "发布失败" };
  } finally {
    busyTid.value = "";
  }
}

async function deleteTask(t) {
  if (!confirm(`删除任务 ${t.task_id}?相关采集商品的队列标记会被清除。`)) return;
  busyTid.value = t.task_id;
  msg.value = null;
  try {
    const data = await http.post("/api/excel-tasks/delete", { task_id: t.task_id });
    if (!data.ok) throw new Error(data.error || "删除失败");
    msg.value = { err: false, text: `任务 ${t.task_id} 已删除` };
    await load();
  } catch (e) {
    msg.value = { err: true, text: e.message || "删除失败" };
  } finally {
    busyTid.value = "";
  }
}

// 有发布中任务时自动轮询(5 秒)
function startPolling() {
  if (pollTimer) return;
  pollTimer = setInterval(() => {
    const anyPub = tasks.value.some((t) => String(t.status || "").toLowerCase() === "publishing");
    if (anyPub) load();
  }, 5000);
}
function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

watch(() => shop.currentSid, () => load());

onMounted(() => {
  load();
  startPolling();
});
onBeforeUnmount(() => stopPolling());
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
  padding: 10px 16px;
  border-bottom: 1px solid var(--wb2-divider);
  vertical-align: middle;
}
.wb-table tbody tr:hover { background: var(--wb2-bg-hover); }
.mono { font-family: ui-monospace, Consolas, monospace; }
.small { font-size: 12px; }
.text-muted { color: var(--wb2-text-3); }
.text-clamp-2 { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }

.wb-progress {
  position: relative;
  height: 16px;
  background: var(--wb2-bg-active);
  border-radius: 999px;
  overflow: hidden;
}
.wb-progress-bar {
  position: absolute;
  inset: 0 auto 0 0;
  background: var(--wb2-brand);
  transition: width 300ms ease;
}
.wb-progress-bar--success { background: var(--wb2-success); }
.wb-progress-bar--warning { background: var(--wb2-warning); }
.wb-progress-bar--danger { background: var(--wb2-danger); }
.wb-progress-label {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 600;
  color: var(--wb2-text-1);
  mix-blend-mode: difference;
  filter: invert(1);
}

.wb-subtable {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.wb-subtable thead th {
  background: #fff;
  padding: 6px 10px;
  font-size: 11px;
  color: var(--wb2-text-3);
  text-align: left;
  border-bottom: 1px solid var(--wb2-border);
}
.wb-subtable tbody td {
  padding: 6px 10px;
  border-bottom: 1px solid var(--wb2-divider);
}
.mini-thumb {
  width: 32px;
  height: 32px;
  object-fit: cover;
  border-radius: 4px;
  flex-shrink: 0;
}
</style>
