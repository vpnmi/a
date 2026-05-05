<template>
  <WbPageHeader title="数据看板" subtitle="跨店铺 GMV、订单与流量一览">
    <template #actions>
      <div class="wb-tabs" style="margin-bottom: 0; border-bottom: 0;">
        <button
          v-for="q in quickRanges"
          :key="q.v"
          class="wb-tab"
          :class="{ 'is-active': range === q.v }"
          @click="onRange(q.v)"
        >{{ q.label }}</button>
      </div>
      <button class="wb-btn wb-btn--default" @click="onManualRefresh" :disabled="loading">
        <i class="fa" :class="loading ? 'fa-spinner fa-spin' : 'fa-refresh'"></i> 刷新
      </button>
      <button class="wb-btn wb-btn--primary" @click="syncNow" :disabled="syncing || !shop.currentSid">
        <i class="fa" :class="syncing ? 'fa-spinner fa-spin' : 'fa-cloud-download'"></i>
        {{ syncing ? "同步中…" : "立即同步 WB" }}
      </button>
    </template>
  </WbPageHeader>

  <!-- KPI 指标卡 -->
  <div class="wb-stat-grid">
    <WbStatCard
      label="GMV(销售额)"
      :value="kpi.gmv"
      unit="₽"
      icon="money"
      :delta="kpi.gmvDelta"
      :formatter="fmtMoney"
    />
    <WbStatCard
      label="订单数"
      :value="kpi.orders"
      icon="shopping-cart"
      tone="info"
      :delta="kpi.ordersDelta"
    />
    <WbStatCard
      label="退货率"
      :value="kpi.returnRate"
      unit="%"
      icon="undo"
      tone="warning"
      :delta="kpi.returnRateDelta"
      deltaHint="环比"
    />
    <WbStatCard
      label="在售商品"
      :value="kpi.skus"
      icon="cube"
      tone="success"
      hint="当前店铺在售 SKU"
    />
  </div>

  <!-- 主图区 -->
  <div class="wb-dash-main">
    <div class="wb-dash-left">
      <WbCard title="销售趋势">
        <template #extra>
          <span class="wb-badge wb-badge--brand">近 {{ days }} 天</span>
        </template>
        <WbChart :option="trendOption" :height="300" />
      </WbCard>

      <div class="wb-dash-bottom">
        <WbCard title="类目销售分布">
          <WbChart :option="pieOption" :height="260" />
        </WbCard>

        <WbCard title="流量转化漏斗">
          <template #extra>
            <span class="wb-badge">开/合/加/售</span>
          </template>
          <div class="wb-funnel">
            <div v-for="(s, i) in funnel" :key="s.name" class="wb-funnel-row">
              <div class="wb-funnel-label">
                <span>{{ s.name }}</span>
                <span style="color: var(--wb2-text-3);">{{ s.value.toLocaleString() }}</span>
              </div>
              <div class="wb-funnel-bar">
                <div
                  class="wb-funnel-fill"
                  :style="{ width: barWidth(i) + '%', background: s.color }"
                ></div>
              </div>
            </div>
          </div>
        </WbCard>
      </div>
    </div>

    <WbCard title="TOP 商品" class="wb-top-card">
      <div v-if="!topItems.length">
        <WbEmpty icon="trophy" title="暂无排行数据" desc="等待店铺数据同步" />
      </div>
      <div v-else>
        <div v-for="(it, i) in visibleTopItems" :key="it.nm" class="wb-top-row">
          <div class="wb-top-rank">{{ i + 1 }}</div>
          <div style="flex: 1 1 auto; min-width: 0;">
            <a
              class="text-ellipsis wb-top-link"
              style="font-weight: 500;"
              :href="productUrl(it.nm)"
              target="_blank"
              rel="noopener noreferrer"
              :title="it.title"
            >{{ it.title }}</a>
            <div style="font-size: 11px; color: var(--wb2-text-4);">nm {{ it.nm }}</div>
          </div>
          <div style="font-weight: 600;">₽ {{ it.gmv.toLocaleString() }}</div>
        </div>
      </div>
    </WbCard>
  </div>

  <p style="margin-top: 20px; font-size: 12px; color: var(--wb2-text-4); text-align: center;">
    <i class="fa fa-info-circle"></i>
    KPI / 趋势数据接入 <code>/api/dashboard/overview</code>后自动刷新;当前店铺未接入时显示占位数据。
    完整明细查询可切换到<router-link to="/data-analysis">数据分析</router-link>页(legacy 模块,待后续迁移)。
  </p>
