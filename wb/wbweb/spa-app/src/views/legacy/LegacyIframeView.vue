<template>
  <iframe
    ref="frameEl"
    class="wb-legacy-frame wb-spa-legacy-frame"
    title="业务内容"
    :src="iframeSrc"
  />
</template>

<script setup>
import { computed, ref, onMounted } from "vue";
import { useRoute } from "vue-router";

const route = useRoute();
const frameEl = ref(null);

const iframeSrc = computed(() => {
  const m = route.meta || {};
  const base = m.legacyBase || m.legacySrc || "/selection-market.html";
  if (m.legacyQuery) {
    const q = new URLSearchParams(route.query).toString();
    return base + (q ? (base.indexOf("?") >= 0 ? "&" : "?") + q : "");
  }
  return base;
});
</script>

<style scoped>
/* legacy 业务页在 iframe 内保留原状，顶栏/侧栏不重绘 */
iframe.wb-legacy-frame {
  width: 100%;
  height: calc(100vh - var(--wb2-topbar-h));
  border: 0;
  display: block;
  background: #fff;
}
</style>
