<template>
  <t-drawer :visible="visible" size="560px" :header="'订单详情'" :footer="false" @close="$emit('update:visible', false)">
    <t-loading :loading="loading" style="min-height: 200px">
      <template v-if="o">
        <div class="top">
          <status-tag :status="o.status" />
          <span class="kind">{{ KIND[o.kind] }}</span>
          <span style="flex: 1" />
          <t-button v-if="canUpload" size="small" variant="outline" @click="$emit('upload', o.order_no)">上传交付物</t-button>
          <t-button v-if="canGemRefund" size="small" theme="danger" variant="outline" @click="openGem">退灵石</t-button>
          <t-button v-if="canMemberRefund" size="small" theme="danger" variant="outline" :disabled="memberOffer && memberOffer.refundable === false" @click="openMember">退会员</t-button>
          <t-button v-if="canMiss" size="small" theme="danger" variant="outline" @click="$emit('miss', o.order_no)">取证失败（平台已下架）</t-button>
          <t-button v-if="canSourceRefund" size="small" theme="danger" variant="outline" @click="$emit('source-refund', o.order_no)">退款</t-button>
          <t-button v-if="canSync" size="small" variant="outline" @click="syncRefund">查询退款</t-button>
          <t-button v-if="canClose" size="small" theme="danger" variant="outline" @click="$emit('close-order', o.order_no)">关闭订单</t-button>
        </div>

        <h3>基本信息</h3>
        <t-descriptions :column="1" bordered size="small" :label-style="{ width: '110px' }">
          <t-descriptions-item label="订单号"><order-no :no="o.order_no" full /></t-descriptions-item>
          <t-descriptions-item label="用户">
            <span class="cell-link" @click="$emit('user', o.user_id)">{{ userLabel(o.user || { id: o.user_id }) }}</span>
          </t-descriptions-item>
          <t-descriptions-item :label="o.kind === 'recharge' ? '套餐' : '节目 · 平台'">{{ content }}</t-descriptions-item>
          <t-descriptions-item :label="o.kind === 'unlock' ? '消耗' : '实付'">{{ paid(o).main }}<span v-if="paid(o).sub" class="muted">（{{ paid(o).sub }}）</span></t-descriptions-item>
          <t-descriptions-item label="支付方式">{{ CHANNEL[o.channel] || '其他' }}</t-descriptions-item>
          <t-descriptions-item v-if="o.wx_transaction_id" label="微信交易号"><span class="mono">{{ o.wx_transaction_id }}</span></t-descriptions-item>
          <t-descriptions-item v-if="o.refund_reason" label="退款原因">{{ o.refund_reason }}</t-descriptions-item>
          <t-descriptions-item v-if="diffFen" label="超时差价">{{ yuan(diffFen) }}，交付完成时按实际时效退回</t-descriptions-item>
          <t-descriptions-item v-if="memberOffer && !memberOffer.refundable" label="退会员">{{ memberOffer.reason }}</t-descriptions-item>
        </t-descriptions>

        <template v-if="service">
          <h3>联系方式</h3>
          <t-descriptions :column="1" bordered size="small" :label-style="{ width: '110px' }">
            <t-descriptions-item label="手机">
              <template v-if="o.contact_phone">
                {{ full ? full : o.contact_phone }}
                <t-link v-if="!full" theme="primary" hover="color" class="gap" @click="reveal">查看完整号码</t-link>
                <template v-else>
                  <t-link theme="primary" hover="color" class="gap" @click="full = ''">隐藏</t-link>
                  <t-link theme="primary" hover="color" class="gap" @click="cp(full, '手机号')">复制</t-link>
                </template>
                <span class="sub-line">查看完整号码会记入操作日志</span>
              </template>
              <span v-else class="muted">未留</span>
            </t-descriptions-item>
            <t-descriptions-item label="微信">
              <template v-if="o.contact_wechat">{{ o.contact_wechat }} <t-link theme="primary" hover="color" class="gap" @click="cp(o.contact_wechat, '微信号')">复制</t-link></template>
              <span v-else class="muted">未留</span>
            </t-descriptions-item>
            <t-descriptions-item label="用户备注">{{ o.contact_note || '—' }}</t-descriptions-item>
          </t-descriptions>

          <h3>交付物</h3>
          <t-descriptions :column="1" bordered size="small" :label-style="{ width: '110px' }">
            <t-descriptions-item label="网盘链接">
              <template v-if="d.link"><t-link theme="primary" :href="d.link" target="_blank">{{ d.link }}</t-link>　提取码 <b>{{ d.code }}</b></template>
              <span v-else class="muted">未上传</span>
            </t-descriptions-item>
            <t-descriptions-item label="PDF">
              <template v-if="d.pdf_name">{{ d.pdf_name }} <t-link v-if="d.pdf_url" theme="primary" :href="d.pdf_url" target="_blank" class="gap">查看</t-link></template>
              <span v-else class="muted">未上传</span>
            </t-descriptions-item>
          </t-descriptions>
        </template>

        <h3>处理记录</h3>
        <t-timeline mode="same" class="tl">
          <t-timeline-item :label="time(o.created_at)">用户下单</t-timeline-item>
          <t-timeline-item v-if="o.paid_at" :label="time(o.paid_at)">支付成功</t-timeline-item>
          <t-timeline-item v-for="(t, i) in o.timeline || []" :key="i" :label="time(t.created_at)">
            {{ actionText(t) }}<span class="muted"> · {{ t.actor || '系统' }}</span>
          </t-timeline-item>
          <t-timeline-item v-if="o.refunded_at" :label="time(o.refunded_at)">退款完成</t-timeline-item>
        </t-timeline>

        <h3>内部备注 <span class="muted small">只有后台能看到</span></h3>
        <t-textarea v-model="note" :maxlength="500" :autosize="{ minRows: 3, maxRows: 6 }" placeholder="例如：已电话联系，用户同意顺延两天" />
        <div class="right"><t-button size="small" :disabled="note === (o.staff_note || '')" :loading="saving" @click="saveNote">保存备注</t-button></div>

        <t-dialog v-model:visible="gem.open" header="退灵石" :confirm-btn="{ content: '确认退款', theme: 'danger', loading: gem.saving, disabled: gem.saving }" @confirm="doGem">
          <p v-if="gem.quote">可退 {{ gem.quote.refundable_beans }} 个，截止 {{ gem.quote.deadline || '—' }}，原路退回。没有付款订单的充值灵石不会出现在这里。</p>
          <t-form label-align="top">
            <t-form-item label="退几个"><t-input-number v-model="gem.beans" :min="1" :max="gem.quote ? gem.quote.refundable_beans : 1" theme="normal" /></t-form-item>
            <t-form-item label="原因"><t-input v-model="gem.note" /></t-form-item>
          </t-form>
          <p v-if="gem.quote">金额 {{ yuan(gemFen) }}。确认后先扣灵石，再向微信退款。</p>
        </t-dialog>
        <t-dialog v-model:visible="member.open" header="退会员" :confirm-btn="{ content: '确认退款', theme: 'danger', loading: member.saving, disabled: member.saving }" @confirm="doMember">
          <p v-if="memberOffer && memberOffer.refundable">全额退 {{ yuan(memberOffer.amount_fen) }}。{{ memberOffer.prior_member ? '会恢复到升级前的档位和次数。' : '会撤销这次购买加上的会员。' }}</p>
          <p v-else>{{ memberOffer && memberOffer.reason }}</p>
          <t-input v-model="member.note" placeholder="原因，至少 2 个字" />
        </t-dialog>
      </template>
    </t-loading>
  </t-drawer>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { call, isAdmin } from '../api.js';
