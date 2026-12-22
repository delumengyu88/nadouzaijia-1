<template>
  <div class="page">
    <div class="page-head"><h1>协议管理</h1><span class="sub">小程序里的《飞刀帮用户服务协议》《隐私处理规则》《灵石说明》《跑腿说明》。上传 Word / 文本文件，预览确认后发布，小程序立即显示最新版本；每次发布保留历史，可一键回滚。{{ admin ? '' : '客服账号只能查看。' }}</span></div>
    <t-tabs v-model="slug" class="tabs" @change="pick">
      <t-tab-panel v-for="a in list" :key="a.slug" :value="a.slug" :label="a.title" />
    </t-tabs>
    <div v-if="current" class="layout">
      <div class="left">
        <div class="card">
          <div class="head2">
            <h2>当前生效：v{{ current.version }} <span class="muted small">更新于 {{ time(current.updated_at) }}</span></h2>
            <div v-if="admin" class="btns">
              <t-button variant="outline" :loading="parsing" @click="fileEl.click()">上传 .docx / .txt / .md</t-button>
              <t-button variant="outline" :disabled="draft !== null" @click="startEdit">在线编辑</t-button>
            </div>
          </div>
          <input ref="fileEl" type="file" accept=".docx,.txt,.md,.markdown" style="display: none" @change="onFile">
          <p class="muted small">上传只做预览，不会马上生效；确认无误后点「确认发布」。段落格式：以「第 X 条」开头的行、或 Word 的标题样式，会作为章节标题。</p>
          <div v-if="draft" class="draft">
            <div class="draft-bar">
              <b>{{ draftSource === 'upload' ? '上传预览' : '在线编辑' }}</b><span class="muted small">{{ draftNote }}</span>
            </div>
            <div class="field"><div class="label">标题</div><div class="ctl"><t-input v-model="draft.title" style="width: 320px" :maxlength="100" /></div></div>
            <t-textarea v-model="draft.body" :autosize="{ minRows: 14, maxRows: 30 }" placeholder="正文：「## 」开头的行是章节标题，段落之间空一行" />
            <div class="field"><div class="label">备注<span class="hint">写进版本历史，选填</span></div><div class="ctl"><t-input v-model="draft.note" style="width: 320px" :maxlength="200" placeholder="例如：按月月 12-13 口径修订" /></div></div>
            <div class="btns end">
              <t-button variant="outline" @click="draft = null">放弃</t-button>
              <t-button theme="primary" :loading="publishing" :disabled="!draftChanged" @click="publish">确认发布</t-button>
            </div>
          </div>
          <div v-else class="doc">
            <div v-for="(sec, i) in current.sections" :key="i" class="sec">
              <h3>{{ sec.h }}</h3>
              <p v-for="(p, j) in sec.ps" :key="j">{{ p }}</p>
            </div>
          </div>
        </div>
        <div class="card">
          <h2>版本历史</h2>
          <t-table row-key="version" :data="versions" :columns="columns" table-layout="fixed" hover size="small">
            <template #version="{ row }"><b>v{{ row.version }}</b> <t-tag v-if="row.is_active" theme="success" variant="light" size="small">生效中</t-tag></template>
            <template #source="{ row }">{{ SOURCE[row.source] || row.source }}</template>
            <template #created_at="{ row }">{{ time(row.created_at) }}</template>
            <template #note="{ row }"><cell-text :text="row.note || '—'" /></template>
            <template #op="{ row }">
              <t-button size="small" variant="text" theme="primary" @click="view(row.version)">查看</t-button>
              <t-button v-if="admin && !row.is_active" size="small" variant="text" theme="warning" @click="rollback(row.version)">回滚到此版本</t-button>
            </template>
          </t-table>
        </div>
      </div>
    </div>
    <t-dialog v-model:visible="viewer" :header="`${current ? current.title : ''} · v${viewing ? viewing.version : ''}`" width="720px" :footer="false">
      <div v-if="viewing" class="doc scroll">
        <div v-for="(sec, i) in viewing.sections" :key="i" class="sec"><h3>{{ sec.h }}</h3><p v-for="(p, j) in sec.ps" :key="j">{{ p }}</p></div>
      </div>
    </t-dialog>
  </div>
</template>
<script setup>
import { computed, onMounted, ref } from 'vue';
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next';
import { call, isAdmin, qs } from '../api.js';
import { time } from '../format.js';
import { C } from '../components/table.js';

