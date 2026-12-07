<template>
  <div class="page">
    <div class="page-head"><h1>客服设置</h1><span class="sub">小程序「客服」页显示的内容。保存后立即生效，每次保存都记入日志。{{ admin ? '' : '客服账号只能查看。' }}</span></div>
    <div v-if="s" class="layout">
      <div class="left">
        <div class="card">
          <h2>联系方式</h2>
          <div class="field"><div class="label">微信客服按钮<span class="hint">在客服页显示「联系微信客服」按钮</span></div><div class="ctl"><t-switch v-model="s.wechat_kf_enabled" :disabled="!admin" /></div></div>
          <div class="field"><div class="label">企业微信 corpId<span class="hint">留空则用小程序自带客服</span></div><div class="ctl"><t-input v-model="s.wechat_kf_corp_id" :disabled="!admin" style="width: 320px" placeholder="留空：小程序自带客服" /></div></div>
          <div class="field"><div class="label">企业微信客服链接<span class="hint">和 corpId 一起填，以 https:// 开头</span></div><div class="ctl"><t-input v-model="s.wechat_kf_url" :disabled="!admin" style="width: 320px" placeholder="https://work.weixin.qq.com/kfid/…" /></div></div>
          <div class="field"><div class="label">工作时间</div><div class="ctl"><t-input v-model="s.work_hours" :disabled="!admin" style="width: 320px" :maxlength="100" /></div></div>
          <div class="field"><div class="label">回复说明</div><div class="ctl"><t-input v-model="s.reply_note" :disabled="!admin" style="width: 320px" :maxlength="200" /></div></div>
        </div>
        <div class="card">
          <h2>企业微信二维码</h2>
          <div class="qrrow">
            <div class="qr"><img v-if="qrUrl" :src="qrUrl" alt="企业微信二维码"><span v-else class="muted">{{ s.wecom_qr_key ? '预览加载失败' : '未上传' }}</span></div>
            <div>
              <div v-if="admin" class="btns">
                <t-button variant="outline" :loading="uploading" @click="fileEl.click()">上传图片</t-button>
                <t-button variant="outline" theme="danger" :disabled="!s.wecom_qr_key" @click="clearQr">不再显示</t-button>
              </div>
              <p class="muted small">PNG / JPG，不超过 2MB。图片私有存储，小程序拿到的是限时链接。</p>
              <div class="field nob"><div class="label">二维码说明</div><div class="ctl"><t-input v-model="s.wecom_qr_note" :disabled="!admin" style="width: 260px" :maxlength="100" /></div></div>
            </div>
          </div>
          <input ref="fileEl" type="file" accept="image/png,image/jpeg" style="display: none" @change="uploadQr">
        </div>
        <div class="card">
          <h2>常见问题 <span class="muted small">最多 20 条；问题不超过 100 字，回答不超过 500 字</span></h2>
          <div v-for="(f, i) in s.faq" :key="i" class="faq">
            <div class="faq-no">{{ i + 1 }}</div>
            <div class="faq-body">
              <t-input v-model="f.q" :disabled="!admin" placeholder="问题" :maxlength="100" />
              <t-textarea v-model="f.a" :disabled="!admin" placeholder="回答" :maxlength="500" :autosize="{ minRows: 2, maxRows: 5 }" class="mt4" />
            </div>
            <div v-if="admin" class="faq-ops">
              <t-button size="small" variant="text" :disabled="i === 0" @click="move(i, -1)">上移</t-button>
              <t-button size="small" variant="text" :disabled="i === s.faq.length - 1" @click="move(i, 1)">下移</t-button>
              <t-button size="small" variant="text" theme="danger" @click="s.faq.splice(i, 1)">删除</t-button>
            </div>
          </div>
          <t-button v-if="admin" variant="dashed" :disabled="s.faq.length >= 20" @click="s.faq.push({ q: '', a: '' })">+ 新增一条</t-button>
          <t-button v-if="admin" variant="outline" class="gap" @click="restoreFaq">恢复新默认常见问题</t-button>
          <p v-if="!s.faq.length" class="muted">还没有常见问题</p>
        </div>
        <div class="card">
          <h2>最近修改</h2>
          <div v-for="(h, i) in history.slice(0, 5)" :key="i" class="hrow">{{ time(h.created_at) }} · {{ h.created_by }}</div>
          <p v-if="!history.length" class="muted">没有修改记录</p>
        </div>
      </div>
      <div class="phone">
        <div class="ph-title">小程序预览</div>
        <div class="ph">
          <div class="ph-head">客服</div>
          <div v-if="s.wechat_kf_enabled" class="ph-btn">联系微信客服</div>
          <div v-if="qrUrl" class="ph-qr"><img :src="qrUrl" alt=""><span>{{ s.wecom_qr_note }}</span></div>
          <div class="ph-line">工作时间：{{ s.work_hours || '—' }}</div>
          <div class="ph-line muted">{{ s.reply_note }}</div>
          <div class="ph-sec">常见问题</div>
          <div v-for="(f, i) in s.faq.filter((x) => x.q.trim())" :key="i" class="ph-faq"><b>{{ f.q }}</b><span>{{ f.a }}</span></div>
        </div>
      </div>
    </div>
    <div v-if="admin && s" class="savebar"><span class="count">{{ changed.length ? `改了 ${changed.length} 项：${changed.join('、')}` : '没有修改' }}</span>
      <t-button variant="outline" :disabled="!changed.length" @click="init(saved)">放弃修改</t-button>
      <t-button theme="primary" :disabled="!changed.length" :loading="saving" @click="save">保存</t-button></div>
  </div>