import { ACTION, CHANNEL, KIND } from '../dict.js';
import { copy, time, userLabel, yuan } from '../format.js';
import { packageTitle } from './pricing.js';
import { paid } from './money.js';
import OrderNo from './OrderNo.vue';
import StatusTag from './StatusTag.vue';

const props = defineProps({ visible: Boolean, orderNo: String });
const emit = defineEmits(['update:visible', 'changed', 'upload', 'miss', 'source-refund', 'close-order', 'user']);
const o = ref(null);
const loading = ref(false);
const saving = ref(false);
const note = ref('');
const full = ref('');

const service = computed(() => o.value && (o.value.kind === 'evidence' || o.value.kind === 'source'));
const d = computed(() => (o.value && o.value.deliverable) || {});
const canUpload = computed(() => service.value && o.value.status === 'accepted');
const canClose = computed(() => o.value && isAdmin() && o.value.status === 'unpaid' && o.value.channel === 'jsapi');
const canMiss = computed(() => o.value && o.value.kind === 'evidence' && ['pending', 'accepted'].includes(o.value.status));
const canSourceRefund = computed(() => o.value && o.value.kind === 'source' && ['pending', 'accepted', 'done'].includes(o.value.status));
function actionText(entry) {
  if (entry.action === 'source_refund' && entry.delivered) return ACTION.source_refund_delivered;
  return ACTION[entry.action] || '其他操作';
}
const canSync = computed(() => o.value && (o.value.status === 'refunding' || (o.value.price_snapshot && o.value.price_snapshot.refund_state === 'pending_wechat')));
const canGemRefund = computed(() => o.value && o.value.kind === 'recharge' && o.value.package_id === 'gem' && o.value.status === 'paid' && isAdmin());
const canMemberRefund = computed(() => o.value && o.value.package_id === 'member' && o.value.status === 'paid' && isAdmin());
const diffFen = computed(() => (o.value && o.value.price_snapshot && o.value.price_snapshot.diff_fen) || 0);
const gem = reactive({ open: false, beans: 1, note: '客服退款', saving: false, quote: null });
const member = reactive({ open: false, note: '客服退会员', saving: false });
const memberOffer = ref(null);
const gemFen = computed(() => (gem.quote ? Math.round((gem.quote.amount_fen || 0) * (gem.beans / (gem.quote.beans || gem.beans || 1))) : 0));
const content = computed(() => {
  if (!o.value) return '';
  if (o.value.kind === 'recharge') return packageTitle(o.value.package_id, o.value);
  return (o.value.items || []).map((i) => `《${i.program_name}》${i.platform_name ? ' · ' + i.platform_name : ''}`).join('；') || '—';
});

