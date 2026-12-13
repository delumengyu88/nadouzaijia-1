<template>
  <div class="page">
    <div class="page-head"><h1>数据入库</h1><span class="sub">每天自动从检测数据增量入库。这里看入库结果、处理待分类平台、补传文件和调整入库规则。</span></div>

    <div class="grid">
      <div class="card stat"><div class="label">对外在架记录</div><b>{{ num(ov.listings_visible) }}</b><span class="sub-line">数据更新至 {{ ov.data_updated_to || '—' }}</span></div>
      <div class="card stat"><div class="label">截图覆盖率</div><b>{{ pct(ov.listings_with_frame, ov.listings_visible) }}</b><span class="sub-line">有截图 {{ num(ov.listings_with_frame) }} 条</span></div>
      <div class="card stat"><div class="label">维权延迟公开中</div><b>{{ num(ov.listings_delayed) }}</b><span class="sub-line">维权片单 {{ rightsText }}</span></div>
      <div class="card stat"><div class="label">待分类平台</div><b>{{ pending.length }}</b><span class="sub-line">归类后才对外显示</span></div>
    </div>

    <t-tabs v-model="tab" class="tabs">
      <t-tab-panel value="batches" label="入库批次">
        <div class="card">
          <t-table row-key="id" :data="batches" :columns="batchCols" :loading="loading" table-layout="fixed" hover :empty="'还没有入库批次'"
                   :expanded-row-keys="expanded" :expand-icon="true" @expand-change="(k) => (expanded = k)">
            <template #expandedRow="{ row }"><div class="why">
              <div v-if="row.error" class="err">失败原因：{{ errText(row.error) }}</div>
              <div class="pending-line"><b>待复核拦截</b> {{ pendingText(row) }}<span class="muted small">规则 R1–R4 命中后先隐藏，记录仍在，不是删除。展开数字来自本批 excluded_by_reason.pending_review。</span></div>
              <div><b>排除原因分布：</b><span v-if="!reasons(row).length" class="muted">没有排除</span>
                <t-tag v-for="r in reasons(row)" :key="r.key" variant="light" class="gap">{{ r.label }} {{ num(r.n) }}</t-tag></div>
              <div v-for="r in reasons(row).filter((x) => x.examples.length)" :key="r.key + 'e'" class="muted small">{{ r.label }}举例：{{ r.examples.join('、') }}</div>
              <div v-if="taskText(row)" class="muted small">{{ taskText(row) }}</div>
            </div></template>
            <template #status="{ row }">
              <t-tag :theme="row.status === 'success' ? 'success' : row.status === 'failed' ? 'danger' : 'primary'" variant="light" size="small">{{ BATCH[row.status] || '进行中' }}</t-tag>
              <cell-text v-if="row.error" :text="errText(row.error)" cls="sub-line err" />
            </template>
            <template #source="{ row }"><cell-text :text="sourceText(row.source)" /></template>
            <template #nums="{ row }"><cell-text :text="`读入 ${num(row.rows_total)} · 新增 ${num(row.rows_new)} · 更新 ${num(row.rows_updated)}`" /><cell-text :text="`维权命中 ${num(row.rows_rights)} · 排除 ${num(row.rows_excluded)} · 待分类 ${num(row.rows_unclassified)}`" cls="sub-line" /></template>
            <template #started_at="{ row }">{{ time(row.started_at) }}<span class="sub-line">数据截至 {{ time(row.cursor_to) }}</span></template>
          </t-table>
          <p class="muted small">点每行左侧箭头展开，看失败原因和排除原因分布。</p>
        </div>
      </t-tab-panel>

      <t-tab-panel value="todo" :label="`待处理${pending.length ? '（' + pending.length + '）' : ''}`">
        <div class="card">
          <h2>待分类平台 <span class="muted small">平台只归五类；归类后这些记录才对外显示。</span></h2>
          <t-table row-key="platform_raw" :data="pending" :columns="platCols" table-layout="fixed" :empty="'没有待分类平台'">
            <template #op="{ row }">
              <div class="ops">
                <t-select v-model="pick[row.platform_raw]" placeholder="选择类型" style="width: 120px" :options="TYPE_OPTS" size="small" />
                <t-button size="small" theme="primary" variant="outline" :disabled="!pick[row.platform_raw]" @click="classify(row)">归类</t-button>
              </div>
            </template>
          </t-table>
        </div>
        <div class="card">
          <h2>已归类平台 <span class="muted small">归错了可以在这里改；「按规则」表示恢复自动归类。</span></h2>
          <div class="filters"><t-input v-model="pq" clearable placeholder="平台名" style="width: 240px" /></div>
          <t-table row-key="platform_raw" :data="shownPlatforms" :columns="platCols2" table-layout="fixed" :pagination="{ pageSize: 10, total: shownPlatforms.length }" :empty="'没有平台'">
            <template #type="{ row }">{{ row.platform_type }}<span v-if="row.manual" class="sub-line">人工归类</span></template>
            <template #op="{ row }">
              <div class="ops">
                <t-select v-model="pick[row.platform_raw]" placeholder="改为" style="width: 120px" :options="[...TYPE_OPTS, { value: '__rule', label: '按规则' }]" size="small" />
                <t-button size="small" variant="outline" :disabled="!pick[row.platform_raw]" @click="classify(row)">保存</t-button>
              </div>
            </template>
          </t-table>
        </div>
        <div class="card">
          <h2>待核验帧任务 <span class="muted small">有截图但不在任务列表里的检测任务，平台名来自截图识别，核验后才会入库。</span></h2>
          <t-table row-key="task_id" :data="orphans" :columns="orphanCols" table-layout="fixed" :empty="'没有待核验的帧任务'">
            <template #status="{ row }"><t-tag variant="light" size="small">{{ row.status && /[\u4e00-\u9fa5]/.test(row.status) ? row.status : '待核验' }}</t-tag></template>
          </t-table>
        </div>
      </t-tab-panel>

      <t-tab-panel v-if="admin" value="upload" label="上传文件">
        <div class="card">
          <div class="up"><div><b>片名平台矩阵（CSV）</b><span class="sub-line">自动入库失败时的兜底：手动上传一次矩阵，按同样规则合并，截图在下次同步时补上。</span></div>
            <t-button variant="outline" :loading="busy === 'matrix'" @click="pickFile('matrix', '.csv')">选择文件</t-button></div>
          <div class="up"><div><b>维权片单（CSV / Excel）</b><span class="sub-line">替换当前片单（保留别名库）。命中的记录按「数据配置」里的方式延迟公开或不公开。当前：{{ rightsText }}</span></div>
            <t-button variant="outline" :loading="busy === 'titles'" @click="pickFile('titles', '.csv,.xlsx')">选择文件</t-button></div>
          <div class="up"><div><b>片名写法对照表（JSON / CSV）</b><span class="sub-line">追加到当前片单，用于把又名、英文名合并到正名。</span></div>
            <t-button variant="outline" :loading="busy === 'alias'" @click="pickFile('alias', '.json,.csv')">选择文件</t-button></div>
          <input ref="fileEl" type="file" style="display: none" @change="upload">
        </div>
      </t-tab-panel>

      <t-tab-panel value="config" label="数据配置">
        <div v-if="cfg" class="card">
          <div class="field"><div class="label">APP 平台结果<span class="hint">以「已归类平台」的当前类型为准；类型是 APP 的，用户检索到就直接展示</span></div>
            <div class="ctl"><t-switch v-model="cfg.app_free" :disabled="!admin" :label="['直接展示', '需付费']" /></div></div>
          <div class="field"><div class="label">APP 排除名单<span class="hint">手机厂商自带的视频应用（平台名包含这些词，不分大小写）不算免费 APP，归到付费组显示「厂商应用」。OTT 本来就不算 APP</span></div>
            <div class="ctl"><t-tag-input v-model="cfg.app_exclude" :disabled="!admin" clearable placeholder="输入后回车，例如 OPPO" style="width: 420px" /></div></div>
          <div class="field"><div class="label">非 APP 平台结果<span class="hint">有线、IPTV、OTT、小程序、待分类。改归类后下一次检索即生效；只影响展示，不改数据</span></div>
            <div class="ctl"><t-radio-group v-model="cfg.non_app_mode" :disabled="!admin"><t-radio value="paid">展示，付费后看详情</t-radio><t-radio value="hidden">不展示</t-radio><t-radio value="free">直接展示</t-radio></t-radio-group></div></div>
          <div class="field"><div class="label">维权片单命中后<span class="hint">延迟公开：到期自动出现在搜索里；不公开：一直不出现</span></div>
            <div class="ctl"><t-radio-group v-model="cfg.rights_action" :disabled="!admin"><t-radio value="delay">延迟公开</t-radio><t-radio value="exclude">不公开</t-radio></t-radio-group></div></div>
          <div class="field"><div class="label">延迟天数<span class="hint">选「延迟公开」时生效</span></div>
            <div class="ctl"><t-input-number v-model="cfg.delay_days" :min="0" :max="365" theme="normal" :disabled="!admin" /><span class="unit">天</span></div></div>
          <div class="field"><div class="label">没有截图的记录不对外<span class="hint">默认关闭：搜索按矩阵匹配，截图不是上架门槛</span></div>
            <div class="ctl"><t-switch v-model="cfg.require_frame" :disabled="!admin" /></div></div>
          <div class="field"><div class="label">数据保留<span class="hint">超过这个天数没再检测到的记录不再展示</span></div>
            <div class="ctl"><t-input-number v-model="cfg.history_days" :min="1" :max="3650" theme="normal" :disabled="!admin" /><span class="unit">天</span></div></div>
          <div class="field"><div class="label">节目名黑名单<span class="hint">识别成节目名的导航文字、平台名，回车添加；另会自动并入内置平台名</span></div>
            <div class="ctl"><t-tag-input v-model="cfg.title_blacklist" clearable :disabled="!admin" placeholder="输入后回车" style="width: 420px" /></div></div>
          <t-collapse :default-value="[]" borderless class="mt">
            <t-collapse-panel value="tech" header="技术参数（一般不用改）">
              <div class="field"><div class="label">图片签名链接有效期</div><div class="ctl"><t-input-number v-model="cfg.signed_url_ttl" :min="1" :max="3600" theme="normal" :disabled="!admin" /><span class="unit">秒</span></div></div>
              <div class="field"><div class="label">打码图模糊半径</div><div class="ctl"><t-input-number v-model="cfg.blur_radius" :min="0" :max="50" theme="normal" :disabled="!admin" /><span class="unit">像素</span></div></div>
              <div class="field"><div class="label">每个检索词的模糊匹配上限</div><div class="ctl"><t-input-number v-model="cfg.fuzzy_limit" :min="1" :max="50" theme="normal" :disabled="!admin" /><span class="unit">个</span></div></div>
            </t-collapse-panel>
          </t-collapse>
          <div v-if="admin" class="right"><t-button variant="outline" @click="initCfg">放弃修改</t-button><t-button theme="primary" class="gap" @click="reviewCfg">保存</t-button></div>
          <p v-else class="muted small">只有管理员可以修改数据配置。</p>
        </div>
      </t-tab-panel>
    </t-tabs>

    <t-dialog v-model:visible="confirm.open" header="确认修改数据配置" :confirm-btn="{ content: '确认保存', loading: confirm.saving }" @confirm="saveCfg" @cancel="confirm.open = false">
      <t-table row-key="label" :data="confirm.rows" :columns="diffCols" size="small" />
    </t-dialog>
    <t-dialog v-model:visible="result.open" header="上传结果" :cancel-btn="null" confirm-btn="知道了" @confirm="result.open = false">
      <t-descriptions :column="1" bordered size="small"><t-descriptions-item v-for="r in result.rows" :key="r[0]" :label="r[0]">{{ r[1] }}</t-descriptions-item></t-descriptions>
    </t-dialog>
  </div>
