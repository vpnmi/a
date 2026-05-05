<template>
  <header class="wb-topbar">
    <button
      type="button"
      class="wb-topbar-collapse"
      :title="ui.sidebarCollapsed ? '展开侧栏' : '收起侧栏'"
      @click="ui.toggleSidebar()"
    >
      <i class="fa" :class="ui.sidebarCollapsed ? 'fa-indent' : 'fa-outdent'" />
    </button>

    <nav class="wb-topbar-breadcrumb" aria-label="breadcrumb">
      <span v-for="(c, i) in crumbs" :key="i" style="display: inline-flex; align-items: center; gap: 8px;">
        <i v-if="i === 0" class="fa fa-home" style="font-size: 12px; color: var(--wb2-text-4);" />
        <span v-else class="sep">/</span>
        <span :class="i === crumbs.length - 1 ? 'cur' : ''">{{ c }}</span>
      </span>
    </nav>

    <div class="wb-topbar-grow" />

    <div class="wb-topbar-actions">
      <!-- 店铺切换 -->
      <WbPopover pop-class="wb-popover--ctx">
        <template #trigger>
          <div class="wb-topbar-ctx" :title="shop.currentShopName || '请选择店铺'">
            <i class="fa fa-shopping-bag" />
            <span class="lbl">店铺</span>
            <span class="val">{{ shop.currentShopName || "请选择店铺" }}</span>
            <i class="fa fa-angle-down" style="color: var(--wb2-text-4); font-size: 11px;" />
          </div>
        </template>
        <template #default="{ close }">
          <div class="wb-popover-caption">切换店铺</div>
          <div v-if="!shop.shops.length" class="wb-popover-item" style="color: var(--wb2-text-4);">
            <i class="fa fa-plug" />
            <span>暂无绑定的店铺</span>
          </div>
          <div
            v-for="s in shop.shops"
            :key="s.sid"
            class="wb-popover-item"
            :class="{ 'is-active': String(s.sid) === String(shop.currentSid) }"
            @click="onPickShop(s, close)"
          >
            <i class="fa fa-store" />
            <div style="flex: 1 1 auto; min-width: 0;">
              <div class="text-ellipsis" style="font-weight: 600;">{{ s.shop_name || s.name || "未命名店铺" }}</div>
              <div class="text-ellipsis" style="font-size: 11px; color: var(--wb2-text-4);">sid: {{ s.sid }}</div>
            </div>
            <i v-if="String(s.sid) === String(shop.currentSid)" class="fa fa-check" style="color: var(--wb2-brand);" />
          </div>
          <div class="wb-popover-divider" />
          <router-link to="/settings" class="wb-popover-item" @click="close">
            <i class="fa fa-cog" />
            <span>管理店铺与 Token</span>
          </router-link>
        </template>
      </WbPopover>

      <!-- 仓库切换 -->
      <WbPopover pop-class="wb-popover--ctx">
        <template #trigger>
          <div
            class="wb-topbar-ctx"
            :style="{ opacity: shop.currentSid ? 1 : 0.55 }"
            :title="shop.currentWhLabel || '未指定仓库'"
          >
            <i class="fa fa-truck" />
            <span class="lbl">仓库</span>
            <span class="val">{{ shop.currentWhLabel || "未指定" }}</span>
            <i class="fa fa-angle-down" style="color: var(--wb2-text-4); font-size: 11px;" />
          </div>
        </template>
        <template #default="{ close }">
          <div class="wb-popover-caption">发货仓</div>
          <div
            class="wb-popover-item"
            :class="{ 'is-active': !shop.currentWhId }"
            @click="onPickWh(null, close)"
          >
            <i class="fa fa-dot-circle-o" />
            <span>未指定（发布时再选）</span>
          </div>
          <div v-if="!shop.currentSid" class="wb-popover-item" style="color: var(--wb2-text-4);">
            <i class="fa fa-info-circle" />
            <span>请先选择店铺</span>
          </div>
          <div
            v-for="w in shop.warehouses"
            :key="w.id"
            class="wb-popover-item"
            :class="{ 'is-active': String(w.id) === String(shop.currentWhId) }"
            @click="onPickWh(w, close)"
          >
            <i class="fa fa-cube" />
            <div style="flex: 1 1 auto; min-width: 0;">
              <div class="text-ellipsis" style="font-weight: 600;">{{ w.address || w.name || "仓库" }}</div>
              <div v-if="w.id" class="text-ellipsis" style="font-size: 11px; color: var(--wb2-text-4);">ID: {{ w.id }}</div>
            </div>
          </div>
        </template>
      </WbPopover>

      <div style="width: 1px; height: 24px; background: var(--wb2-divider); margin: 0 4px;"></div>

      <!-- 用户菜单 -->
      <WbPopover>
        <template #trigger>
          <div class="wb-topbar-user">
            <div class="wb-topbar-avatar">{{ session.initial }}</div>
            <div style="line-height: 1.15;">
              <div class="uname">{{ session.displayName }}</div>
              <div v-if="session.isAdmin" style="font-size: 10px; color: var(--wb2-warning); font-weight: 600;">
                超级管理员
              </div>
            </div>
            <i class="fa fa-angle-down" style="color: var(--wb2-text-4); font-size: 11px;" />
          </div>
        </template>
        <template #default="{ close }">
          <div class="wb-popover-caption">账号</div>
          <router-link to="/settings" class="wb-popover-item" @click="close">
            <i class="fa fa-user-circle" />
            <span>个人信息与店铺</span>
          </router-link>
          <div class="wb-popover-item" @click="onSwitch(close)">
            <i class="fa fa-exchange" />
            <span>切换登录账号</span>
          </div>
          <div class="wb-popover-divider" />
          <div class="wb-popover-item is-danger" @click="onLogout(close)">
            <i class="fa fa-sign-out" />
            <span>退出登录</span>
          </div>
        </template>
      </WbPopover>
    </div>
  </header>
</template>

<script setup>
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useSessionStore } from "../stores/session";
import { useShopStore } from "../stores/shop";
import { useUiStore } from "../stores/ui";
import WbPopover from "./WbPopover.vue";

const route = useRoute();
const router = useRouter();
const session = useSessionStore();
const shop = useShopStore();
const ui = useUiStore();

const crumbs = computed(() => {
  const list = ["工作台"];
  if (route.meta && route.meta.crumb) list.push(route.meta.crumb);
  else if (route.meta && route.meta.title) list.push(route.meta.title);
  return list;
});

async function onPickShop(s, close) {
  await shop.setShop(s.sid);
  close();
}
function onPickWh(w, close) {
  shop.setWarehouse(w ? w.id : "");
  close();
}
async function onLogout(close) {
  close();
  await session.logout();
  router.push({ name: "login" });
}
async function onSwitch(close) {
  close();
  await session.logout();
  router.push({ name: "login" });
}
</script>