</template>

<script setup>
import { ref, computed, onMounted, watch } from "vue";
import { useShopStore } from "../../stores/shop";
import { http } from "../../api/http";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";
import WbStatCard from "../../components/WbStatCard.vue";
import WbEmpty from "../../components/WbEmpty.vue";
import WbChart from "../../components/WbChart.vue";

const shop = useShopStore();
const loading = ref(false);
const syncing = ref(false);
const range = ref("d7");
const days = computed(() => ({ today: 1, yesterday: 1, d7: 7, d30: 30, d90: 90 }[range.value] || 7));

const quickRanges = [
  { v: "today", label: "今日" },
  { v: "d7", label: "近 7 天" },
  { v: "d30", label: "近 30 天" },
  { v: "d90", label: "近 90 天" },
];

const kpi = ref({
  gmv: 128430,
  gmvDelta: 8.4,
  orders: 234,
  ordersDelta: 3.1,
  returnRate: 2.4,
  returnRateDelta: -1.2,
  skus: 1203,
});

// 默认占位时间序列
const trendDates = ref([]);
const trendGmv = ref([]);
const trendOrders = ref([]);
const pieData = ref([
  { value: 42, name: "服装", itemStyle: { color: "#6d5bff" } },
  { value: 28, name: "家居", itemStyle: { color: "#a894ff" } },
  { value: 18, name: "鞋靴", itemStyle: { color: "#4dadf7" } },
  { value: 12, name: "母婴", itemStyle: { color: "#16a34a" } },
  { value: 8, name: "其它", itemStyle: { color: "#f59e0b" } },
]);
const piePalette = ["#6d5bff", "#a894ff", "#4dadf7", "#16a34a", "#f59e0b", "#ef4444", "#14b8a6", "#f97316"];

const placeholderFunnel = [
  { name: "曝光", value: 42315, color: "linear-gradient(90deg,#8170ff,#6d5bff)" },
  { name: "点击", value: 18804, color: "linear-gradient(90deg,#6d5bff,#5744e6)" },
  { name: "加购", value: 4123, color: "linear-gradient(90deg,#5744e6,#4632c2)" },
  { name: "下单", value: 941, color: "linear-gradient(90deg,#4632c2,#332391)" },
  { name: "支付", value: 812, color: "linear-gradient(90deg,#332391,#241a6a)" },
];

const placeholderTopItems = [
  { nm: "304112345", title: "纯棉修身 T 恤 男款 夏季新款", gmv: 18420 },
  { nm: "304112346", title: "女士连衣裙 法式复古 高腰", gmv: 16210 },
  { nm: "304112347", title: "儿童运动鞋 透气网面", gmv: 12930 },
  { nm: "304112348", title: "家居收纳盒 北欧风", gmv: 9870 },
  { nm: "304112349", title: "保温杯 316 不锈钢", gmv: 7430 },
  { nm: "304112350", title: "男士休闲裤 直筒 弹力面料", gmv: 7210 },
  { nm: "304112351", title: "女童针织开衫 春秋百搭", gmv: 6880 },
  { nm: "304112352", title: "厨房刀具套装 家用不锈钢", gmv: 6510 },
  { nm: "304112353", title: "户外防晒帽 轻量透气", gmv: 6190 },
  { nm: "304112354", title: "床品四件套 纯棉印花", gmv: 5980 },
  { nm: "304112355", title: "无线蓝牙耳机 运动防汗", gmv: 5760 },
  { nm: "304112356", title: "宠物自动饮水器 静音款", gmv: 5490 },
  { nm: "304112357", title: "女士小白鞋 软底舒适", gmv: 5230 },
  { nm: "304112358", title: "儿童积木玩具 大颗粒套装", gmv: 4970 },
  { nm: "304112359", title: "旅行收纳袋 七件套", gmv: 4690 },
];

function rebuildPlaceholderSeries() {
  const n = days.value;
  const dates = [];
  const gmv = [];
  const orders = [];
  const today = new Date();
  for (let i = n - 1; i >= 0; i--) {
    const d = new Date(today);
    d.setDate(today.getDate() - i);
    dates.push(`${d.getMonth() + 1}/${d.getDate()}`);
    gmv.push(Math.round(10000 + Math.random() * 12000 + (n - i) * 600));
    orders.push(Math.round(15 + Math.random() * 30 + (n - i) * 2));
  }
  trendDates.value = dates;
  trendGmv.value = gmv;
  trendOrders.value = orders;
}

