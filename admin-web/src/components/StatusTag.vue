<template>
  <t-tag :theme="look.theme" :variant="look.variant" size="small">{{ STATUS[status] || '其他' }}</t-tag>
</template>
<script setup>
import { computed } from 'vue';
import { STATUS, STATUS_LOOK } from '../dict.js';
const props = defineProps({ status: String });
const look = computed(() => STATUS_LOOK[props.status] || { theme: 'default', variant: 'light' });
</script>
