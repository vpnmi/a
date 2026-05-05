<template>
  <WbPageHeader
    :title="greeting"
    :subtitle="subtitle"
  >
    <template #actions>
      <button class="wb-btn wb-btn--default" @click="router.push({ name: 'dashboard' })">
        <i class="fa fa-line-chart"></i> 查看看板
      </button>
      <button class="wb-btn wb-btn--primary" @click="router.push({ name: 'selection-market' })">
        <i class="fa fa-rocket"></i> 去选品
      </button>
    </template>
  </WbPageHeader>

  <!-- 今日速览 -->
  <div class="wb-stat-grid">
    <WbStatCard label="已绑定店铺" :value="shop.shops.length" unit="间" icon="shopping-bag" tone="info" :hint="shop.currentShopName ? ('当前 · ' + shop.currentShopName) : '请先绑定店铺'" />
    <WbStatCard label="当前店铺仓库" :value="shop.warehouses.length" unit="个" icon="cube" tone="success" :hint="shop.currentWhLabel || '未指定仓库'" />
    <WbStatCard label="待发布草稿" value="—" icon="pencil-square-o" tone="warning" hint="接入看板后显示" />
    <WbStatCard label="今日新单" value="—" icon="truck" tone="danger" hint="接入看板后显示" />
  </div>

  <div class="wb-home-grid">
    <WbCard title="快捷入口">
      <div class="wb-quick-grid">
        <router-link
          v-for="q in quickActions"
          :key="q.name"
          class="wb-quick-item"
          :to="{ name: q.name }"
        >
          <div class="wb-quick-icon" :style="{ background: q.bg }">
            <i class="fa" :class="'fa-' + q.icon"></i>
          </div>
          <div>
            <div class="wb-quick-title">{{ q.title }}</div>
            <div class="wb-quick-desc">{{ q.desc }}</div>
          </div>
          <i class="fa fa-angle-right wb-quick-go"></i>
        </router-link>
      </div>
    </WbCard>

    <WbCard title="上手指引">
      <ol class="wb-steps">
        <li>
          <div class="wb-steps-num">1</div>
          <div>
            <div class="wb-steps-title">绑定 Wildberries 店铺</div>
            <div class="wb-steps-desc">在 <router-link to="/settings">全局设置</router-link> 粘贴 Content / Marketplace Token 并同步店铺仓库信息。</div>
          </div>
        </li>
        <li>
          <div class="wb-steps-num">2</div>
          <div>
            <div class="wb-steps-title">在选品市场挑货</div>
            <div class="wb-steps-desc">按类目或发货仓筛选,勾选商品 → 一键批量认领到你的草稿。</div>
          </div>
        </li>
        <li>
          <div class="wb-steps-num">3</div>
          <div>
            <div class="wb-steps-title">采集发布到 WB</div>
            <div class="wb-steps-desc">在采集发布中完善标题 / 价格 / 尺寸后推送到 WB 后台,支持队列批量发布。</div>
          </div>
        </li>
        <li>
          <div class="wb-steps-num">4</div>
          <div>
            <div class="wb-steps-title">看板监控与订单处理</div>
            <div class="wb-steps-desc">数据看板跟踪 GMV / 流量 / 转化;订单管理处理 FBS 新单、供货单与补发。</div>
          </div>
        </li>
      </ol>
    </WbCard>
  </div>

  <div class="wb-home-grid" style="margin-top: 16px;">
    <WbCard title="系统状态">
      <div class="wb-kv">
        <div class="wb-kv-row">
          <span class="wb-kv-k">登录用户</span>
          <span class="wb-kv-v">{{ session.displayName }}</span>
        </div>
        <div class="wb-kv-row">
          <span class="wb-kv-k">角色</span>
          <span class="wb-kv-v">
            <span v-if="session.isAdmin" class="wb-badge wb-badge--warning">超级管理员</span>
            <span v-else class="wb-badge">普通用户</span>
          </span>
        </div>
        <div class="wb-kv-row">
          <span class="wb-kv-k">当前店铺</span>
          <span class="wb-kv-v">{{ shop.currentShopName || "—" }}</span>
        </div>
        <div class="wb-kv-row">
          <span class="wb-kv-k">发货仓</span>
          <span class="wb-kv-v">{{ shop.currentWhLabel || "未指定" }}</span>
        </div>
        <div class="wb-kv-row">
          <span class="wb-kv-k">后端服务</span>
          <span class="wb-kv-v">
            <span class="wb-badge wb-badge--success">
              <span class="dot"></span>
              运行中
            </span>
          </span>
        </div>
      </div>
    </WbCard>

    <WbCard title="常见问题">
      <div class="wb-faq">
        <details>
          <summary>如何获取 Wildberries API Token?</summary>
          <p>登录 WB 卖家后台 → 设置 → 访问令牌,按模块(内容/市场/统计)分别创建,复制粘贴到"全局设置 → 添加店铺"。</p>
        </details>
        <details>
          <summary>为什么仓库下拉是空的?</summary>
          <p>请先选中一个店铺,再点击"全局设置"里的"同步店铺仓库信息"按钮;同步完成后顶栏仓库即可选择。</p>
        </details>
        <details>
          <summary>批量发布卡住怎么办?</summary>
          <p>到"采集发布 → 批量列队发布"Tab 查看队列状态,失败项会显示错误原因;对网络错误可直接重试。</p>
        </details>
      </div>
    </WbCard>
  </div>
