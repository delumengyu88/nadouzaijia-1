<template>
  <div class="page">
    <div class="page-head"><h1>邀请奖励</h1><span class="sub">好友通过分享卡片首次登录后绑定邀请人；好友第一次购买灵石或灵石套餐时，邀请人得灵石（赠送，不可退）。获取来源、委托取证不触发。{{ admin ? '' : '客服账号只能查看。' }}</span></div>
    <t-tabs v-model="tab" class="tabs">
      <t-tab-panel value="settings" label="奖励设置" />
      <t-tab-panel value="records" label="邀请记录" />
    </t-tabs>

    <div v-if="tab === 'settings' && s" class="layout">
      <div class="left">
        <div class="card">
          <h2>奖励规则</h2>
          <div class="field"><div class="label">活动开关<span class="hint">关闭后新的首充不再奖励；已发放的不受影响</span></div><div class="ctl"><t-switch v-model="s.enabled" :disabled="!admin" /></div></div>
          <div class="field"><div class="label">奖励方式<span class="hint">固定：每位好友首充送固定个数。比例：按好友首次实付折成灵石数的百分比，四舍五入，至少 1 个</span></div>
            <div class="ctl"><t-radio-group v-model="s.reward_mode" :disabled="!admin"><t-radio value="fixed">固定个数</t-radio><t-radio value="percent">按比例</t-radio></t-radio-group></div></div>
          <div class="field"><div class="label">{{ s.reward_mode === 'percent' ? '奖励比例' : '奖励灵石数' }}<span class="hint">{{ s.reward_mode === 'percent' ? '1–100，按实付 ÷ 灵石单价折算，例如 10 表示送 10%' : '1–10000 个灵石' }}</span></div>
            <div class="ctl"><t-input-number v-model="s.reward_value" :disabled="!admin" :min="1" :max="s.reward_mode === 'percent' ? 100 : 10000" :decimal-places="0" theme="column" style="width: 140px" /><span class="unit">{{ s.reward_mode === 'percent' ? '%' : '个灵石' }}</span></div></div>
          <div class="field"><div class="label">最低首次实付<span class="hint">好友第一笔充值实付低于这个金额不送；0 表示不限</span></div>
            <div class="ctl"><t-input-number v-model="minYuan" :disabled="!admin" :min="0" :decimal-places="2" theme="column" style="width: 140px" /><span class="unit">元</span></div></div>
        </div>
        <div class="card">
          <h2>转发卡片</h2>
          <div class="field"><div class="label">转发标题<span class="hint">好友在微信里看到的标题，最多 32 字；不能含「返现」「分销」等词</span></div><div class="ctl"><t-input v-model="s.share_title" :disabled="!admin" style="width: 320px" :maxlength="32" /></div></div>
          <div class="cardrow">
            <div class="thumb"><img v-if="cardUrl" :src="cardUrl" alt="转发卡片封面"><span v-else class="muted">{{ s.share_image_key ? '预览加载失败' : '使用小程序内置封面' }}</span></div>
            <div>
              <div v-if="admin" class="btns">
                <t-button variant="outline" :loading="uploading" @click="fileEl.click()">上传封面</t-button>
                <t-button variant="outline" theme="danger" :disabled="!s.share_image_key" @click="clearCard">不再使用</t-button>
              </div>
              <p class="muted small">PNG / JPG，不超过 1MB，宽度至少 400 像素，建议 5:4（例如 1000×800），否则转发时会被裁切。</p>
              <div class="field nob"><div class="label">或填外部图片地址<span class="hint">没有上传封面时使用，需 https:// 开头</span></div><div class="ctl"><t-input v-model="s.share_image_url" :disabled="!admin" style="width: 280px" placeholder="https://…" /></div></div>
            </div>
          </div>
          <input ref="fileEl" type="file" accept="image/png,image/jpeg" style="display: none" @change="uploadCard">
        </div>
        <div class="card">
          <h2>最近修改</h2>
          <div v-for="(h, i) in history.slice(0, 5)" :key="i" class="hrow">{{ time(h.created_at) }} · {{ h.created_by }}</div>
          <p v-if="!history.length" class="muted">没有修改记录</p>
        </div>
      </div>
      <div class="phone">
        <div class="ph-title">好友收到的卡片预览</div>
        <div class="share">
          <div class="share-t">{{ s.share_title || '（未填写标题）' }}</div>
          <div class="share-img"><img v-if="cardUrl || externalOk" :src="cardUrl || s.share_image_url" alt=""><span v-else class="muted">内置封面</span></div>
          <div class="share-f">飞刀帮</div>
        </div>
        <p class="muted small">例：好友首次充值 ¥99（1 个灵石）{{ example }}。</p>
      </div>
    </div>

    <div v-if="tab === 'settings' && admin && s" class="savebar"><span class="count">{{ changed.length ? `改了 ${changed.length} 项：${changed.join('、')}` : '没有修改' }}</span>
      <t-button variant="outline" :disabled="!changed.length" @click="init(saved)">放弃修改</t-button>
      <t-button theme="primary" :disabled="!changed.length" :loading="saving" @click="save">保存</t-button></div>

    <div v-if="tab === 'records'" class="card">
      <div class="summary" v-if="summary">已绑定 <b>{{ summary.relations }}</b> 人 · 已奖励 <b>{{ summary.rewarded }}</b> 人 · 累计发放 <b>{{ summary.gems }}</b> 灵石</div>
      <div class="filters">
        <t-input v-model="q" clearable placeholder="邀请人或被邀请人的 SENH ID" style="width: 280px" @enter="search" />
        <t-select v-model="status" clearable placeholder="全部状态" :options="STATUS_OPTS" style="width: 150px" @change="search" />
        <t-button theme="primary" @click="search">查询</t-button>
      </div>
      <t-table row-key="id" :data="rows" :columns="columns" :loading="loading" table-layout="fixed" hover :empty="'还没有邀请记录'">
        <template #inviter="{ row }"><cell-text :text="row.inviter_name || '微信用户'" /><span class="sub-line mono">{{ row.inviter_uid || '—' }}</span></template>
        <template #invitee="{ row }"><cell-text :text="row.invitee_name || '微信用户'" /><span class="sub-line mono">{{ row.invitee_uid || '—' }}</span></template>
        <template #order="{ row }"><template v-if="row.order_no"><span class="mono">{{ shortNo(row.order_no) }}</span><span class="sub-line">{{ row.order_kind_text }}</span></template><span v-else class="muted">—</span></template>
        <template #paid_fen="{ row }">{{ row.paid_fen == null ? '—' : yuan(row.paid_fen) }}</template>
        <template #reward_gems="{ row }">{{ row.reward_gems == null ? '—' : row.reward_gems }}</template>
        <template #status="{ row }"><t-tag :theme="LOOK[row.status]" variant="light" size="small">{{ row.status_text }}</t-tag><span v-if="row.reason" class="sub-line">{{ row.reason }}</span></template>
        <template #bound_at="{ row }">{{ time(row.bound_at) }}</template>
        <template #rewarded_at="{ row }">{{ time(row.rewarded_at) }}</template>
      </t-table>
      <t-pagination v-model:current="page" v-model:page-size="size" :total="total" :page-size-options="[20, 50, 100]" class="pager" @change="loadRecords" />
    </div>
  </div>
