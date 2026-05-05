<template>
  <aside class="wb-sidebar2" aria-label="主导航">
    <div class="wb-sidebar2-brand">
      <div class="wb-sidebar2-logo">W</div>
      <div class="wb-sidebar2-name">
        WB 跨境 ERP
        <small>Wildberries</small>
      </div>
    </div>

    <div class="wb-sidebar2-scroll">
      <div class="wb-sidebar2-group" v-for="g in groups" :key="g.title">
        <div class="wb-sidebar2-group-title">{{ g.title }}</div>
        <router-link
          v-for="it in g.items"
          :key="it.name"
          class="wb-sidebar2-link"
          active-class="is-active"
          :to="{ name: it.name }"
          :title="it.label"
        >
          <i class="fa" :class="'fa-' + it.icon" />
          <span class="lbl">{{ it.label }}</span>
          <span v-if="it.badge" class="wb-badge" :class="it.badgeClass || 'wb-badge--brand'" style="font-size: 10px;">
            {{ it.badge }}
          </span>
        </router-link>
      </div>
    </div>

    <div class="wb-sidebar2-footer">
      <div v-if="!ui.sidebarCollapsed">© WB 跨境 ERP</div>
      <div v-else><i class="fa fa-heart" style="color: var(--wb2-brand);"></i></div>
    </div>
  </aside>
</template>

<script setup>
import { useUiStore } from "../stores/ui";

const ui = useUiStore();

const groups = [
  {
    title: "工作台",
    items: [
      { name: "workbench", label: "首页", icon: "home" },
      { name: "dashboard", label: "数据看板", icon: "line-chart" },
      { name: "data-analysis", label: "数据分析", icon: "bar-chart" },
    ],
  },
  {
    title: "商品中心",
    items: [
      { name: "selection-market", label: "选品市场", icon: "rocket" },
      { name: "collected-products", label: "采集发布", icon: "cubes" },
      { name: "excel-tasks", label: "批量任务", icon: "list-alt" },
      { name: "all-products", label: "商品管理", icon: "th-large" },
    ],
  },
  {
    title: "订单仓储",
    items: [
      { name: "fbs-orders", label: "订单管理", icon: "truck" },
      { name: "fbw-supplies", label: "FBW 供应", icon: "archive" },
    ],
  },
  {
    title: "营销推广",
    items: [{ name: "promotion", label: "广告与促销", icon: "bullhorn" }],
  },
  {
    title: "客户服务",
    items: [{ name: "communications", label: "客户沟通", icon: "comments" }],
  },
  {
    title: "系统",
    items: [{ name: "settings", label: "全局设置", icon: "cog" }],
  },
];
</script>
