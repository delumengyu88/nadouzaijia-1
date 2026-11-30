<template>
  <div class="page">
    <div class="page-head"><h1>在架查询</h1><span class="sub">按节目名或平台名查在架记录，回答「为什么查不到」；权利人投诉时管理员可单条下架。</span></div>
    <div class="card">
      <div class="filters">
        <t-input v-model="f.q" clearable placeholder="节目名 / 平台名（至少 2 个字）" style="width: 300px" @enter="search">
          <template #prefix-icon><search-icon /></template>
        </t-input>
        <t-select v-model="f.type" clearable placeholder="全部平台类型" style="width: 150px" :options="typeOptions" />
        <t-select v-model="f.state" clearable placeholder="全部状态" style="width: 160px" :options="STATES" />
        <t-button theme="primary" @click="search">查询</t-button>
        <t-button variant="outline" @click="reset">重置</t-button>
      </div>
      <t-alert v-if="!asked" theme="info" message="输入节目名或平台名，或选一个状态后查询。在架记录有上百万条，不加条件不列出。" />
      <template v-else>
        <t-table row-key="id" :data="rows" :columns="columns" :loading="loading" table-layout="fixed" hover :empty="emptyText">
          <template #program="{ row }"><b>{{ row.program_name }}</b><span v-if="row.program_title && row.program_title !== row.program_name" class="sub-line">{{ row.program_title }}</span></template>
          <template #platform="{ row }">{{ row.platform_name || row.platform_raw }}<span v-if="row.platform_raw !== row.platform_name" class="sub-line">原始名 {{ row.platform_raw }}</span></template>
          <template #type="{ row }"><t-tag :theme="row.platform_type === '待分类' ? 'warning' : 'default'" variant="light" size="small">{{ row.platform_type }}</t-tag></template>
          <template #seen="{ row }">{{ day(row.last_seen_on) }}<span class="sub-line">首次 {{ day(row.first_seen_on) }}</span></template>
          <template #state="{ row }">
            <t-tag :theme="stateOf(row).theme" variant="light" size="small">{{ stateOf(row).text }}</t-tag>
            <span v-if="stateOf(row).sub" class="sub-line">{{ stateOf(row).sub }}</span>
          </template>
          <template #frame="{ row }"><span :class="row.has_frame ? '' : 'muted'">{{ row.has_frame ? '有' : '无' }}</span></template>
          <template #rights="{ row }"><span v-if="row.rights_hit" class="warn">命中</span><span v-else class="muted">—</span></template>
          <template #op="{ row }">
            <t-button v-if="row.status !== 'excluded'" size="small" theme="danger" variant="outline" @click="openDown(row)">下架</t-button>
            <t-button v-else size="small" variant="outline" @click="restore(row)">恢复上架</t-button>
          </template>
        </t-table>
        <t-pagination v-model:current="page" v-model:page-size="size" :total="total" :page-size-options="[20, 50, 100]" class="pager" show-jumper @change="load" />
      </template>
    </div>

    <t-dialog v-model:visible="down.open" header="下架这条记录" :confirm-btn="{ content: '确认下架', theme: 'danger', loading: down.saving }" @confirm="doDown" @cancel="down.open = false">
      <p v-if="down.row">《{{ down.row.program_name }}》 · {{ down.row.platform_name || down.row.platform_raw }}</p>
      <t-form label-align="top">
        <t-form-item label="原因"><t-select v-model="down.reason" :options="REASONS" /></t-form-item>
        <t-form-item label="补充说明"><t-input v-model="down.extra" :maxlength="40" placeholder="例如投诉函编号" /></t-form-item>
      </t-form>
      <p class="muted small">下架后小程序立即搜不到这条记录；数据不删除，可随时恢复。操作记入日志。</p>
    </t-dialog>
  </div>
</template>
<script setup>
import { computed, onMounted, reactive, ref } from 'vue';
import { useRoute } from 'vue-router';
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next';
import { SearchIcon } from 'tdesign-icons-vue-next';
import { call, isAdmin, qs } from '../api.js';
import { PLATFORM_TYPES } from '../dict.js';
import { time } from '../format.js';

