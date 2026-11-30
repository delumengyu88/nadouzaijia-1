<template>
  <div class="page">
    <div class="page-head"><h1>员工账号</h1><span class="sub">后台登录账号。客服能处理订单、查用户和在架记录，看不到导出、调豆、改价、员工和日志。</span>
      <span style="flex: 1" /><t-button theme="primary" @click="openCreate">新建账号</t-button></div>
    <div class="card">
      <t-table row-key="id" :data="rows" :columns="columns" :loading="loading" table-layout="fixed" hover :empty="'没有员工账号'">
        <template #username="{ row }"><b>{{ row.username }}</b><t-tag v-if="row.id === me" size="small" variant="light" class="gap">我</t-tag></template>
        <template #role="{ row }"><t-tag :theme="row.role === 'admin' ? 'primary' : 'default'" variant="light" size="small">{{ row.role_text }}</t-tag></template>
        <template #state="{ row }">
          <t-tag v-if="row.disabled" theme="danger" variant="light" size="small">已停用</t-tag>
          <t-tag v-else-if="row.locked_until" theme="warning" variant="light" size="small">已锁定</t-tag>
          <t-tag v-else theme="success" variant="light" size="small">正常</t-tag>
          <span v-if="row.locked_until && !row.disabled" class="sub-line">输错密码过多，{{ time(row.locked_until) }} 自动解锁</span>
        </template>
        <template #last_login_at="{ row }">{{ row.last_login_at ? time(row.last_login_at) : '从未登录' }}</template>
        <template #created_at="{ row }">{{ time(row.created_at) }}</template>
        <template #op="{ row }">
          <div class="ops">
            <t-button size="small" variant="outline" @click="openReset(row)">重置密码</t-button>
            <t-dropdown v-if="more(row).length" :options="more(row)" trigger="click" @click="(it) => act(it.value, row)">
              <t-button size="small" variant="text">更多<template #suffix><chevron-down-icon /></template></t-button>
            </t-dropdown>
          </div>
        </template>
      </t-table>
      <p class="muted small">停用：账号立即退出、不能再登录，记录保留，可随时启用。重置密码后该账号已登录的设备全部退出。所有操作记入日志。</p>
    </div>

    <t-dialog v-model:visible="form.open" :header="form.mode === 'create' ? '新建员工账号' : '重置密码：' + (form.row && form.row.username)" :confirm-btn="{ content: '确定', loading: form.saving }" @confirm="submit" @cancel="form.open = false">
      <t-form label-align="top">
        <template v-if="form.mode === 'create'">
          <t-form-item label="账号" help="字母、数字或中文，不能有空格"><t-input v-model="form.username" :maxlength="64" placeholder="例如 kefu02" /></t-form-item>
          <t-form-item label="角色"><t-radio-group v-model="form.role"><t-radio value="support">客服</t-radio><t-radio value="admin">管理员</t-radio></t-radio-group></t-form-item>
        </template>
        <t-form-item label="密码" help="至少 12 位。可以点「随机生成」，复制后交给本人，首次登录后让本人在右上角改密码">
          <t-input v-model="form.password" :maxlength="128" placeholder="至少 12 位" />
          <t-button variant="text" theme="primary" @click="gen">随机生成</t-button>
          <t-button variant="text" :disabled="!form.password" @click="cpPwd">复制</t-button>
        </t-form-item>
      </t-form>
    </t-dialog>
  </div>
</template>
<script setup>
import { onMounted, reactive, ref } from 'vue';
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next';
import { ChevronDownIcon } from 'tdesign-icons-vue-next';
import { call } from '../api.js';
import { copy, time } from '../format.js';

const rows = ref([]);
const me = ref('');
const loading = ref(false);
const columns = [
  { colKey: 'username', title: '账号', width: 180 },
  { colKey: 'role', title: '角色', width: 100 },
  { colKey: 'state', title: '状态', width: 220 },
  { colKey: 'last_login_at', title: '最近登录', width: 160 },
  { colKey: 'created_at', title: '创建时间', width: 160 },
  { colKey: 'op', title: '操作', width: 170, fixed: 'right' },
];
async function load() {
  loading.value = true;
  try { const r = await call('/staff'); rows.value = r.items; me.value = r.me; } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
function more(row) {
  const list = [];
  if (row.locked_until && !row.disabled) list.push({ content: '解除锁定', value: 'unlock' });
  if (row.id === me.value) return list;
  list.push({ content: row.role === 'admin' ? '改为客服' : '改为管理员', value: 'role' });
  list.push(row.disabled ? { content: '启用', value: 'enable' } : { content: '停用', value: 'disable', theme: 'error' });
  return list;
}
const TEXT = {
  unlock: (r) => [`解除 ${r.username} 的登录锁定？`, '解除后可以立即重新登录。', '已解除锁定'],
  role: (r) => [`把 ${r.username} 改为${r.role === 'admin' ? '客服' : '管理员'}？`, '修改后该账号需要重新登录。', '角色已修改'],
  disable: (r) => [`停用 ${r.username}？`, '该账号会立即退出，不能再登录。记录保留，可随时启用。', '已停用'],
  enable: (r) => [`启用 ${r.username}？`, '启用后可以用原密码登录。', '已启用'],
};
function act(key, row) {
  const [header, body, ok] = TEXT[key](row);
  const d = DialogPlugin.confirm({
    header, body, confirmBtn: { content: '确认', theme: key === 'disable' ? 'danger' : 'primary' }, cancelBtn: '取消',
    onConfirm: async () => {
      try {
        if (key === 'role') await call(`/staff/${row.id}/role`, { method: 'PUT', json: { role: row.role === 'admin' ? 'support' : 'admin' } });
        else await call(`/staff/${row.id}/${key}`, { method: 'POST' });
        MessagePlugin.success(ok); d.destroy(); load();
      } catch (e) { MessagePlugin.error(e.message); }
    },
    onClose: () => d.destroy(),
  });
}
const form = reactive({ open: false, mode: 'create', row: null, username: '', role: 'support', password: '', saving: false });
const openCreate = () => Object.assign(form, { open: true, mode: 'create', row: null, username: '', role: 'support', password: '' });
const openReset = (row) => Object.assign(form, { open: true, mode: 'reset', row, password: '' });
function gen() {
  const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789';
  const buf = new Uint32Array(16); crypto.getRandomValues(buf);
  form.password = Array.from(buf, (n) => chars[n % chars.length]).join('');
}
const cpPwd = () => copy(form.password, () => MessagePlugin.success('密码已复制'));
async function submit() {
  if (form.mode === 'create' && (!form.username.trim() || /\s/.test(form.username.trim()))) return MessagePlugin.warning('账号不能为空，也不能有空格');
  if (form.password.length < 12) return MessagePlugin.warning('密码至少 12 位');
  form.saving = true;
  try {
    if (form.mode === 'create') await call('/staff', { method: 'POST', json: { username: form.username.trim(), password: form.password, role: form.role } });
    else await call(`/staff/${form.row.id}/password`, { method: 'POST', json: { password: form.password } });
    MessagePlugin.success(form.mode === 'create' ? '账号已创建' : '密码已重置，该账号已登录的设备全部退出');
    form.open = false; load();
  } catch (e) { MessagePlugin.error(e.message); } finally { form.saving = false; }
}
onMounted(load);
</script>
<style scoped>
.gap { margin-left: 6px; }
.ops { display: flex; gap: 4px; align-items: center; white-space: nowrap; }
.small { font-size: 12px; }
</style>
