<template>
  <div class="page">
    <div class="page-head">
      <h1>公告管理</h1>
      <span class="sub">小程序首页弹一次。客服只能看。{{ admin ? '' : '当前账号不能修改。' }}</span>
      <span style="flex: 1" />
      <t-button v-if="admin" theme="primary" @click="openNew">新建公告</t-button>
    </div>
    <div class="card">
      <t-table row-key="id" :data="rows" :columns="columns" :loading="loading" table-layout="fixed" hover :empty="'还没有公告'">
        <template #state="{ row }"><t-tag size="small" variant="light">{{ row.state }}</t-tag></template>
        <template #window="{ row }">{{ time(row.starts_at) }} — {{ time(row.ends_at) }}</template>
        <template #seen="{ row }">{{ row.seen_count || 0 }}</template>
        <template #op="{ row }">
          <t-button size="small" variant="text" @click="openEdit(row)">{{ admin ? '编辑' : '查看' }}</t-button>
          <t-button v-if="admin" size="small" variant="text" @click="toggle(row)">{{ row.online ? '下线' : '上线' }}</t-button>
        </template>
      </t-table>
    </div>

    <t-drawer v-model:visible="form.open" :header="form.id ? '编辑公告' : '新建公告'" size="480px" :footer="false">
      <t-form label-align="top">
        <t-form-item label="标题"><t-input v-model="form.title" :disabled="!admin" :maxlength="80" /></t-form-item>
        <t-form-item label="正文"><t-textarea v-model="form.body" :disabled="!admin" :maxlength="200" :autosize="{ minRows: 3, maxRows: 6 }" /></t-form-item>
        <t-form-item label="按钮文案"><t-input v-model="form.button_text" :disabled="!admin" :maxlength="32" /></t-form-item>
        <t-form-item label="链接文案"><t-input v-model="form.jump_label" :disabled="!admin" :maxlength="200" placeholder="例如 了解详情" /></t-form-item>
        <t-form-item label="跳转页面">
          <t-select v-model="form.jump_path" :disabled="!admin" clearable :options="pages" placeholder="不跳转" />
        </t-form-item>
        <t-form-item label="开始"><t-date-picker v-model="form.starts_at" :disabled="!admin" enable-time-picker format="YYYY-MM-DD HH:mm:ss" /></t-form-item>
        <t-form-item label="结束"><t-date-picker v-model="form.ends_at" :disabled="!admin" enable-time-picker format="YYYY-MM-DD HH:mm:ss" /></t-form-item>
        <t-form-item v-if="form.id" label="插画">
          <div v-if="preview" class="preview"><img :src="preview" alt="公告插画"></div>
          <div v-if="admin" class="btns">
            <t-button variant="outline" :loading="uploading" @click="fileEl.click()">上传 PNG / JPG</t-button>
            <t-button variant="outline" theme="danger" :disabled="!form.image_preview" @click="clearImage">清除</t-button>
          </div>
          <p class="muted small">不超过 1MB。不显示存储位置。</p>
          <input ref="fileEl" type="file" accept="image/png,image/jpeg" style="display: none" @change="upload">
        </t-form-item>
        <div v-if="admin" class="btns">
          <t-button theme="primary" :loading="saving" @click="save">保存</t-button>
        </div>
      </t-form>
    </t-drawer>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { V3, call, isAdmin } from '../api.js';
import { time } from '../format.js';
import { C } from '../components/table.js';

const admin = computed(() => isAdmin());
const rows = ref([]);
const loading = ref(false);
const saving = ref(false);
const uploading = ref(false);
const preview = ref('');
const fileEl = ref(null);
const pages = [
  { value: '/pages/home/index', label: '检索' },
  { value: '/pages/searches/index', label: '线索' },
  { value: '/pages/orders/index', label: '订单' },
  { value: '/pages/shop/index', label: '灵石' },
  { value: '/pages/me/index', label: '我的' },
  { value: '/pages/member/index', label: '会员' },
  { value: '/pages/service/index', label: '客服' },
  { value: '/pages/legal/index', label: '协议列表' },
];
const columns = [
  C.text('title', '标题', 180),
  C.tag('state', '状态', 120),
  C.plain('window', '有效期', 280),
  C.plain('seen', '已看人数', 100),
  C.plain('op', '操作', 140),
];
const form = reactive({
  open: false, id: '', title: '', body: '', button_text: '知道了', jump_label: '',
  jump_path: '', starts_at: '', ends_at: '', image_preview: false,
});