const route = useRoute();
const admin = computed(() => isAdmin());
const STATES = [
  { value: 'visible', label: '对外在架' },
  { value: 'delayed', label: '维权延迟公开' },
  { value: 'excluded', label: '已下架' },
  { value: 'rights', label: '命中维权片单' },
  { value: 'no_frame', label: '没有截图' },
  { value: 'with_frame', label: '有截图' },
];
const REASONS = ['权利人投诉', '节目名识别错误', '平台识别错误', '重复记录', '其他'].map((v) => ({ value: v, label: v }));
const typeOptions = [...PLATFORM_TYPES, '待分类'].map((v) => ({ value: v, label: v }));
const f = reactive({ q: route.query.q || '', type: '', state: '' });
const rows = ref([]);
const total = ref(0);
const page = ref(1);
const size = ref(20);
const loading = ref(false);
const asked = ref(false);
const day = (iso) => (iso ? time(iso).slice(0, 10) : '—');
const columns = computed(() => [
  { colKey: 'program', title: '节目', width: 200 },
  { colKey: 'platform', title: '平台', width: 200 },
  { colKey: 'type', title: '类型', width: 90 },
  { colKey: 'seen', title: '最近检测', width: 120 },
  { colKey: 'state', title: '状态', width: 150 },
  { colKey: 'frame', title: '截图', width: 64 },
  { colKey: 'rights', title: '维权', width: 64 },
  ...(admin.value ? [{ colKey: 'op', title: '操作', width: 100, fixed: 'right' }] : []),
]);
const emptyText = computed(() => (f.q ? `没有找到「${f.q}」。可能原因：节目名写法不同（试试简称或去掉季数）、还没有检测到、或被下架` : '没有符合条件的记录'));
function stateOf(r) {
  if (r.status === 'excluded') return { text: '已下架', theme: 'danger', sub: r.exclude_reason ? '原因：' + reasonText(r.exclude_reason) : '' };
  if (r.status === 'published' && !r.visible) return { text: '延迟公开', theme: 'warning', sub: day(r.publish_at) + ' 公开' };
  if (r.visible) return { text: '对外在架', theme: 'success', sub: '' };
  return { text: '未发布', theme: 'default', sub: '' };
}
const REASON_ZH = { manual: '人工下架', title_is_platform: '节目名是平台名', blacklist: '黑名单', rights: '维权片单' };
const reasonText = (v) => REASON_ZH[v] || (/[\u4e00-\u9fa5]/.test(v) ? v : '系统规则');

async function load() {
  if (!asked.value) return;
  loading.value = true;
  try {
    const r = await call('/listings?' + qs({ q: f.q.trim(), platform_type: f.type, state: f.state, limit: size.value, offset: (page.value - 1) * size.value }));
    rows.value = r.items; total.value = r.total;
  } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
function search() {
  if (f.q.trim().length === 1) return MessagePlugin.warning('关键词至少 2 个字');
  if (!f.q.trim() && !f.state && !f.type) return MessagePlugin.warning('请输入关键词或选择条件');
  asked.value = true; page.value = 1; load();
}
function reset() { Object.assign(f, { q: '', type: '', state: '' }); asked.value = false; rows.value = []; }

const down = reactive({ open: false, row: null, reason: '权利人投诉', extra: '', saving: false });
const openDown = (row) => Object.assign(down, { open: true, row, reason: '权利人投诉', extra: '' });
async function doDown() {
  if (down.reason === '其他' && down.extra.trim().length < 2) return MessagePlugin.warning('选「其他」时请写补充说明');
  const reason = (down.reason + (down.extra.trim() ? '：' + down.extra.trim() : '')).slice(0, 64);
  down.saving = true;
  try {
    await call(`/listings/${down.row.id}`, { method: 'PATCH', json: { status: 'excluded', reason } });
    MessagePlugin.success('已下架');
    down.open = false; load();
  } catch (e) { MessagePlugin.error(e.message); } finally { down.saving = false; }
}
function restore(row) {
  const d = DialogPlugin.confirm({
    header: '恢复上架？', body: `《${row.program_name}》 · ${row.platform_name || row.platform_raw} 将重新出现在搜索结果里。`,
    confirmBtn: '恢复上架', cancelBtn: '取消',
    onConfirm: async () => {
      try { await call(`/listings/${row.id}`, { method: 'PATCH', json: { status: 'published' } }); MessagePlugin.success('已恢复上架'); d.destroy(); load(); } catch (e) { MessagePlugin.error(e.message); }
    },
    onClose: () => d.destroy(),
  });
}
onMounted(() => { if (f.q) search(); });
</script>
<style scoped>
.pager { margin-top: 16px; }
.small { font-size: 12px; }
.warn { color: var(--td-warning-color); }
</style>
