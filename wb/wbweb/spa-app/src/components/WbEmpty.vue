<template>
  <div class="wb-empty">
    <i class="fa" :class="'fa-' + icon" aria-hidden="true" />
    <div v-if="title" class="title">{{ title }}</div>
    <div v-if="desc" class="desc">{{ desc }}</div>
    <div v-if="$slots.default" style="margin-top: 12px">
      <slot />
    </div>
  </div>
</template>

<script setup>
defineProps({
  icon: { type: String, default: "inbox" },
  title: { type: String, default: "暂无数据" },
  desc: { type: String, default: "" },
});
</script>
