<template>
  <t-tooltip :content="text" :disabled="!over" placement="top-left" :show-arrow="false">
    <span ref="el" class="cell-ellipsis" :class="cls" @mouseenter="check" @click="$emit('click')"><slot>{{ text }}</slot></span>
  </t-tooltip>
</template>
<script setup>
// 表格里的长文本：单行省略，只有真被截断时悬停才出完整内容。
import { onMounted, ref } from 'vue';
defineProps({ text: { type: [String, Number], default: '' }, cls: { type: [String, Array, Object], default: '' } });
defineEmits(['click']);
const el = ref(null);
const over = ref(false);
const check = () => { const e = el.value; over.value = !!e && e.scrollWidth > e.clientWidth + 1; };
onMounted(check);
</script>