const trendOption = computed(() => ({
  tooltip: {
    trigger: "axis",
    backgroundColor: "#fff",
    borderColor: "#e6e8ef",
    textStyle: { color: "#111827", fontSize: 12 },
    axisPointer: { type: "cross" },
  },
  legend: { data: ["GMV (₽)", "订单数"], right: 10, top: 0, textStyle: { color: "#6b7280" } },
  grid: { left: 50, right: 50, top: 30, bottom: 40 },
  xAxis: {
    type: "category",
    data: trendDates.value,
    axisLine: { lineStyle: { color: "#e6e8ef" } },
    axisTick: { show: false },
    axisLabel: { color: "#9ca3af", fontSize: 11 },
  },
  yAxis: [
    {
      type: "value",
      name: "GMV",
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { color: "#eef0f5" } },
      axisLabel: { color: "#9ca3af", fontSize: 11, formatter: (v) => (v >= 10000 ? v / 10000 + "w" : v) },
    },
    {
      type: "value",
      name: "订单",
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { show: false },
      axisLabel: { color: "#9ca3af", fontSize: 11 },
    },
  ],
  series: [
    {
      name: "GMV (₽)",
      type: "line",
      smooth: true,
      data: trendGmv.value,
      itemStyle: { color: "#6d5bff" },
      lineStyle: { color: "#6d5bff", width: 2.5 },
      areaStyle: {
        color: {
          type: "linear",
          x: 0, y: 0, x2: 0, y2: 1,
          colorStops: [
            { offset: 0, color: "rgba(109, 91, 255, 0.25)" },
            { offset: 1, color: "rgba(109, 91, 255, 0.02)" },
          ],
        },
      },
      symbol: "circle",
      symbolSize: 6,
    },
    {
      name: "订单数",
      type: "bar",
      yAxisIndex: 1,
      data: trendOrders.value,
      itemStyle: {
        color: {
          type: "linear",
          x: 0, y: 0, x2: 0, y2: 1,
          colorStops: [
            { offset: 0, color: "#a894ff" },
            { offset: 1, color: "#d7ccff" },
          ],
        },
        borderRadius: [4, 4, 0, 0],
      },
      barWidth: 16,
    },
  ],
}));

const pieOption = computed(() => ({
  tooltip: {
    trigger: "item",
    backgroundColor: "#fff",
    borderColor: "#e6e8ef",
    textStyle: { color: "#111827", fontSize: 12 },
  },
  legend: { orient: "vertical", right: 10, top: "center", textStyle: { color: "#6b7280", fontSize: 11 } },
  series: [
    {
      name: "类目销售",
      type: "pie",
      radius: ["45%", "72%"],
      center: ["35%", "50%"],
      avoidLabelOverlap: true,
      itemStyle: { borderRadius: 8, borderColor: "#fff", borderWidth: 2 },
      label: { show: false },
      labelLine: { show: false },
      data: pieData.value,
    },
  ],
}));

const funnel = ref([...placeholderFunnel]);
const topItems = ref([...placeholderTopItems]);
const visibleTopItems = computed(() => topItems.value.slice(0, 13));

function productUrl(nm) {
  const id = String(nm || "").trim();
  if (!id) return "#";
  return `https://www.wildberries.ru/catalog/${encodeURIComponent(id)}/detail.aspx`;
}

