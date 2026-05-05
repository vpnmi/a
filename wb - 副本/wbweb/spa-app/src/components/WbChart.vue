<template>
  <div ref="el" :style="{ width: '100%', height: height + 'px' }" />
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount, watch, shallowRef } from "vue";
import * as echarts from "echarts/core";
import { LineChart, BarChart, PieChart, ScatterChart } from "echarts/charts";
import {
  GridComponent,
  TooltipComponent,
  TitleComponent,
  LegendComponent,
  DataZoomComponent,
  MarkLineComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([
  LineChart,
  BarChart,
  PieChart,
  ScatterChart,
  GridComponent,
  TooltipComponent,
  TitleComponent,
  LegendComponent,
  DataZoomComponent,
  MarkLineComponent,
  CanvasRenderer,
]);

const props = defineProps({
  option: { type: Object, required: true },
  height: { type: Number, default: 300 },
});

const el = ref(null);
const inst = shallowRef(null);

function resize() {
  if (inst.value) inst.value.resize();
}

onMounted(() => {
  inst.value = echarts.init(el.value);
  inst.value.setOption(props.option);
  window.addEventListener("resize", resize);
});

watch(
  () => props.option,
  (v) => {
    if (inst.value) inst.value.setOption(v, true);
  },
  { deep: true },
);

onBeforeUnmount(() => {
  window.removeEventListener("resize", resize);
  if (inst.value) {
    inst.value.dispose();
    inst.value = null;
  }
});
</script>
