<template>
  <div class="wb-popover-host" ref="hostEl" style="position: relative; display: inline-flex;">
    <div @click="toggle" style="display: inline-flex;">
      <slot name="trigger" :open="isOpen" :toggle="toggle" />
    </div>
    <transition name="wb-pop">
      <div
        v-show="isOpen"
        class="wb-popover is-open"
        :class="popClass"
      >
        <slot :close="close" />
      </div>
    </transition>
  </div>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount } from "vue";

defineProps({
  popClass: { type: String, default: "" },
});

const isOpen = ref(false);
const hostEl = ref(null);

function toggle() {
  isOpen.value = !isOpen.value;
}
function close() {
  isOpen.value = false;
}

function onDocClick(e) {
  if (!isOpen.value) return;
  if (hostEl.value && hostEl.value.contains(e.target)) return;
  isOpen.value = false;
}
function onKey(e) {
  if (e.key === "Escape") isOpen.value = false;
}

onMounted(() => {
  document.addEventListener("mousedown", onDocClick);
  document.addEventListener("keydown", onKey);
});
onBeforeUnmount(() => {
  document.removeEventListener("mousedown", onDocClick);
  document.removeEventListener("keydown", onKey);
});

defineExpose({ close, toggle });
</script>

<style scoped>
.wb-pop-enter-active,
.wb-pop-leave-active {
  transition: opacity 120ms ease, transform 120ms ease;
}
.wb-pop-enter-from,
.wb-pop-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
</style>
