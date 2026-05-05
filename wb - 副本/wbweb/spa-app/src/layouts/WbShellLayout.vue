<template>
  <div class="wb-spa-shell" :class="{ 'is-collapsed': ui.sidebarCollapsed }">
    <WbSidebar />
    <WbTopbar />
    <!-- 给 legacy iframe 读取用的隐藏 input —— 他们按 id=wb-global-shop-sid 约定从 parent.document 取店铺 sid -->
    <input
      id="wb-global-shop-sid"
      type="hidden"
      :value="shop.currentSid"
    />
    <main class="wb-main2" :class="{ 'wb-main2--flush': route.meta && route.meta.flush }">
      <router-view :key="route.fullPath" />
    </main>
  </div>
</template>

<script setup>
import { onMounted, watch } from "vue";
import { useRoute } from "vue-router";
import WbTopbar from "../components/WbTopbar.vue";
import WbSidebar from "../components/WbSidebar.vue";
import { useSessionStore } from "../stores/session";
import { useShopStore } from "../stores/shop";
import { useUiStore } from "../stores/ui";

const route = useRoute();
const session = useSessionStore();
const shop = useShopStore();
const ui = useUiStore();

onMounted(async () => {
  ui.restore();
  shop._readLocal();
  await Promise.all([session.loadProfile(), shop.loadShops()]);
  if (shop.currentSid) shop.loadWarehouses();
  // 通知 legacy iframe：父窗口的店铺已经就绪，可以开始同步 hidden 值
  try {
    window.__wbGlobalShopReady = true;
    document.dispatchEvent(
      new CustomEvent("wb-global-shop-ready", { detail: { seller_sid: shop.currentSid } }),
    );
  } catch (e) {}
});

watch(
  () => shop.currentSid,
  (sid) => {
    if (sid) shop.loadWarehouses({ force: true });
    // 派发 change 事件供 legacy iframe 捕捉（legacy 端 relayParentDocEvent 会接）
    try {
      document.dispatchEvent(
        new CustomEvent("wb-global-shop-change", { detail: { seller_sid: sid || "" } }),
      );
    } catch (e) {}
  },
);

watch(
  () => route.fullPath,
  (to, from) => {
    console.log("[wb-route]", from, "->", to);
  },
);
</script>
