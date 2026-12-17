<template>
  <div class="page">
    <div class="page-head">
      <h1>平台需求</h1>
      <span class="sub">勾选公开后，小程序热门呼声榜只显示标准平台名、类型和想测人数。补充说明只在这里看。</span>
    </div>
    <div class="card">
      <div class="filters">
        <t-input v-model="q" clearable placeholder="平台名称" style="width: 220px" @enter="load" />
        <t-select v-model="status" clearable placeholder="全部状态" :options="STATUS" style="width: 140px" @change="load" />
        <t-select v-model="isPublic" clearable placeholder="是否公开" :options="PUBLICS" style="width: 140px" @change="load" />
        <t-button theme="primary" @click="load">查询</t-button>
      </div>
      <t-tabs v-model="tab">
        <t-tab-panel value="board" label="呼声排行">
          <t-table row-key="id" :data="wishlist" :columns="boardColumns" :loading="loading" table-layout="fixed" hover :empty="'还没有平台需求'">
            <template #platform_name="{ row }"><cell-text :text="row.platform_name" /></template>
            <template #vote_count="{ row }"><b>{{ row.vote_count }}</b></template>
            <template #status="{ row }">
              <t-select :value="row.status" size="small" :options="STATUS" @change="(value) => setStatus(row, value)" />
            </template>
            <template #is_public="{ row }">
              <t-switch :value="row.is_public" size="small" @change="(value) => setPublic(row, value)" />
            </template>
            <template #op="{ row }">
              <t-button size="small" variant="text" @click="openEdit(row)">编辑</t-button>
              <t-button size="small" variant="text" @click="openMerge(row)">合并</t-button>
            </template>
          </t-table>
        </t-tab-panel>
        <t-tab-panel value="raw" label="提交明细">
          <t-table row-key="id" :data="requests" :columns="rawColumns" :loading="loading" table-layout="fixed" hover :empty="'还没有用户提交'">
            <template #uid="{ row }"><span class="mono">{{ row.uid }}</span></template>
            <template #platform_name="{ row }"><cell-text :text="row.platform_name" /></template>
            <template #note="{ row }"><cell-text :text="row.note || '—'" /></template>
            <template #status="{ row }"><t-tag size="small" variant="light" :theme="LOOK[row.status] || 'default'">{{ row.status_text }}</t-tag></template>
            <template #wishlist="{ row }">#{{ row.wishlist_id }} {{ row.wishlist_name }}</template>
            <template #created_at="{ row }">{{ time(row.created_at) }}</template>
          </t-table>
        </t-tab-panel>
      </t-tabs>
    </div>

    <t-dialog v-model:visible="edit.open" header="编辑标准平台" :confirm-btn="{ content: '保存', loading: edit.saving }" @confirm="saveEdit">
      <t-form label-align="top">
        <t-form-item label="标准平台名"><t-input v-model="edit.platform_name" :maxlength="60" /></t-form-item>
        <t-form-item label="平台类型"><t-select v-model="edit.platform_type" :options="TYPES" /></t-form-item>
        <t-form-item label="状态"><t-select v-model="edit.status" :options="STATUS" /></t-form-item>
        <t-form-item label="公开到呼声榜"><t-switch v-model="edit.is_public" /></t-form-item>
      </t-form>
    </t-dialog>

    <t-dialog v-model:visible="merge.open" header="合并重复需求" :confirm-btn="{ content: '合并到目标', loading: merge.saving }" @confirm="saveMerge">
      <p class="hint">把「{{ merge.sourceName }}」的投票和提交明细并入目标。源条目会删掉，想测人数按去重后的人数重算。</p>
      <t-select v-model="merge.targetId" :options="mergeOptions" placeholder="选择要保留的目标" />
    </t-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { call, qs } from '../api.js';
import { time } from '../format.js';
import { C } from '../components/table.js';
import CellText from '../components/CellText.vue';

const STATUS = [
  { value: 'pending', label: '评估中' },
  { value: 'planned', label: '已排期' },
  { value: 'launched', label: '已上线' },
  { value: 'rejected', label: '未采纳' },
];
const TYPES = ['有线', 'IPTV', 'OTT', 'APP', '小程序'].map((value) => ({ value, label: value }));
const PUBLICS = [
  { value: 'true', label: '已公开' },
  { value: 'false', label: '未公开' },
];
const LOOK = { pending: 'warning', planned: 'primary', launched: 'success', rejected: 'default' };

