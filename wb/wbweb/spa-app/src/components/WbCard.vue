<template>
  <section class="wb-card" :class="{ 'wb-card--elevated': elevated }">
    <header v-if="title || $slots.title || $slots.extra" class="wb-card-header">
      <h3 v-if="title && !$slots.title" class="wb-card-title">{{ title }}</h3>
      <slot name="title" />
      <div v-if="$slots.extra" class="wb-card-extra">
        <slot name="extra" />
      </div>
    </header>
    <div class="wb-card-body" :class="bodyClass">
      <slot />
    </div>
  </section>
</template>

<script setup>
defineProps({
  title: { type: String, default: "" },
  elevated: { type: Boolean, default: false },
  bodyClass: { type: String, default: "" },
});
</script>
