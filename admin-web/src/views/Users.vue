<template>
  <div class="page">
    <div class="page-head"><h1>用户</h1><span class="sub">小程序用户的豆余额、流水和订单。调整豆余额和退款只有管理员能做。</span></div>
    <div class="card">
      <div class="filters">
        <t-input v-model="q" clearable placeholder="昵称 / 手机号 / 用户 ID" style="width: 300px" @enter="search">
          <template #prefix-icon><search-icon /></template>
        </t-input>
        <t-button theme="primary" @click="search">查询</t-button>
      </div>
      <t-table row-key="id" :data="rows" :columns="columns" :loading="loading" hover table-layout="fixed" :empty="'没有符合条件的用户'">
        <template #user="{ row }">
          <span class="cell-link" @click="openUser(row.id)">{{ userLabel(row) }}</span>
          <t-tag v-if="row.banned" theme="danger" variant="light" size="small" class="gap">已封禁</t-tag>
          <span class="sub-line">用户号 {{ userNo(row.id) }}</span>
        </template>
        <template #phone="{ row }">{{ row.phone ? maskPhone(row.phone) : '—' }}</template>
        <template #created_at="{ row }">{{ time(row.created_at) }}</template>
        <template #balance="{ row }"><b>{{ row.balance }}</b> 豆</template>
        <template #recharge_fen="{ row }">{{ row.recharge_fen ? yuan(row.recharge_fen) : '—' }}</template>
        <template #op="{ row }"><t-button size="small" variant="outline" @click="openUser(row.id)">详情</t-button></template>
      </t-table>
      <t-pagination v-model:current="page" v-model:page-size="size" :total="total" :page-size-options="[20, 50, 100]" class="pager" show-jumper @change="load" />
    </div>
    <user-drawer v-model:visible="open" :user-id="current" @changed="load" />
  </div>
</template>
<script setup>
import { onMounted, ref } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { SearchIcon } from 'tdesign-icons-vue-next';
import { call, qs } from '../api.js';
import { maskPhone, time, userLabel, userNo, yuan } from '../format.js';
import UserDrawer from '../components/UserDrawer.vue';

const q = ref('');
const rows = ref([]);
const total = ref(0);
const page = ref(1);
const size = ref(20);
const loading = ref(false);
const open = ref(false);
const current = ref('');
const columns = [
  { colKey: 'user', title: '用户', width: 220 },
  { colKey: 'phone', title: '手机', width: 140 },
  { colKey: 'created_at', title: '注册时间', width: 160 },
  { colKey: 'balance', title: '豆余额', width: 100, align: 'right' },
  { colKey: 'orders_count', title: '订单数', width: 90, align: 'right' },
  { colKey: 'recharge_fen', title: '累计充值', width: 120, align: 'right' },
  { colKey: 'op', title: '操作', width: 90, fixed: 'right' },
];
async function load() {
  loading.value = true;
  try {
    const r = await call('/users?' + qs({ q: q.value.trim(), limit: size.value, offset: (page.value - 1) * size.value }));
    rows.value = r.items; total.value = r.total;
  } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
const search = () => { page.value = 1; load(); };
const openUser = (id) => { current.value = id; open.value = true; };
onMounted(load);
</script>
<style scoped>
.pager { margin-top: 16px; }
.gap { margin-left: 6px; }
</style>