const tab = ref('board');
const q = ref('');
const status = ref('');
const isPublic = ref('');
const loading = ref(false);
const wishlist = ref([]);
const requests = ref([]);
const edit = reactive({
  open: false, saving: false, id: 0, platform_name: '', platform_type: '有线', status: 'pending', is_public: false,
});
const merge = reactive({ open: false, saving: false, sourceId: 0, sourceName: '', targetId: null });

const boardColumns = [
  C.num('vote_count', '想测人数'),
  C.text('platform_name', '标准平台名', 220),
  C.tag('platform_type', '类型', 100),
  C.status('status', '状态', 140),
  C.tag('is_public', '公开到呼声榜', 130),
  C.ops('操作', [['编辑', '合并']]),
];
const rawColumns = [
  C.plain('uid', '用户 ID', 140),
  C.text('platform_name', '提交平台名', 180),
  C.tag('platform_type', '类型', 100),
  C.text('note', '补充说明', 220),
  C.status('status', '状态', 110),
  C.plain('wishlist', '关联需求池', 180),
  C.time('created_at', '提交时间'),
];
const mergeOptions = computed(() => wishlist.value
  .filter((row) => row.id !== merge.sourceId)
  .map((row) => ({ value: row.id, label: `#${row.id} ${row.platform_name} · ${row.platform_type} · ${row.vote_count} 人` })));

async function load() {
  loading.value = true;
  try {
    const data = await call('/api/v3/admin/platform-requests?' + qs({
      status: status.value || undefined,
      is_public: isPublic.value || undefined,
      q: q.value.trim() || undefined,
    }));
    wishlist.value = data.wishlist || [];
    requests.value = data.requests || [];
  } catch (error) {
    MessagePlugin.error(error.message);
  } finally {
    loading.value = false;
  }
}

async function patch(id, json, ok) {
  await call(`/api/v3/admin/platform-wishlist/${id}`, { method: 'PATCH', json });
  MessagePlugin.success(ok);
  load();
}

async function setStatus(row, value) {
  if (!value || value === row.status) return;
  try { await patch(row.id, { status: value }, '状态已更新'); }
  catch (error) { MessagePlugin.error(error.message); load(); }
}

async function setPublic(row, value) {
  if (value === row.is_public) return;
  try { await patch(row.id, { is_public: value }, value ? '已公开到呼声榜' : '已取消公开'); }
  catch (error) { MessagePlugin.error(error.message); load(); }
}

function openEdit(row) {
  Object.assign(edit, {
    open: true, saving: false, id: row.id, platform_name: row.platform_name,
    platform_type: row.platform_type, status: row.status, is_public: row.is_public,
  });
}

async function saveEdit() {
  const name = edit.platform_name.trim();
  if (!name) { MessagePlugin.warning('请填写标准平台名'); return; }
  edit.saving = true;
  try {
    await patch(edit.id, {
      platform_name: name,
      platform_type: edit.platform_type,
      status: edit.status,
      is_public: edit.is_public,
    }, '已保存');
    edit.open = false;
  } catch (error) {
    MessagePlugin.error(error.message);
  } finally {
    edit.saving = false;
  }
}

function openMerge(row) {
  const other = wishlist.value.find((item) => item.id !== row.id);
  Object.assign(merge, {
    open: true, saving: false, sourceId: row.id, sourceName: row.platform_name, targetId: other ? other.id : null,
  });
}

async function saveMerge() {
  if (!merge.targetId) { MessagePlugin.warning('请选择要保留的目标'); return; }
  merge.saving = true;
  try {
    await call('/api/v3/admin/platform-wishlist/merge', {
      method: 'POST',
      json: { source_id: merge.sourceId, target_id: merge.targetId },
    });
    MessagePlugin.success('已合并');
    merge.open = false;
    load();
  } catch (error) {
    MessagePlugin.error(error.message);
  } finally {
    merge.saving = false;
  }
}

onMounted(load);
</script>

<style scoped>
.hint { margin: 0 0 12px; color: var(--td-text-color-secondary); }
.mono { font-family: ui-monospace, Menlo, monospace; }
</style>