</template>
<script setup>
import { computed, onMounted, ref } from 'vue';
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next';
import { V3, call, isAdmin } from '../api.js';
import { time } from '../format.js';

const admin = computed(() => isAdmin());
const s = ref(null);
let saved = null;
const history = ref([]);
const qrUrl = ref('');
const uploading = ref(false);
const saving = ref(false);
const fileEl = ref(null);
const LABEL = { wechat_kf_enabled: '微信客服按钮', wechat_kf_corp_id: '企业微信 corpId', wechat_kf_url: '企业微信客服链接', wecom_qr_note: '二维码说明', work_hours: '工作时间', reply_note: '回复说明', faq: '常见问题' };
const norm = (v) => (typeof v === 'string' ? v.trim() : v);
const cleanFaq = (list) => (list || []).map((x) => ({ q: x.q.trim(), a: x.a.trim() }));
const changed = computed(() => {
  if (!s.value || !saved) return [];
  return Object.keys(LABEL).filter((k) => (k === 'faq' ? JSON.stringify(cleanFaq(s.value.faq)) !== JSON.stringify(cleanFaq(saved.faq)) : norm(s.value[k]) !== norm(saved[k]))).map((k) => LABEL[k]);
});
function init(v) { s.value = JSON.parse(JSON.stringify(v)); s.value.faq = s.value.faq || []; }
async function load() {
  try {
    const r = await call('/config/support');
    saved = r.value; history.value = r.history || []; init(saved);
    loadQr();
  } catch (e) { MessagePlugin.error(e.message); }
}
async function loadQr() {
  if (qrUrl.value) URL.revokeObjectURL(qrUrl.value);
  qrUrl.value = '';
  if (!saved.wecom_qr_key) return;
  try {
    const res = await fetch(V3 + '/support/qr-preview', { credentials: 'same-origin' });
    if (res.ok) qrUrl.value = URL.createObjectURL(await res.blob());
  } catch { /* shown as 预览加载失败 */ }
}
function move(i, d) { const a = s.value.faq; [a[i], a[i + d]] = [a[i + d], a[i]]; }
async function save() {
  const faq = cleanFaq(s.value.faq);
  if (faq.some((x) => !x.q)) return MessagePlugin.warning('有常见问题没写问题，请补上或删除');
  if (s.value.wechat_kf_url && !/^https:\/\//.test(s.value.wechat_kf_url.trim())) return MessagePlugin.warning('企业微信客服链接需以 https:// 开头');
  const changes = {};
  Object.keys(LABEL).forEach((k) => {
    if (k === 'faq') { if (JSON.stringify(faq) !== JSON.stringify(cleanFaq(saved.faq))) changes.faq = faq; }
    else if (norm(s.value[k]) !== norm(saved[k])) changes[k] = norm(s.value[k]);
  });
  saving.value = true;
  try { await call('/config/support', { method: 'PUT', json: { changes } }); MessagePlugin.success('已保存，小程序客服页立即生效'); load(); }
  catch (e) { MessagePlugin.error(e.message); } finally { saving.value = false; }
}
async function uploadQr() {
  const file = fileEl.value.files[0]; fileEl.value.value = '';
  if (!file) return;
  if (file.size > 2 * 1024 * 1024) return MessagePlugin.warning('图片不能超过 2MB');
  uploading.value = true;
  try { await call('/support/qr', { method: 'POST', body: file, headers: { 'Content-Type': file.type || 'application/octet-stream' } }); MessagePlugin.success('二维码已上传'); load(); }
  catch (e) { MessagePlugin.error(e.message); } finally { uploading.value = false; }
}
async function restoreFaq() {
  const d = DialogPlugin.confirm({
    header: '恢复新默认常见问题？',
    body: '会用当前版本的默认问答盖住已保存的常见问题。联系方式不变。',
    confirmBtn: '恢复',
    cancelBtn: '取消',
    onConfirm: async () => {
      try { await call('/support/restore-faq', { method: 'POST' }); MessagePlugin.success('已恢复'); d.destroy(); load(); }
      catch (e) { MessagePlugin.error(e.message); }
    },
    onClose: () => d.destroy(),
  });
}
function clearQr() {
  const d = DialogPlugin.confirm({
    header: '不再显示二维码？', body: '小程序客服页将不再显示企业微信二维码，图片本身保留。', confirmBtn: { content: '确认', theme: 'danger' }, cancelBtn: '取消',
    onConfirm: async () => { try { await call('/support/qr', { method: 'DELETE' }); MessagePlugin.success('已停止显示'); d.destroy(); load(); } catch (e) { MessagePlugin.error(e.message); } },
    onClose: () => d.destroy(),
  });
}
onMounted(load);
</script>
<style scoped>
.layout { display: flex; gap: 16px; align-items: flex-start; }
.left { flex: 1; min-width: 0; }
.qrrow { display: flex; gap: 20px; }
.qr { width: 160px; height: 160px; border-radius: 8px; background: var(--td-bg-color-page); display: flex; align-items: center; justify-content: center; overflow: hidden; flex: none; }
.qr img { width: 100%; height: 100%; object-fit: contain; }
.btns { display: flex; gap: 8px; }
.small { font-size: 12px; font-weight: 400; }
.nob { border-bottom: 0; }
.faq { display: flex; gap: 12px; padding: 12px 0; border-bottom: 1px solid var(--td-component-stroke); }
.faq-no { width: 24px; color: var(--td-text-color-secondary); padding-top: 6px; }
.faq-body { flex: 1; }
.faq-ops { display: flex; flex-direction: column; }
.mt4 { margin-top: 6px; }
.hrow { padding: 6px 0; color: var(--td-text-color-secondary); }
.phone { width: 300px; flex: none; position: sticky; top: 72px; }
.ph-title { color: var(--td-text-color-secondary); margin-bottom: 8px; }
.ph { border: 8px solid #1f2329; border-radius: 28px; background: #f5f6f7; min-height: 520px; padding: 16px 14px; font-size: 13px; }
.ph-head { text-align: center; font-weight: 600; margin-bottom: 14px; }
.ph-btn { background: #07c160; color: #fff; text-align: center; border-radius: 20px; padding: 9px; margin-bottom: 12px; }
.ph-qr { background: #fff; border-radius: 10px; padding: 10px; text-align: center; margin-bottom: 10px; }
.ph-qr img { width: 120px; height: 120px; object-fit: contain; display: block; margin: 0 auto 6px; }
.ph-line { margin: 4px 0; }
.ph-sec { font-weight: 600; margin: 14px 0 6px; }
.ph-faq { background: #fff; border-radius: 10px; padding: 8px 10px; margin-bottom: 8px; }
.ph-faq b { display: block; margin-bottom: 2px; }
.ph-faq span { color: var(--td-text-color-secondary); }
</style>