</template>
<script setup>
import { computed, onMounted, ref, watch } from 'vue';
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next';
import { V3, call, isAdmin, qs } from '../api.js';
import { shortNo, time, yuan } from '../format.js';
import { C } from '../components/table.js';

const admin = computed(() => isAdmin());
const tab = ref('settings');
const s = ref(null);
let saved = null;
const history = ref([]);
const cardUrl = ref('');
const uploading = ref(false);
const saving = ref(false);
const fileEl = ref(null);
const LABEL = { enabled: '活动开关', reward_mode: '奖励方式', reward_value: '奖励数值', min_paid_fen: '最低首次实付', share_title: '转发标题', share_image_url: '外部图片地址' };
const norm = (v) => (typeof v === 'string' ? v.trim() : v);
const changed = computed(() => (s.value && saved ? Object.keys(LABEL).filter((k) => norm(s.value[k]) !== norm(saved[k])).map((k) => LABEL[k]) : []));
const minYuan = computed({
  get: () => (s.value ? s.value.min_paid_fen / 100 : 0),
  set: (v) => { s.value.min_paid_fen = Math.round((Number(v) || 0) * 100); },
});
const externalOk = computed(() => /^https:\/\//.test((s.value && s.value.share_image_url) || ''));
const example = computed(() => {
  if (!s.value) return '';
  const n = s.value.reward_mode === 'fixed' ? s.value.reward_value : Math.max(1, Math.round((s.value.reward_value || 0) / 100));
  return `，邀请人得 ${n} 个灵石`;
});
function init(v) { s.value = JSON.parse(JSON.stringify(v)); }
async function load() {
  try {
    const r = await call('/config/invite');
    saved = r.value; history.value = r.history || []; init(saved);
    loadCard();
  } catch (e) { MessagePlugin.error(e.message); }
}
async function loadCard() {
  if (cardUrl.value) URL.revokeObjectURL(cardUrl.value);
  cardUrl.value = '';
  if (!saved.share_image_key) return;
  try {
    const res = await fetch(V3 + '/invite/card-preview', { credentials: 'same-origin' });
    if (res.ok) cardUrl.value = URL.createObjectURL(await res.blob());
  } catch { /* shown as 预览加载失败 */ }
}
async function save() {
  if (!s.value.share_title.trim()) return MessagePlugin.warning('请填写转发标题');
  if (s.value.share_image_url && !/^https:\/\//.test(s.value.share_image_url.trim())) return MessagePlugin.warning('外部图片地址需以 https:// 开头');
  const changes = {};
  Object.keys(LABEL).forEach((k) => { if (norm(s.value[k]) !== norm(saved[k])) changes[k] = norm(s.value[k]); });
  saving.value = true;
  try { await call('/config/invite', { method: 'PUT', json: { changes } }); MessagePlugin.success('已保存，小程序邀请页立即生效'); load(); }
  catch (e) { MessagePlugin.error(e.message); } finally { saving.value = false; }
}
async function uploadCard() {
  const file = fileEl.value.files[0]; fileEl.value.value = '';
  if (!file) return;
  if (file.size > 1024 * 1024) return MessagePlugin.warning('图片不能超过 1MB');
  uploading.value = true;
  try {
    const r = await call('/invite/card', { method: 'POST', body: file, headers: { 'Content-Type': file.type || 'application/octet-stream' } });
    if (r.hint) MessagePlugin.warning(r.hint); else MessagePlugin.success('封面已上传');
    load();
  } catch (e) { MessagePlugin.error(e.message); } finally { uploading.value = false; }
}
function clearCard() {
  const d = DialogPlugin.confirm({
    header: '不再使用上传的封面？', body: '转发卡片将改用外部图片地址，没有就用小程序内置封面。图片本身保留。', confirmBtn: { content: '确认', theme: 'danger' }, cancelBtn: '取消',
    onConfirm: async () => { try { await call('/invite/card', { method: 'DELETE' }); MessagePlugin.success('已停用'); d.destroy(); load(); } catch (e) { MessagePlugin.error(e.message); } },
    onClose: () => d.destroy(),
  });
}

// 邀请记录
const LOOK = { pending: 'warning', granted: 'success', skipped: 'default', order_refunded: 'danger' };
const STATUS_OPTS = [
  { value: 'pending', label: '待首充' },
  { value: 'granted', label: '已发放' },
  { value: 'skipped', label: '未达门槛' },
  { value: 'order_refunded', label: '订单已退款' },
];
const columns = [
  C.text('inviter', '邀请人', 170),
  C.text('invitee', '被邀请人', 170),
  C.text('order', '首充订单', 160),
  C.money('paid_fen', '首次实付'),
  C.num('reward_gems', '奖励灵石'),
  C.status('status', '状态', 130),
  C.time('bound_at', '绑定时间'),
  C.time('rewarded_at', '发放时间'),
];
const rows = ref([]);
const loading = ref(false);
const q = ref('');
const status = ref('');
const page = ref(1);
const size = ref(20);
const total = ref(0);
const summary = ref(null);
function search() { page.value = 1; loadRecords(); }
async function loadRecords() {
  loading.value = true;
  try {
    const r = await call('/invite/records?' + qs({ limit: size.value, offset: (page.value - 1) * size.value, status: status.value || undefined, q: q.value.trim() || undefined }));
    rows.value = r.items; total.value = r.total; summary.value = r.summary;
  } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
watch(tab, (v) => { if (v === 'records') loadRecords(); });
onMounted(load);
</script>
<style scoped>
.tabs { margin-bottom: 12px; }
.layout { display: flex; gap: 16px; align-items: flex-start; padding-bottom: 56px; }
.left { flex: 1; min-width: 0; }
.cardrow { display: flex; gap: 20px; padding-top: 8px; }
.thumb { width: 200px; height: 160px; border-radius: 8px; background: var(--td-bg-color-page); display: flex; align-items: center; justify-content: center; overflow: hidden; flex: none; }
.thumb img { width: 100%; height: 100%; object-fit: cover; }
.btns { display: flex; gap: 8px; }
.small { font-size: 12px; font-weight: 400; }
.nob { border-bottom: 0; }
.hrow { padding: 6px 0; color: var(--td-text-color-secondary); }
.phone { width: 300px; flex: none; position: sticky; top: 72px; }
.ph-title { color: var(--td-text-color-secondary); margin-bottom: 8px; }
.share { background: #fff; border-radius: 10px; padding: 12px; box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08); }
.share-t { font-size: 14px; line-height: 20px; margin-bottom: 8px; word-break: break-all; }
.share-img { width: 100%; aspect-ratio: 5 / 4; background: var(--td-bg-color-page); border-radius: 6px; overflow: hidden; display: flex; align-items: center; justify-content: center; }
.share-img img { width: 100%; height: 100%; object-fit: cover; }
.share-f { margin-top: 8px; font-size: 12px; color: var(--td-text-color-placeholder); }
.summary { margin-bottom: 12px; color: var(--td-text-color-secondary); }
.mono { font-family: ui-monospace, Menlo, monospace; }
</style>
