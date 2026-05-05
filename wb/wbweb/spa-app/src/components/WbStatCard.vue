<template>
  <div class="wb-stat-card" :class="tone ? 'tone-' + tone : ''">
    <div class="wb-stat-head">
      <span class="wb-stat-label">{{ label }}</span>
      <span v-if="icon" class="wb-stat-icon"><i class="fa" :class="'fa-' + icon" /></span>
    </div>
    <div class="wb-stat-value">
      <span>{{ displayValue }}</span>
      <span v-if="unit" class="unit">{{ unit }}</span>
    </div>
    <div v-if="delta !== null && delta !== undefined && delta !== ''" class="wb-stat-delta">
      <span :class="deltaClass">
        <i class="fa" :class="deltaUp ? 'fa-arrow-up' : 'fa-arrow-down'" />
        {{ Math.abs(Number(delta)).toFixed(1) }}%
      </span>
      <span>{{ deltaHint || "较上期" }}</span>
    </div>
    <div v-else-if="hint" class="wb-stat-delta">
      <span>{{ hint }}</span>
    </div>
  </div>
</template>

<script setup>
import { computed } from "vue";

const props = defineProps({
  label: { type: String, required: true },
  value: { type: [Number, String], default: 0 },
  unit: { type: String, default: "" },
  icon: { type: String, default: "" },
  tone: { type: String, default: "" }, // success / warning / danger / info
  delta: { type: [Number, String], default: null },
  deltaHint: { type: String, default: "" },
  hint: { type: String, default: "" },
  formatter: { type: Function, default: null },
});

const displayValue = computed(() => {
  if (props.formatter) return props.formatter(props.value);
  const v = props.value;
  if (typeof v === "number") {
    if (!isFinite(v)) return "—";
    if (Math.abs(v) >= 10000) return v.toLocaleString();
    return String(v);
  }
  return v;
});

const deltaUp = computed(() => Number(props.delta) >= 0);
const deltaClass = computed(() => (deltaUp.value ? "up" : "down"));
</script>