function blank() {
  const start = new Date();
  const end = new Date(start.getTime() + 7 * 86400000);
  Object.assign(form, {
    open: true, id: '', title: '', body: '', button_text: '知道了', jump_label: '',
    jump_path: '', starts_at: start, ends_at: end, image_preview: false,
  });
  preview.value = '';
}
function openNew() { blank(); }
function openEdit(row) {
  Object.assign(form, {
    open: true, id: row.id, title: row.title, body: row.body, button_text: row.button_text,
    jump_label: row.jump_label || '', jump_path: row.jump_path || '',
    starts_at: row.starts_at, ends_at: row.ends_at, image_preview: !!row.image_preview,
  });
  loadPreview();
}
async function load() {
  loading.value = true;
  try { rows.value = await call('/announcements'); }
  catch (e) { MessagePlugin.error(e.message); }
  finally { loading.value = false; }
}
function stamp(value) {
  const date = value instanceof Date ? value : new Date(value);
  return date.toISOString();
}
async function save() {
  if (!form.title.trim() || !form.body.trim() || !form.button_text.trim()) {
    MessagePlugin.warning('标题、正文和按钮都要填');
    return;
  }
  saving.value = true;
  try {
    await call('/api/v1/admin/content/announcements', {
      method: 'POST',
      json: {
        id: form.id || null,
        title: form.title.trim(),
        body: form.body.trim(),
        button_text: form.button_text.trim(),
        jump_label: form.jump_label.trim() || null,
        jump_path: form.jump_path || null,
        starts_at: stamp(form.starts_at),
        ends_at: stamp(form.ends_at),
        frequency: 'once',
        online: true,
      },
    });
    MessagePlugin.success('已保存');
    form.open = false;
    load();
  } catch (e) { MessagePlugin.error(e.message); }
  finally { saving.value = false; }
}
async function toggle(row) {
  try {
    await call(`/api/v1/admin/content/announcements/${row.id}/online`, { method: 'POST', json: { online: !row.online } });
    MessagePlugin.success(row.online ? '已下线' : '已上线');
    load();
  } catch (e) { MessagePlugin.error(e.message); }
}
async function loadPreview() {
  if (preview.value) URL.revokeObjectURL(preview.value);
  preview.value = '';
  if (!form.id || !form.image_preview) return;
  try {
    const res = await fetch(`${V3}/announcements/${form.id}/image-preview`, { credentials: 'same-origin' });
    if (res.ok) preview.value = URL.createObjectURL(await res.blob());
  } catch { /* 预览失败就空着 */ }
}
async function upload() {
  const file = fileEl.value.files[0];
  fileEl.value.value = '';
  if (!file || !form.id) return;
  if (file.size > 1024 * 1024) return MessagePlugin.warning('图片不能超过 1MB');
  uploading.value = true;
  try {
    await call(`/announcements/${form.id}/image`, {
      method: 'POST', body: file, headers: { 'Content-Type': file.type || 'application/octet-stream' },
    });
    form.image_preview = true;
    MessagePlugin.success('插画已上传');
    loadPreview();
    load();
  } catch (e) { MessagePlugin.error(e.message); }
  finally { uploading.value = false; }
}
async function clearImage() {
  try {
    await call(`/announcements/${form.id}/image`, { method: 'DELETE' });
    form.image_preview = false;
    if (preview.value) URL.revokeObjectURL(preview.value);
    preview.value = '';
    MessagePlugin.success('已清除插画');
    load();
  } catch (e) { MessagePlugin.error(e.message); }
}
onMounted(load);
</script>

<style scoped>
.preview img { width: 150px; height: auto; display: block; margin-bottom: 8px; }
.btns { display: flex; gap: 8px; margin-top: 8px; }
.muted { color: var(--td-text-color-secondary); }
.small { font-size: 12px; }
</style>
