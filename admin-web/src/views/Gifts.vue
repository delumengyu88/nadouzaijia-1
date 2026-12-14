<template>
  <div class="page">
    <div class="page-head"><h1>红包管理</h1><span class="sub">用户之间的送灵石记录：等额多份，先领先得，每人限领 1 份；24 小时没领完，剩余灵石退回发送人。只能查看，不涉及现金。</span></div>
    <div class="card" style="margin-bottom: 12px">待结算过期红包 {{ pending }} 个。这个数字长期不为 0，说明定时任务没有在跑。</div>
    <div class="card">
      <div class="filters">
        <t-input v-model="q" clearable placeholder="发送人或领取人的 SENH ID" style="width: 260px" @enter="search" />
        <t-select v-model="status" clearable placeholder="全部状态" :options="STATUS_OPTS" style="width: 140px" @change="search" />
        <t-button theme="primary" @click="search">查询</t-button>
      </div>
      <t-table row-key="id" :data="rows" :columns="columns" :loading="loading" table-layout="fixed" hover :empty="'还没有红包记录'">
        <template #sender="{ row }"><cell-text :text="row.sender_name || '微信用户'" cls="cell-link" @click="openUser(row.sender_id)" /><span class="sub-line mono">{{ row.sender_uid || '—' }}</span></template>
        <template #recipient="{ row }">
          <template v-if="row.total_shares > 1">
            <span>已领 {{ row.claimed_shares }}/{{ row.total_shares }} 份</span>
            <span v-if="row.claims && row.claims.length" class="sub-line">{{ claimNames(row) }}</span>
          </template>
          <template v-else-if="row.recipient_id"><cell-text :text="row.recipient_name || '微信用户'" cls="cell-link" @click="openUser(row.recipient_id)" /><span class="sub-line mono">{{ row.recipient_uid || '—' }}</span></template>
          <span v-else class="sub-line">{{ row.status === 'pending' ? '还没人领' : '没人领' }}</span>
        </template>
        <template #beans="{ row }"><b>{{ row.beans }}</b> 灵石<span v-if="row.total_shares > 1" class="sub-line">{{ row.total_shares }} 份 × {{ row.per_share_beans }}<template v-if="row.refunded_beans"> · 退回 {{ row.refunded_beans }}</template></span></template>
        <template #status="{ row }"><t-tag :theme="LOOK[row.status] || 'default'" variant="light" size="small">{{ row.status_text }}</t-tag></template>
        <template #created_at="{ row }">{{ time(row.created_at) }}</template>
        <template #done="{ row }">{{ row.claimed_at ? '领取 ' + time(row.claimed_at) : row.refunded_at ? '退回 ' + time(row.refunded_at) : '到期 ' + time(row.expires_at) }}</template>
      </t-table>
      <t-pagination v-model:current="page" v-model:page-size="size" :total="total" :page-size-options="[20, 50, 100]" class="pager" @change="load" />
    </div>
    <user-drawer v-model:visible="userOpen" :user-id="userId" />
  </div>
</template>
<script setup>
import { onMounted, ref } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { call, qs } from '../api.js';
import { time } from '../format.js';
import { C } from '../components/table.js';
import UserDrawer from '../components/UserDrawer.vue';

const LOOK = {
  pending: 'warning',
  claiming: 'primary',
  claimed: 'success',
  partial_refunded: 'warning',
  refunded: 'default',
};
const STATUS_OPTS = [
  { value: 'pending', label: '待领取' },
  { value: 'claiming', label: '领取中' },
  { value: 'claimed', label: '已领取' },
  { value: 'partial_refunded', label: '部分退回' },
  { value: 'refunded', label: '已退回' },
];
const columns = [
  C.text('sender', '发送人', 170),
  C.text('recipient', '领取人', 170),
  C.num('beans', '数量'),
  C.status('status', '状态', 96),
  C.time('created_at', '发出时间'),
  C.text('done', '领取 / 退回', 190),
];
const rows = ref([]);
const loading = ref(false);
const q = ref('');
const status = ref('');
const page = ref(1);
const size = ref(20);
const total = ref(0);
const pending = ref(0);
const userOpen = ref(false);
const userId = ref('');

function openUser(id) { userId.value = id; userOpen.value = true; }
function claimNames(row) {
  return (row.claims || []).map((c) => c.name).join('、');
}
function search() { page.value = 1; load(); }
async function load() {
  loading.value = true;
  try {
    const r = await call('/gifts?' + qs({ limit: size.value, offset: (page.value - 1) * size.value, status: status.value || undefined, q: q.value.trim() || undefined }));
    rows.value = r.items;
    total.value = r.total;
    pending.value = r.pending_expired || 0;
  } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
onMounted(load);
</script>
<style scoped>
.small { font-size: 12px; }
.mono { font-family: ui-monospace, Menlo, monospace; }
</style>