const admin = computed(() => isAdmin());
const SOURCE = { seed: '4.0.10 定稿', upload: '上传文件', edit: '在线编辑', rollback: '回滚' };
const list = ref([]);
const slug = ref('service');
const current = ref(null);
const versions = ref([]);
const fileEl = ref(null);
const parsing = ref(false);
const publishing = ref(false);
const draft = ref(null);
const draftSource = ref('edit');
const draftNote = ref('');
const viewer = ref(false);
const viewing = ref(null);
const columns = [
  C.num('version', '版本', { width: 150 }),
  C.text('source', '来源', 110),
  C.time('created_at', '发布时间'),
  C.text('created_by', '发布人', 110),
  C.text('note', '备注', 220),
  C.num('chars', '字数', { width: 80 }),
  { colKey: 'op', title: '操作', width: 190, fixed: 'right' },
];
const draftChanged = computed(() => !!draft.value && !!current.value && (draft.value.body.trim() !== current.value.body.trim() || draft.value.title.trim() !== current.value.title));

async function loadList() {
  const r = await call('/agreements');
  list.value = r.items;
}
async function loadCurrent() {
  draft.value = null;
  const r = await call('/agreements/' + slug.value + '/versions');
  versions.value = r.items;
  const active = r.items.find((v) => v.is_active) || r.items[0];
  current.value = active ? await call(`/agreements/${slug.value}/versions/${active.version}`) : null;
}
async function init() {
  try { await loadList(); await loadCurrent(); } catch (e) { MessagePlugin.error(e.message); }
}
function pick() { loadCurrent().catch((e) => MessagePlugin.error(e.message)); }
function startEdit() {
  draftSource.value = 'edit'; draftNote.value = '直接修改下面的正文';
  draft.value = { title: current.value.title, body: current.value.body, note: '' };
}
async function onFile() {
  const file = fileEl.value.files[0]; fileEl.value.value = '';
  if (!file) return;
  if (file.size > 5 * 1024 * 1024) return MessagePlugin.warning('文件不能超过 5MB');
  parsing.value = true;
  try {
    const r = await call('/agreements/parse?' + qs({ filename: file.name }), { method: 'POST', body: file, headers: { 'Content-Type': 'application/octet-stream' } });
    draftSource.value = 'upload';
    draftNote.value = `已解析 ${file.name}：${r.sections.length} 个章节。可以直接改正文，确认后发布`;
    draft.value = { title: r.title || current.value.title, body: r.body, note: '上传 ' + file.name };
  } catch (e) { MessagePlugin.error(e.message); } finally { parsing.value = false; }
}
function publish() {
  const d = DialogPlugin.confirm({
    header: '确认发布？',
    body: `发布后小程序里的《${draft.value.title}》立即换成新内容，旧版本保留在历史里，可随时回滚。`,
    confirmBtn: '确认发布', cancelBtn: '取消',
    onConfirm: async () => {
      publishing.value = true;
      try {
        const r = await call(`/agreements/${slug.value}/publish`, { method: 'POST', json: { title: draft.value.title.trim(), body: draft.value.body, note: draft.value.note, source: draftSource.value } });
        MessagePlugin.success(`已发布 v${r.version}`); d.destroy(); await init();
      } catch (e) { MessagePlugin.error(e.message); } finally { publishing.value = false; }
    },
    onClose: () => d.destroy(),
  });
}
async function view(version) {
  try { viewing.value = await call(`/agreements/${slug.value}/versions/${version}`); viewer.value = true; } catch (e) { MessagePlugin.error(e.message); }
}
function rollback(version) {
  const d = DialogPlugin.confirm({
    header: `回滚到 v${version}？`,
    body: `会以 v${version} 的内容发布一个新版本，小程序立即显示；当前版本保留在历史里。`,
    confirmBtn: { content: '确认回滚', theme: 'warning' }, cancelBtn: '取消',
    onConfirm: async () => {
      try { const r = await call(`/agreements/${slug.value}/rollback`, { method: 'POST', json: { version } }); MessagePlugin.success(`已回滚，新版本 v${r.version}`); d.destroy(); await init(); }
      catch (e) { MessagePlugin.error(e.message); }
    },
    onClose: () => d.destroy(),
  });
}
onMounted(init);
</script>
<style scoped>
.tabs { margin-bottom: 12px; }
.layout { display: flex; gap: 16px; }
.left { flex: 1; min-width: 0; }
.head2 { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.btns { display: flex; gap: 8px; }
.btns.end { justify-content: flex-end; margin-top: 12px; }
.small { font-size: 12px; font-weight: 400; }
.draft { margin-top: 12px; }
.draft-bar { display: flex; gap: 12px; align-items: baseline; margin-bottom: 8px; }
.doc { margin-top: 12px; line-height: 1.8; color: var(--td-text-color-primary); }
.doc.scroll { max-height: 60vh; overflow: auto; }
.sec h3 { font-size: 15px; margin: 16px 0 6px; }
.sec p { margin: 4px 0; white-space: pre-wrap; }
</style>
