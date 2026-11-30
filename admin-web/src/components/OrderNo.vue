<template>
  <span class="ono">
    <t-tooltip :content="no"><span class="mono">{{ full ? no : shortNo(no) }}</span></t-tooltip>
    <t-button variant="text" size="small" shape="square" title="复制订单号" @click.stop="doCopy"><template #icon><copy-icon /></template></t-button>
  </span>
</template>
<script setup>
import { MessagePlugin } from 'tdesign-vue-next';
import { CopyIcon } from 'tdesign-icons-vue-next';
import { copy, shortNo } from '../format.js';
const props = defineProps({ no: String, full: Boolean });
const doCopy = () => copy(props.no, () => MessagePlugin.success('订单号已复制'));
</script>
<style scoped>
.ono { display: inline-flex; align-items: center; gap: 2px; white-space: nowrap; }
</style>