function ymd(date) {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function getRangeDates() {
  const now = new Date();
  const n = days.value;
  const start = new Date(now);
  start.setDate(now.getDate() - (n - 1));
  return { start: ymd(start), end: ymd(now) };
}

function compareDelta(cur, prev) {
  const a = Number(cur) || 0;
  const b = Number(prev) || 0;
  if (!b) return 0;
  return Number((((a - b) / b) * 100).toFixed(1));
}

function buildTrendFromOrdersSales(start, end, ordersRows, salesRows) {
  const buckets = {};
  const startDate = new Date(start);
  const endDate = new Date(end);
  for (let d = new Date(startDate); d <= endDate; d.setDate(d.getDate() + 1)) {
    buckets[ymd(d)] = { gmv: 0, orders: 0 };
  }
  (ordersRows || []).forEach((it) => {
    if (!it || it.isCancel) return;
    const day = String(it.date || "").slice(0, 10);
    if (!buckets[day]) return;
    buckets[day].orders += 1;
  });
  (salesRows || []).forEach((it) => {
    if (!it || it.isReturn) return;
    const day = String(it.date || "").slice(0, 10);
    if (!buckets[day]) return;
    buckets[day].gmv += Number(it.forPay || it.priceWithDisc || it.finishedPrice || 0);
  });
  const keys = Object.keys(buckets).sort();
  trendDates.value = keys.map((d) => {
    const parts = d.split("-");
    return `${Number(parts[1])}/${Number(parts[2])}`;
  });
  trendGmv.value = keys.map((d) => Math.round(buckets[d].gmv));
  trendOrders.value = keys.map((d) => buckets[d].orders);
}

function barWidth(i) {
  const max = funnel.value[0].value || 1;
  return Math.max(10, Math.round((funnel.value[i].value / max) * 100));
}
function fmtMoney(v) {
  if (typeof v !== "number") return v;
  if (v >= 100000000) return (v / 100000000).toFixed(1) + "亿";
  if (v >= 10000) return (v / 10000).toFixed(1) + "万";
  return v.toLocaleString();
}

// 全量数据集：进入看板时一次性拉 90 天 rollup（聚合到日） + 90 天静态 summary（pie/top/skus）
// 切换区间完全走本地筛选。若后端未支持 daily-rollup（返回 404），降级到「按区间拉 summary+orders+sales」的旧缓存流程
const _rollupBySid = new Map();    // sid -> { rows: DailyRollup[], end } | null（null 表示后端不可用）
const _summaryBySid = new Map();   // sid -> 90 天 summary.data
const _fetchInflight = new Map();  // sid -> Promise（初始化 90 天那份，避免并发重复）
// 降级缓存：按 sid::range 缓存 summary+orders+sales（仅在 rollup 不可用时使用）
const _rangeBundleBySid = new Map();
const _rangeInflightBySid = new Map();

function todayYmd() { return ymd(new Date()); }
function shiftYmd(baseYmd, days) {
  const d = new Date(baseYmd);
  d.setDate(d.getDate() + days);
  return ymd(d);
}
function daysFromRange(rangeV) {
  return ({ today: 1, yesterday: 1, d7: 7, d30: 30, d90: 90 })[rangeV] || 7;
}
function rangeStartEnd(rangeV) {
  const end = todayYmd();
  const n = daysFromRange(rangeV);
  const start = shiftYmd(end, -(n - 1));
  return { start, end };
}

async function fetchAllForSid(sid, { force = false } = {}) {
  if (!sid) return null;
  if (_fetchInflight.has(sid)) return _fetchInflight.get(sid);
  if (!force && (_rollupBySid.has(sid) || _summaryBySid.has(sid))) {
    return { rollup: _rollupBySid.get(sid), summary: _summaryBySid.get(sid) };
  }
  const end = todayYmd();
  const start = shiftYmd(end, -89); // 90 天
  const task = (async () => {
    await http.post("/api/dashboard/register", { seller_sid: sid }).catch(() => null);
    const [rollupRes, summaryRes] = await Promise.all([
      http.get("/api/dashboard/daily-rollup", {
        query: { seller_sid: sid, start, end },
      }).catch(() => ({ ok: false })),
      http.get("/api/dashboard/summary", {
        query: { seller_sid: sid, start, end, top_limit: 15 },
      }).catch(() => ({ ok: false })),
    ]);
    const rollupOk = rollupRes && rollupRes.ok && Array.isArray(rollupRes.data);
    if (rollupOk) {
      _rollupBySid.set(sid, { rows: rollupRes.data, end });
    } else {
      _rollupBySid.set(sid, null); // 标记不可用，applyForRange 触发降级
    }
    const summaryData = (summaryRes && summaryRes.ok) ? (summaryRes.data || {}) : {};
    _summaryBySid.set(sid, summaryData);
    return { rollup: _rollupBySid.get(sid), summary: summaryData };
  })();
  _fetchInflight.set(sid, task);
  try {
    return await task;
  } finally {
    _fetchInflight.delete(sid);
  }
}

async function fetchRangeBundleFallback(sid, rangeV) {
  const key = `${sid}::${rangeV}`;
  if (_rangeBundleBySid.has(key)) return _rangeBundleBySid.get(key);
  if (_rangeInflightBySid.has(key)) return _rangeInflightBySid.get(key);
  const { start, end } = rangeStartEnd(rangeV);
  const task = (async () => {
    const [summary, orders, sales] = await Promise.all([
      http.get("/api/dashboard/summary", {
        query: { seller_sid: sid, start, end, top_limit: 15 },
      }).catch(() => ({ ok: false })),
      http.get("/api/dashboard/orders", { query: { seller_sid: sid, start, end } }).catch(() => ({ ok: false })),
      http.get("/api/dashboard/sales", { query: { seller_sid: sid, start, end } }).catch(() => ({ ok: false })),
    ]);
    const bundle = { summary, orders, sales, start, end };
    _rangeBundleBySid.set(key, bundle);
    return bundle;
  })();
  _rangeInflightBySid.set(key, task);
  try {
    return await task;
  } finally {
    _rangeInflightBySid.delete(key);
  }
}

function invalidateCache(sid) {
  if (!sid) {
    _rollupBySid.clear();
    _summaryBySid.clear();
    _fetchInflight.clear();
    _rangeBundleBySid.clear();
    _rangeInflightBySid.clear();
    return;
  }
  _rollupBySid.delete(sid);
  _summaryBySid.delete(sid);
  _fetchInflight.delete(sid);
  for (const k of Array.from(_rangeBundleBySid.keys())) {
    if (k.startsWith(sid + "::")) _rangeBundleBySid.delete(k);
  }
  for (const k of Array.from(_rangeInflightBySid.keys())) {
    if (k.startsWith(sid + "::")) _rangeInflightBySid.delete(k);
  }
}

function aggregateRollup(rows, start, end) {
  const out = {
    openCount: 0, cartCount: 0, orderCount: 0, orderSum: 0,
    buyoutCount: 0, buyoutSum: 0, cancelCount: 0, cancelSum: 0, addToWishlist: 0,
  };
  for (const r of rows || []) {
    const d = String(r.date || "").slice(0, 10);
    if (d < start || d > end) continue;
    out.openCount += Number(r.openCount || 0);
    out.cartCount += Number(r.cartCount || 0);
    out.orderCount += Number(r.orderCount || 0);
    out.orderSum += Number(r.orderSum || 0);
    out.buyoutCount += Number(r.buyoutCount || 0);
    out.buyoutSum += Number(r.buyoutSum || 0);
    out.cancelCount += Number(r.cancelCount || 0);
    out.cancelSum += Number(r.cancelSum || 0);
    out.addToWishlist += Number(r.addToWishlist || 0);
  }
  return out;
}

function applyFromBundle(bundle) {
  if (!bundle) return;
  const { summary: summaryRes, orders: ordersRes, sales: salesRes, start, end } = bundle;

  if (ordersRes && ordersRes.ok && salesRes && salesRes.ok) {
    buildTrendFromOrdersSales(start, end, ordersRes.data || [], salesRes.data || []);
  } else {
    rebuildPlaceholderSeries();
  }

  if (!summaryRes || !summaryRes.ok) return;
  const data = summaryRes.data || {};
  const k = data.kpi || {};
  const kp = data.kpi_past || {};

  kpi.value = {
    gmv: Number(k.orderSum || 0),
    gmvDelta: compareDelta(k.orderSum, kp.orderSum),
    orders: Number(k.orderCount || 0),
    ordersDelta: compareDelta(k.orderCount, kp.orderCount),
    returnRate: Number(k.orderCount ? ((Number(k.cancelCount || 0) / Number(k.orderCount || 1)) * 100).toFixed(2) : 0),
    returnRateDelta: compareDelta(
      Number(k.orderCount ? (Number(k.cancelCount || 0) / Number(k.orderCount || 1)) * 100 : 0),
      Number(kp.orderCount ? (Number(kp.cancelCount || 0) / Number(kp.orderCount || 1)) * 100 : 0),
    ),
    skus: Number(data.product_count || 0),
  };

  const funnelColors = [
    "linear-gradient(90deg,#8170ff,#6d5bff)",
    "linear-gradient(90deg,#6d5bff,#5744e6)",
    "linear-gradient(90deg,#5744e6,#4632c2)",
    "linear-gradient(90deg,#4632c2,#332391)",
    "linear-gradient(90deg,#332391,#241a6a)",
  ];
  const liveFunnel = (Array.isArray(data.funnel) ? data.funnel : []).map((it, i) => ({
    name: it.name || `阶段${i + 1}`,
    value: Number(it.value || 0),
    color: funnelColors[i % funnelColors.length],
  }));
  funnel.value = liveFunnel.length ? liveFunnel : [...placeholderFunnel];

  const liveTop = Array.isArray(data.top_products)
    ? data.top_products.map((it) => ({
        nm: String(it.nmId || "—"),
        title: it.title || it.brand || `nm ${it.nmId || "—"}`,
        gmv: Number(it.orderSum || it.buyoutSum || 0),
      }))
    : [];
    topItems.value = liveTop.length ? liveTop.slice(0, 13) : [...placeholderTopItems];

  const livePie = Array.isArray(data.by_subject)
    ? data.by_subject.filter((it) => Number(it.value || 0) > 0).map((it, i) => ({
        name: it.name || "其它",
        value: Number(it.value || 0),
        itemStyle: { color: piePalette[i % piePalette.length] },
      }))
    : [];
  if (livePie.length) pieData.value = livePie;
}

async function applyForRange(rangeV) {
  const sid = shop.currentSid;
  if (!sid) {
    rebuildPlaceholderSeries();
    funnel.value = [...placeholderFunnel];
    topItems.value = [...placeholderTopItems];
    return;
  }
  const rollup = _rollupBySid.get(sid);
  const summaryData = _summaryBySid.get(sid) || {};

  // 降级路径：后端未支持 daily-rollup，按区间拉一次并缓存
  if (rollup === null || rollup === undefined) {
    const key = `${sid}::${rangeV}`;
    const cached = _rangeBundleBySid.get(key);
    if (cached) {
      applyFromBundle(cached);
      return;
    }
    loading.value = true;
    try {
      const bundle = await fetchRangeBundleFallback(sid, rangeV);
      if (shop.currentSid !== sid) return; // 切店铺了
      if (range.value !== rangeV) return; // 切区间了
      applyFromBundle(bundle);
    } finally {
      if (range.value === rangeV) loading.value = false;
    }
    return;
  }

  // 主路径：本地筛 90 天 rollup
  const { start, end } = rangeStartEnd(rangeV);
  const agg = aggregateRollup(rollup.rows, start, end);

  const n = daysFromRange(rangeV);
  const prevEnd = shiftYmd(start, -1);
  const prevStart = shiftYmd(prevEnd, -(n - 1));
  const aggPrev = aggregateRollup(rollup.rows, prevStart, prevEnd);

  const returnRate = agg.orderCount
    ? Number(((agg.cancelCount / agg.orderCount) * 100).toFixed(2))
    : 0;
  const returnRatePrev = aggPrev.orderCount
    ? (aggPrev.cancelCount / aggPrev.orderCount) * 100
    : 0;

  kpi.value = {
    gmv: Number(agg.orderSum || 0),
    gmvDelta: compareDelta(agg.orderSum, aggPrev.orderSum),
    orders: Number(agg.orderCount || 0),
    ordersDelta: compareDelta(agg.orderCount, aggPrev.orderCount),
    returnRate,
    returnRateDelta: compareDelta(returnRate, returnRatePrev),
    skus: Number(summaryData.product_count || 0),
  };

  const funnelColors = [
    "linear-gradient(90deg,#8170ff,#6d5bff)",
    "linear-gradient(90deg,#6d5bff,#5744e6)",
    "linear-gradient(90deg,#5744e6,#4632c2)",
    "linear-gradient(90deg,#4632c2,#332391)",
    "linear-gradient(90deg,#332391,#241a6a)",
  ];
  funnel.value = [
    { name: "曝光", value: Math.round(agg.openCount), color: funnelColors[0] },
    { name: "加购", value: Math.round(agg.cartCount), color: funnelColors[1] },
    { name: "下单", value: Math.round(agg.orderCount), color: funnelColors[2] },
    { name: "支付", value: Math.round(agg.buyoutCount), color: funnelColors[3] },
  ];

  const buckets = {};
  for (let i = 0; i < n; i++) {
    buckets[shiftYmd(start, i)] = { gmv: 0, orders: 0 };
  }
  for (const r of rollup.rows || []) {
    const d = String(r.date || "").slice(0, 10);
    if (!(d in buckets)) continue;
    buckets[d].gmv += Number(r.orderSum || 0);
    buckets[d].orders += Number(r.orderCount || 0);
  }
  const keys = Object.keys(buckets).sort();
  trendDates.value = keys.map((d) => {
    const parts = d.split("-");
    return `${Number(parts[1])}/${Number(parts[2])}`;
  });
  trendGmv.value = keys.map((d) => Math.round(buckets[d].gmv));
  trendOrders.value = keys.map((d) => buckets[d].orders);

  const liveTop = Array.isArray(summaryData.top_products)
    ? summaryData.top_products.map((it) => ({
        nm: String(it.nmId || "—"),
        title: it.title || it.brand || `nm ${it.nmId || "—"}`,
        gmv: Number(it.orderSum || it.buyoutSum || 0),
      }))
    : [];
  topItems.value = liveTop.length ? liveTop.slice(0, 15) : [...placeholderTopItems];

  const livePie = Array.isArray(summaryData.by_subject)
    ? summaryData.by_subject.filter((it) => Number(it.value || 0) > 0).map((it, i) => ({
        name: it.name || "其它",
        value: Number(it.value || 0),
        itemStyle: { color: piePalette[i % piePalette.length] },
      }))
    : [];
  if (livePie.length) pieData.value = livePie;
}

function onRange(v) {
  range.value = v;
  applyForRange(v);
}

async function refreshAll({ force = false } = {}) {
  const sid = shop.currentSid;
  if (!sid) {
    rebuildPlaceholderSeries();
    funnel.value = [...placeholderFunnel];
    topItems.value = [...placeholderTopItems];
    return;
  }
  const hasCache = _rollupBySid.has(sid) && _summaryBySid.has(sid);
  if (!hasCache || force) {
    loading.value = true;
    try {
      await fetchAllForSid(sid, { force });
    } finally {
      loading.value = false;
    }
  }
  if (sid !== shop.currentSid) return; // 加载中途换了店铺
  applyForRange(range.value);
}

function onManualRefresh() {
  if (shop.currentSid) invalidateCache(shop.currentSid);
  refreshAll({ force: true });
}

async function syncNow() {
  if (!shop.currentSid) return;
  syncing.value = true;
  try {
    await http.post("/api/dashboard/refresh", { seller_sid: shop.currentSid });
    invalidateCache(shop.currentSid);
    await refreshAll({ force: true });
  } catch (e) {
    // 失败不阻断
  } finally {
    syncing.value = false;
  }
}

watch(() => shop.currentSid, (sid, oldSid) => {
  if (oldSid) invalidateCache(oldSid);
  refreshAll();
});

onMounted(() => {
  rebuildPlaceholderSeries();
  refreshAll();
});
</script>

<style scoped>
.wb-dash-main {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(300px, 1fr);
  gap: 16px;
}
@media (max-width: 1100px) {
  .wb-dash-main {
    grid-template-columns: 1fr;
  }
}
.wb-dash-left {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}
.wb-dash-bottom {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
@media (max-width: 900px) {
  .wb-dash-bottom {
    grid-template-columns: 1fr;
  }
}
.wb-top-card {
  height: 100%;
}

.wb-funnel {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 6px 0;
}
.wb-funnel-label {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--wb2-text-2);
  margin-bottom: 4px;
}
.wb-funnel-bar {
  height: 10px;
  border-radius: 999px;
  background: var(--wb2-bg-active);
  overflow: hidden;
}
.wb-funnel-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 450ms cubic-bezier(0.34, 1.56, 0.64, 1);
}

.wb-top-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px solid var(--wb2-divider);
  font-size: 13px;
}
.wb-top-row:last-child {
  border-bottom: 0;
}
.wb-top-rank {
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: var(--wb2-bg-active);
  color: var(--wb2-text-2);
  font-weight: 700;
  font-size: 11px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.wb-top-row:nth-child(1) .wb-top-rank { background: linear-gradient(135deg,#f59e0b,#b45309); color: #fff; }
.wb-top-row:nth-child(2) .wb-top-rank { background: linear-gradient(135deg,#94a3b8,#475569); color: #fff; }
.wb-top-row:nth-child(3) .wb-top-rank { background: linear-gradient(135deg,#c2410c,#7c2d12); color: #fff; }

.text-ellipsis {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.wb-top-link {
  display: block;
  color: var(--wb2-text-1);
  text-decoration: none;
}
.wb-top-link:hover {
  color: var(--wb2-brand);
  text-decoration: underline;
}
</style>