</template>
<script setup>
import { computed, onMounted, reactive, ref } from 'vue';
import { useRoute } from 'vue-router';
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next';
import { call, isAdmin } from '../api.js';
import { PLATFORM_TYPES } from '../dict.js';
import { time } from '../format.js';
import { C } from '../components/table.js';

const route = useRoute();
const admin = computed(() => isAdmin());
const tab = ref(route.query.tab || 'batches');
const loading = ref(false);
const batches = ref([]);
const expanded = ref([]);
const platforms = ref([]);
const pending = ref([]);
const pq = ref('');
const shownPlatforms = computed(() => platforms.value.filter((p) => p.platform_type !== '待分类' && (!pq.value || p.platform_raw.includes(pq.value))));
const pick = reactive({});
const ov = ref({});
const rights = ref({});
const cfg = ref(null);
let cfgSaved = null;
const busy = ref('');
const fileEl = ref(null);
let target = '';
const confirm = reactive({ open: false, rows: [], changes: {}, saving: false });
const result = reactive({ open: false, rows: [] });

const TYPE_OPTS = PLATFORM_TYPES.map((v) => ({ value: v, label: v }));
const BATCH = { success: '成功', failed: '失败', running: '进行中' };
const REASON = {
  missing_field: '缺字段', test: '测试任务', not_consensus: '识别结果不一致', not_completed: '任务未完成',
  title_is_platform: '节目名是平台名', stop_word: '停用词', before_cursor: '早于上次入库',   absent_from_source: '源数据已没有（标为下架）',
  pending_review: '待复核',
};
const num = (v) => (v == null ? '—' : Number(v).toLocaleString('zh-CN'));
const pct = (a, b) => (b ? Math.round((a / b) * 1000) / 10 + '%' : '—');
const rightsText = computed(() => (rights.value.titles ? `${num(rights.value.titles)} 部 / ${num(rights.value.spellings)} 个写法` : '未导入'));
const sourceText = (s) => (!s ? '—' : s === 'workbench-upload' ? '后台手动上传' : /[\u4e00-\u9fa5]/.test(s) ? s : '自动同步');
const errText = (e) => (e && /[\u4e00-\u9fa5]/.test(e) ? e : '入库校验未通过（详情见服务器日志）');
function pendingText(row) {
  const n = (row.excluded_by_reason || {}).pending_review;
  return typeof n === 'number' ? num(n) + ' 条' : '本批未记录';
}
function reasons(row) {
  const ex = row.excluded_by_reason || {};
  return Object.keys(ex).filter((k) => k !== 'pending_review' && typeof ex[k] === 'number').map((k) => ({
    key: k, n: ex[k], label: REASON[k] || '其他规则', examples: ((ex.examples || {})[k] || []).slice(0, 8),
  }));
}
function taskText(row) {
  const t = (row.excluded_by_reason || {}).tasks;
  return t && t.total ? `任务列表 ${num(t.total)} 条：采用 ${num(t.used)}，未完成 ${num(t.not_done || 0)}，测试 ${num(t.test || 0)}` : '';
}
const orphans = computed(() => ((batches.value[0] && batches.value[0].excluded_by_reason) || {}).orphan_frame_tasks || []);
// 选择框 120 + 按钮，操作列不随表格拉宽而留大块空白
const pickOps = (label) => ({ width: 120 + 4 + 12 * label.length + 16 + 24 + 8 });
const batchCols = [
  C.fixed('id', '批次', 136),
  C.text('source', '来源', 160),
  C.status('status', '状态', 140),
  C.text('nums', '行数', 280),
  C.time('started_at', '开始时间', { width: 196 }),
];
const platCols = [
  C.plain('platform_raw', '平台原始名', 360),
  C.num('listings', '记录数'),
  C.fixed('op', '归类', pickOps('归类').width),
];
const platCols2 = [
  C.plain('platform_raw', '平台原始名', 360),
  C.tag('type', '当前类型', 112),
  C.num('listings', '记录数'),
  C.fixed('op', '修改', pickOps('保存').width),
];
const orphanCols = [
  C.plain('task_id', '任务', 300),
  C.plain('platform', '平台（截图识别）', 220),
  C.num('frames', '帧数', { width: 88 }),
  C.status('status', '状态', 112),
];
const diffCols = [C.wrap('label', '项目', 160), C.wrap('before', '原值', 220), C.wrap('after', '新值', 220)];

