<template>
  <div class="page">
    <div class="page-head"><h1>操作日志</h1><span class="sub">后台每一次修改、导出、查看完整手机号、登录都在这里。手机号在日志里也打码显示。</span></div>
    <div class="card">
      <div class="filters">
        <t-select v-model="f.group" clearable placeholder="全部对象" style="width: 150px" :options="groups" />
        <t-select v-model="f.actor" clearable filterable placeholder="全部操作人" style="width: 160px" :options="actors" />
        <t-date-range-picker v-model="f.days" clearable :placeholder="['开始日', '结束日']" style="width: 260px" />
        <t-input v-model="f.q" clearable placeholder="订单号 / 账号 / 关键词" style="width: 220px" @enter="search" />
        <t-button theme="primary" @click="search">查询</t-button>
        <t-button variant="outline" @click="reset">重置</t-button>
      </div>
      <t-table row-key="id" :data="rows" :columns="columns" :loading="loading" table-layout="fixed" hover :empty="'没有符合条件的记录'"
               expand-on-row-click :expanded-row-keys="expanded" @expand-change="(k) => (expanded = k)">
        <template #created_at="{ row }">{{ time(row.created_at) }}</template>
        <template #summary="{ row }">
          <span>{{ row.summary }}</span>
          <span v-if="row.target && row.target.type === 'user'" class="sub-line">用户：{{ userLabel({ display_name: row.target.display_name, id: row.target.id }) }}</span>
        </template>
        <template #group="{ row }"><t-tag size="small" variant="light">{{ groupText(row.group) }}</t-tag></template>
        <template #expandedRow="{ row }">
          <t-table v-if="row.changes && row.changes.length" row-key="label" size="small" :data="row.changes" :columns="diffCols" class="diff" />
          <p v-else class="muted diff">这条记录没有字段变化</p>
        </template>
      </t-table>
      <t-pagination v-model:current="page" v-model:page-size="size" :total="total" :page-size-options="[20, 50, 100]" class="pager" show-jumper @change="load" />
    </div>
  </div>
</template>
<script setup>
import { onMounted, reactive, ref } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { call, qs } from '../api.js';
import { time, userLabel } from '../format.js';

const f = reactive({ group: '', actor: '', days: [], q: '' });
const rows = ref([]);
const total = ref(0);
const page = ref(1);
const size = ref(20);
const loading = ref(false);
const groups = ref([]);
const actors = ref([]);
const expanded = ref([]);
const columns = [
  { colKey: 'created_at', title: '时间', width: 150 },
  { colKey: 'actor', title: '操作人', width: 120 },
  { colKey: 'group', title: '对象', width: 110 },
  { colKey: 'summary', title: '内容' },
  { colKey: 'ip', title: '来源 IP', width: 130 },
];
const diffCols = [{ colKey: 'label', title: '项目', width: 200 }, { colKey: 'before', title: '原值' }, { colKey: 'after', title: '新值' }];
const groupText = (g) => (groups.value.find((x) => x.value === g) || {}).label || '其他';
async function load() {
  loading.value = true;
  const [from, to] = f.days || [];
  try {
    const r = await call('/audit-logs?' + qs({ group: f.group, actor: f.actor, q: f.q.trim(), day_from: from, day_to: to, limit: size.value, offset: (page.value - 1) * size.value }));
    rows.value = r.items; total.value = r.total;
    groups.value = r.groups; actors.value = r.actors.map((a) => ({ value: a, label: a }));
  } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
const search = () => { page.value = 1; load(); };
function reset() { Object.assign(f, { group: '', actor: '', days: [], q: '' }); search(); }
onMounted(load);
</script>
<style scoped>
.pager { margin-top: 16px; }
.diff { margin: 4px 0; }
</style>