</template>

<script setup>
import { computed } from "vue";
import { useRouter } from "vue-router";
import { useSessionStore } from "../../stores/session";
import { useShopStore } from "../../stores/shop";
import WbPageHeader from "../../components/WbPageHeader.vue";
import WbCard from "../../components/WbCard.vue";
import WbStatCard from "../../components/WbStatCard.vue";

const router = useRouter();
const session = useSessionStore();
const shop = useShopStore();

const greeting = computed(() => {
  const h = new Date().getHours();
  const tod = h < 6 ? "凌晨好" : h < 12 ? "早上好" : h < 14 ? "中午好" : h < 18 ? "下午好" : "晚上好";
  return tod + "," + session.displayName;
});
const subtitle = computed(
  () => `今天是 ${new Date().toLocaleDateString("zh-CN")},祝你出单大吉。`,
);

const quickActions = [
  { name: "selection-market", title: "选品市场", desc: "挑选货源,一键批量认领", icon: "rocket", bg: "linear-gradient(135deg,#8170ff,#5744e6)" },
  { name: "collected-products", title: "采集发布", desc: "编辑草稿,推送到 WB", icon: "cubes", bg: "linear-gradient(135deg,#4dadf7,#0369a1)" },
  { name: "all-products", title: "商品管理", desc: "已发布商品库存/价格", icon: "th-large", bg: "linear-gradient(135deg,#16a34a,#15803d)" },
  { name: "fbs-orders", title: "订单管理", desc: "FBS 新单与供货单", icon: "truck", bg: "linear-gradient(135deg,#f59e0b,#b45309)" },
  { name: "dashboard", title: "数据看板", desc: "GMV / 流量 / 转化", icon: "line-chart", bg: "linear-gradient(135deg,#ec4899,#be185d)" },
  { name: "settings", title: "全局设置", desc: "店铺 Token / 仓库同步", icon: "cog", bg: "linear-gradient(135deg,#6b7280,#374151)" },
];
</script>

<style scoped>
.wb-home-grid {
  display: grid;
  grid-template-columns: 1.2fr 1fr;
  gap: 16px;
}
@media (max-width: 1000px) {
  .wb-home-grid {
    grid-template-columns: 1fr;
  }
}

.wb-quick-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}
.wb-quick-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border-radius: var(--wb2-radius);
  border: 1px solid var(--wb2-border);
  background: #fff;
  color: var(--wb2-text-1);
  transition: all 180ms ease;
  text-decoration: none;
}
.wb-quick-item:hover {
  border-color: var(--wb2-brand);
  box-shadow: var(--wb2-shadow);
  transform: translateY(-1px);
}
.wb-quick-icon {
  width: 40px;
  height: 40px;
  border-radius: 10px;
  color: #fff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 16px;
  flex-shrink: 0;
  box-shadow: 0 4px 10px rgba(17, 24, 39, 0.08);
}
.wb-quick-title { font-weight: 600; font-size: 14px; }
.wb-quick-desc { font-size: 12px; color: var(--wb2-text-3); margin-top: 2px; }
.wb-quick-go { margin-left: auto; color: var(--wb2-text-4); }

.wb-steps {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.wb-steps li {
  display: flex;
  gap: 12px;
  align-items: flex-start;
}
.wb-steps-num {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: var(--wb2-brand-soft);
  color: var(--wb2-brand);
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  font-size: 13px;
}
.wb-steps-title { font-weight: 600; font-size: 14px; margin-bottom: 2px; }
.wb-steps-desc { font-size: 13px; color: var(--wb2-text-3); line-height: 1.55; }
.wb-steps-desc a { color: var(--wb2-brand); }

.wb-kv-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 0;
  border-bottom: 1px solid var(--wb2-divider);
  font-size: 13px;
}
.wb-kv-row:last-child { border-bottom: 0; }
.wb-kv-k { color: var(--wb2-text-3); }
.wb-kv-v { color: var(--wb2-text-1); font-weight: 500; }
.wb-badge .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  display: inline-block;
  animation: wb-pulse 1.4s ease-in-out infinite;
}
@keyframes wb-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

.wb-faq details {
  border-bottom: 1px solid var(--wb2-divider);
  padding: 10px 0;
}
.wb-faq details:last-child { border-bottom: 0; }
.wb-faq summary {
  cursor: pointer;
  font-size: 13px;
  font-weight: 500;
  color: var(--wb2-text-1);
  outline: none;
  list-style: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.wb-faq summary::-webkit-details-marker { display: none; }
.wb-faq summary::after {
  content: "+";
  color: var(--wb2-text-4);
  font-size: 16px;
  font-weight: 600;
}
.wb-faq details[open] summary::after { content: "−"; color: var(--wb2-brand); }
.wb-faq p {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--wb2-text-3);
  line-height: 1.6;
}
</style>