async function load() {
  if (!props.visible || !props.orderNo) return;
  loading.value = true;
  full.value = '';
  try {
    o.value = await call('/orders/' + props.orderNo);
    note.value = o.value.staff_note || '';
    memberOffer.value = null;
    if (o.value.package_id === 'member' && o.value.status === 'paid') {
      try { memberOffer.value = await call('/orders/' + props.orderNo + '/member-refund'); } catch { memberOffer.value = null; }
    }
  } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
watch(() => [props.visible, props.orderNo], load, { immediate: true });

async function reveal() {
  try {
    const r = await call(`/orders/${o.value.order_no}/contact`);
    full.value = r.contact_phone || '';
  } catch (e) { MessagePlugin.error(e.message); }
}
const cp = (v, what) => copy(v, () => MessagePlugin.success(what + '已复制'));
let gemBusy = false;
let memberBusy = false;
async function openGem() {
  gemBusy = false;
  gem.saving = false;
  try {
    gem.quote = await call('/orders/' + o.value.order_no + '/recharge-refund');
    gem.beans = gem.quote.refundable_beans || 1;
    gem.open = true;
  } catch (e) { MessagePlugin.error(e.message); }
}
async function doGem() {
  if (gemBusy) return;
  if (!gem.note || gem.note.trim().length < 2) return MessagePlugin.warning('请填写原因');
  gemBusy = true;
  gem.saving = true;
  try {
    const quoted = await call('/orders/' + o.value.order_no + '/recharge-refund?beans=' + gem.beans);
    await call('/orders/' + o.value.order_no + '/recharge-refund', {
      method: 'POST',
      json: { beans: gem.beans, expected_fen: quoted.amount_fen, confirm: true, request_id: crypto.randomUUID(), note: gem.note.trim() },
    });
    MessagePlugin.success('已退灵石');
    gem.open = false;
    await load();
    emit('changed');
  } catch (e) {
    MessagePlugin.error(e.message);
    gemBusy = false;
    gem.saving = false;
  }
}
async function openMember() {
  if (memberOffer.value && memberOffer.value.refundable === false) return MessagePlugin.warning(memberOffer.value.reason || '不可退');
  memberBusy = false;
  member.saving = false;
  member.open = true;
}
async function doMember() {
  if (memberBusy) return;
  if (!member.note || member.note.trim().length < 2) return MessagePlugin.warning('请填写原因');
  memberBusy = true;
  member.saving = true;
  try {
    await call('/orders/' + o.value.order_no + '/member-refund', { method: 'POST', json: { confirm: true, reason: member.note.trim() } });
    MessagePlugin.success('已退会员');
    member.open = false;
    await load();
    emit('changed');
  } catch (e) {
    MessagePlugin.error(e.message);
    memberBusy = false;
    member.saving = false;
  }
}
async function syncRefund() {
  try {
    await call('/orders/' + o.value.order_no + '/refund-sync', { method: 'POST' });
    MessagePlugin.success('已查询退款');
    await load();
    emit('changed');
  } catch (e) { MessagePlugin.error(e.message); }
}
async function saveNote() {
  saving.value = true;
  try {
    await call(`/orders/${o.value.order_no}/note`, { method: 'PUT', json: { note: note.value } });
    MessagePlugin.success('备注已保存');
    await load();
    emit('changed');
  } catch (e) { MessagePlugin.error(e.message); } finally { saving.value = false; }
}
</script>

<style scoped>
.top { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.kind { color: var(--td-text-color-secondary); }
h3 { font-size: 14px; font-weight: 600; margin: 20px 0 8px; }
.small { font-size: 12px; font-weight: 400; }
.gap { margin-left: 8px; }
.right { text-align: right; margin-top: 8px; }
.tl { padding-left: 4px; }
</style>
