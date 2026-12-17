<template>
  <div class="page">
    <div class="page-head"><h1>用户</h1><span class="sub">小程序用户的灵石余额、流水和订单。调整灵石余额和退款只有管理员能做。</span></div>
    <div class="card">
      <div class="filters">
        <t-input v-model="q" clearable placeholder="用户 SENH 编号 / 用户 ID" style="width: 300px" @enter="search">
          <template #prefix-icon><search-icon /></template>
        </t-input>
        <t-button theme="primary" @click="search">查询</t-button>
      </div>
      <t-table row-key="id" :data="rows" :columns="columns" :loading="loading" hover table-layout="fixed" :empty="'没有符合条件的用户'">
        <template #user="{ row }">
          <div class="name-line">
            <cell-text :text="userLabel(row)" cls="cell-link" @click="openUser(row.id)" />
            <t-tag v-if="row.banned" theme="danger" variant="light" size="small">已封禁</t-tag>
          </div>
          <span class="sub-line">{{ row.uid || 'SENH ID 未分配' }} · 用户号 {{ userNo(row.id) }}</span>
        </template>
        <template #phone="{ row }">{{ row.phone ? maskPhone(row.phone) : '—' }}</template>
        <template #created_at="{ row }">{{ time(row.created_at) }}</template>
        <template #orders_count="{ row }">{{ row.orders_count || 0 }}</template>
        <template #recharge_fen="{ row }">{{ row.recharge_fen ? yuan(row.recharge_fen) : '—' }}</template>
        <template #first_order_at="{ row }">{{ time(row.first_order_at) }}</template>
        <template #paid_fen="{ row }">{{ yuan(row.paid_fen || 0) }}</template>
        <template #latest="{ row }">
          <template v-if="row.latest_order">{{ row.latest_order.label }} · {{ row.latest_order.status_text }}</template>
          <span v-else>—</span>
        </template>
        <template #errand="{ row }">{{ row.open_errand ? '有' : '无' }}</template>
        <template #balance="{ row }"><b>{{ row.balance }}</b> 灵石</template>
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
import { C } from '../components/table.js';

const q = ref('');
const rows = ref([]);
const total = ref(0);
const page = ref(1);
const size = ref(20);
const loading = ref(false);
const open = ref(false);
const current = ref('');
const columns = [
  C.text('user', '用户', 200),
  C.fixed('phone', '手机', 124),
  C.time('created_at', '注册时间'),
  C.num('orders_count', '订单数'),
  C.money('recharge_fen', '累计充值'),
  C.time('first_order_at', '首次下单'),
  C.money('paid_fen', '累计实付'),
  C.text('latest', '最近一笔', 180),
  C.text('errand', '未完成跑腿', 110),
  C.num('balance', '灵石余额', { width: 104 }),
  C.ops('操作', [['详情']]),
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
