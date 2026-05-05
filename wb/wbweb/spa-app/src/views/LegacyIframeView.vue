<template>
  <iframe
    class="wb-shell-content-frame wb-spa-legacy-frame"
    title="业务内容"
    :src="iframeSrc"
  />
</template>

<script setup>
import { computed } from "vue";
import { useRoute } from "vue-router";

const route = useRoute();

const iframeSrc = computed(() => {
  const m = route.meta || {};
  if (m.legacyQuery && m.legacyBase) {
    const q = new URLSearchParams(route.query).toString();
    return m.legacyBase + (q ? "?" + q : "");
  }
  return m.legacySrc || "/selection-market.html";
});
</script>