async function load() {
  loading.value = true;
  try {
    const [b, p, u, o, r, d] = await Promise.all([call('/ingest/batches?limit=30'), call('/platforms'), call('/platforms?platform_type=' + encodeURIComponent('待分类')), call('/data-overview'), call('/rights'), call('/config/data')]);
    batches.value = b.items; platforms.value = p.items; pending.value = u.items; ov.value = o; rights.value = r;
    cfgSaved = d.value; initCfg();
  } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
function initCfg() { cfg.value = JSON.parse(JSON.stringify(cfgSaved)); }

function classify(row) {
  const choice = pick[row.platform_raw];
  const t = choice === '__rule' ? null : choice;
  const d = DialogPlugin.confirm({
    header: '确认归类',
    body: `把平台「${row.platform_raw}」${t ? '归为 ' + t : '恢复按规则自动归类'}，会更新 ${num(row.listings)} 条记录。操作记入日志。`,
    confirmBtn: '确认', cancelBtn: '取消',
    onConfirm: async () => {
      try {
        const r = await call('/platforms/' + encodeURIComponent(row.platform_raw), { method: 'PUT', json: { platform_type: t } });
        MessagePlugin.success(`已归类，更新 ${num(r.listings)} 条记录`);
        d.destroy(); delete pick[row.platform_raw]; load();
      } catch (e) { MessagePlugin.error(e.message); }
    },
    onClose: () => d.destroy(),
  });
}

function pickFile(kind, accept) { target = kind; fileEl.value.accept = accept; fileEl.value.value = ''; fileEl.value.click(); }
async function upload() {
  const file = fileEl.value.files[0];
  if (!file) return;
  const path = { matrix: '/ingest/matrix', titles: '/rights?kind=titles', alias: '/rights?kind=alias_map' }[target];
  busy.value = target;
  try {
    const r = await call(path, { method: 'POST', body: file, headers: { 'Content-Type': 'application/octet-stream' } });
    result.rows = target === 'matrix'
      ? [['批次', r.id], ['状态', BATCH[r.status] || '进行中'], ['读入', num(r.rows_total)], ['新增', num(r.rows_new)], ['更新', num(r.rows_updated)], ['排除', num(r.rows_excluded)], ['待分类', num(r.rows_unclassified)]]
      : [['当前片单写法数', num(r.spellings)], ['重新核对的记录', num(r.rechecked)]];
    result.open = true;
    load();
  } catch (e) { MessagePlugin.error(e.message); } finally { busy.value = ''; }
}

const NON_APP = { paid: '展示，付费后看详情', hidden: '不展示', free: '直接展示' };
const CFG_LABEL = {
  app_free: ['APP 平台结果', (v) => (v ? '直接展示' : '需付费')],
  app_exclude: ['APP 排除名单', (v) => (v && v.length ? v.join('、') : '空')],
  non_app_mode: ['非 APP 平台结果', (v) => NON_APP[v] || v],
  rights_action: ['维权命中后', (v) => (v === 'exclude' ? '不公开' : '延迟公开')], delay_days: ['延迟天数', (v) => v + ' 天'],
  require_frame: ['没有截图不对外', (v) => (v ? '开' : '关')], history_days: ['数据保留', (v) => v + ' 天'],
  title_blacklist: ['节目名黑名单', (v) => (v && v.length ? v.join('、') : '空')], signed_url_ttl: ['签名链接有效期', (v) => v + ' 秒'],
  blur_radius: ['模糊半径', (v) => v + ' 像素'], fuzzy_limit: ['模糊匹配上限', (v) => v + ' 个'],
};
function reviewCfg() {
  const changes = {}; const rows = [];
  Object.entries(CFG_LABEL).forEach(([k, [label, fmt]]) => {
    if (JSON.stringify(cfg.value[k]) !== JSON.stringify(cfgSaved[k])) { changes[k] = cfg.value[k]; rows.push({ label, before: fmt(cfgSaved[k]), after: fmt(cfg.value[k]) }); }
  });
  if (!rows.length) return MessagePlugin.info('没有修改');
  if (['delay_days', 'history_days', 'signed_url_ttl', 'blur_radius', 'fuzzy_limit'].some((k) => cfg.value[k] == null)) return MessagePlugin.warning('数字项不能为空');
  Object.assign(confirm, { open: true, rows, changes });
}
async function saveCfg() {
  confirm.saving = true;
  try {
    await call('/config/data', { method: 'PUT', json: { changes: confirm.changes } });
    MessagePlugin.success('数据配置已保存'); confirm.open = false; load();
  } catch (e) { MessagePlugin.error(e.message); } finally { confirm.saving = false; }
}
onMounted(load);
</script>
<style scoped>
.grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 16px; }
.stat .label { color: var(--td-text-color-secondary); font-size: 13px; margin-bottom: 6px; }
.stat b { font-size: 26px; font-weight: 600; display: block; line-height: 34px; }
.tabs { background: transparent; }
.tabs :deep(.t-tabs__header) { background: transparent; margin-bottom: 12px; }
.why { padding: 4px 8px; line-height: 2; }
.pending-line { margin: 2px 0 4px; }
.pending-line b { margin-right: 6px; }
.err { color: var(--td-error-color); }
.gap { margin-left: 8px; }
.small { font-size: 12px; }
.up { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 14px 0; border-bottom: 1px solid var(--td-component-stroke); }
.up:last-of-type { border-bottom: 0; }
.right { text-align: right; margin-top: 16px; }
.mt { margin-top: 8px; }
@media (max-width: 1100px) {
  .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 720px) {
  .grid { grid-template-columns: minmax(0, 1fr); }
  .pending-line { line-height: 1.6; }
}
</style>
