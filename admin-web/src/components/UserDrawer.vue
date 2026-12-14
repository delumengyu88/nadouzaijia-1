<template>
  <t-drawer :visible="visible" size="640px" header="用户详情" :footer="false" @close="$emit('update:visible', false)">
    <t-loading :loading="loading" style="min-height: 200px">
      <template v-if="u">
        <div class="top">
          <div>
            <div class="name">{{ userLabel(u) }} <t-tag v-if="u.banned" theme="danger" variant="light" size="small">已封禁</t-tag></div>
            <div class="muted small"><b v-if="u.uid">{{ u.uid }}</b><t-link v-if="u.uid" theme="primary" hover="color" class="gap" @click="cpUid">复制</t-link> · 用户号 {{ userNo(u.id) }} · 注册于 {{ time(u.created_at) }}
              <t-link theme="primary" hover="color" class="gap" @click="cpId">复制完整用户 ID</t-link></div>
            <div class="muted small">手机 {{ phone || u.phone || '未绑定' }}
              <t-link v-if="u.phone && !phone" theme="primary" hover="color" class="gap" @click="reveal">查看完整号码</t-link>
              <t-link v-if="phone" theme="primary" hover="color" class="gap" @click="cpPhone">复制</t-link></div>
            <div v-if="u.banned" class="danger small">已封禁：{{ u.ban_type === 'permanent' ? '永久' : '至 ' + time(u.ban_until) }}；原因 {{ u.ban_reason || '—' }}</div>
          </div>
          <div class="bal">
            <span class="muted small">灵石余额</span><b>{{ u.balance }}</b>
            <div class="muted small">充值 {{ u.recharge_balance || 0 }} · 赠送 {{ u.gift_balance || 0 }}</div>
            <t-tag v-if="u.frozen" theme="danger" variant="light" size="small">账户因退款冻结</t-tag>
          </div>
        </div>
        <div v-if="admin" class="acts">
          <t-button size="small" theme="primary" variant="outline" @click="openAdjust">调整灵石余额</t-button>
          <t-button v-if="!u.banned" size="small" theme="danger" variant="outline" @click="openBan">封禁</t-button>
          <t-button v-else size="small" variant="outline" @click="unban">解除封禁</t-button>
        </div>

        <t-tabs v-model="tab" class="tabs">
          <t-tab-panel value="ledger" :label="`灵石流水（${u.ledger.length}）`">
            <t-table row-key="id" size="small" :data="u.ledger" :columns="ledgerCols" table-layout="fixed" :pagination="{ pageSize: 10, total: u.ledger.length }" :empty="'还没有灵石流水'">
              <template #created_at="{ row }">{{ time(row.created_at) }}</template>
              <template #kind="{ row }">{{ LEDGER[row.kind] || row.kind_text || '其他' }}</template>
              <template #delta="{ row }"><b :class="row.delta > 0 ? 'plus' : 'minus'">{{ row.delta > 0 ? '+' : '' }}{{ row.delta }}</b></template>
              <template #note="{ row }"><cell-text :text="row.note || '—'" cls="muted" /></template>
            </t-table>
          </t-tab-panel>
          <t-tab-panel value="orders" :label="`订单（${u.orders.length}）`">
            <t-table row-key="order_no" size="small" :data="u.orders" :columns="orderCols" table-layout="fixed" :pagination="{ pageSize: 10, total: u.orders.length }" :empty="'还没有订单'">
              <template #order_no="{ row }"><order-no :no="row.order_no" /></template>
              <template #kind="{ row }">{{ KIND[row.kind] }}</template>
              <template #status="{ row }"><status-tag :status="row.status" /></template>
              <template #created_at="{ row }">{{ time(row.created_at) }}</template>
            </t-table>
          </t-tab-panel>
        </t-tabs>
      </template>
    </t-loading>

    <t-dialog v-model:visible="adj.open" :header="adj.step === 1 ? '调整灵石余额' : '确认调整'" :confirm-btn="{ content: adj.step === 1 ? '下一步' : '确认调整', loading: adj.saving, disabled: adj.saving }" @confirm="adjustNext" @cancel="adj.open = false">
      <template v-if="adj.step === 1">
        <t-form label-align="top">
          <t-form-item label="账户"><t-radio-group v-model="adj.book"><t-radio value="recharge">充值</t-radio><t-radio value="gift">赠送</t-radio></t-radio-group></t-form-item>
          <t-form-item label="方向"><t-radio-group v-model="adj.dir"><t-radio value="1">增加</t-radio><t-radio value="-1">扣减</t-radio></t-radio-group></t-form-item>
          <t-form-item label="灵石数" help="单次最多 10000 灵石"><t-input-number v-model="adj.n" :min="1" :max="10000" theme="normal" /></t-form-item>
          <t-form-item label="原因"><t-select v-model="adj.reason" :options="REASONS" /></t-form-item>
          <t-form-item label="补充说明"><t-input v-model="adj.extra" placeholder="例如对应的客服对话或订单号" /></t-form-item>
        </t-form>
      </template>
      <template v-else>
        <t-descriptions :column="1" bordered size="small">
          <t-descriptions-item label="用户">{{ userLabel(u) }}</t-descriptions-item>
          <t-descriptions-item label="调整">{{ adj.dir === '1' ? '+' : '-' }}{{ adj.n }} 灵石</t-descriptions-item>
          <t-descriptions-item label="余额">{{ u.balance }} → <b>{{ u.balance + Number(adj.dir) * adj.n }}</b></t-descriptions-item>
          <t-descriptions-item label="原因">{{ reasonText }}</t-descriptions-item>
        </t-descriptions>
        <p class="muted small">确认后立即生效，并记入灵石流水和操作日志。</p>
      </template>
    </t-dialog>

    <t-dialog v-model:visible="ref_.open" :header="ref_.preview ? '确认退灵石退款' : '退灵石退款'" :confirm-btn="{ content: ref_.preview ? '确认退款' : '计算退款金额', theme: ref_.preview ? 'danger' : 'primary', loading: ref_.saving, disabled: ref_.saving }" @confirm="refundNext" @cancel="ref_.open = false">
      <template v-if="!ref_.preview">
        <t-form label-align="top">
          <t-form-item label="退灵石数" help="按用户实际购买价计算退款金额"><t-input-number v-model="ref_.n" :min="1" theme="normal" /></t-form-item>
          <t-form-item label="退款原因"><t-input v-model="ref_.note" placeholder="必填，至少 2 个字" /></t-form-item>
        </t-form>
      </template>
      <template v-else>
        <t-descriptions :column="1" bordered size="small">
          <t-descriptions-item label="退灵石">{{ ref_.preview.beans }} 灵石</t-descriptions-item>
          <t-descriptions-item label="退款金额"><b>{{ yuan(ref_.preview.amount_fen) }}</b></t-descriptions-item>
          <t-descriptions-item label="余额">{{ ref_.preview.balance }} → <b>{{ ref_.preview.balance - ref_.preview.beans }}</b></t-descriptions-item>
          <t-descriptions-item label="原因">{{ ref_.note }}</t-descriptions-item>
        </t-descriptions>
        <p class="danger small">此操作不可撤销。</p>
      </template>
    </t-dialog>
    <t-dialog v-model:visible="ban.open" header="封禁用户" :confirm-btn="{ content: '确认封禁', theme: 'danger', loading: ban.saving }" @confirm="doBan" @cancel="ban.open = false">
      <t-form label-align="top">
        <t-form-item label="期限"><t-radio-group v-model="ban.type"><t-radio value="temporary">临时</t-radio><t-radio value="permanent">永久</t-radio></t-radio-group></t-form-item>
        <t-form-item v-if="ban.type === 'temporary'" label="封禁天数"><t-input-number v-model="ban.days" :min="1" :max="3650" theme="normal" suffix="天" /></t-form-item>
        <t-form-item label="原因"><t-textarea v-model="ban.reason" :maxlength="200" placeholder="必填，例如：恶意刷单" /></t-form-item>
      </t-form>
      <p class="muted small">封禁后该用户无法登录小程序，已有灵石余额和订单不变。操作记入日志。</p>
    </t-dialog>
  </t-drawer>
</template>

<script setup>
import { C } from '../components/table.js';
import { computed, reactive, ref, watch } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { call, isAdmin } from '../api.js';
import { KIND, LEDGER } from '../dict.js';
import { copy, time, userLabel, userNo, yuan } from '../format.js';
import OrderNo from './OrderNo.vue';
import StatusTag from './StatusTag.vue';

const props = defineProps({ visible: Boolean, userId: String });
const emit = defineEmits(['update:visible', 'changed']);
const admin = computed(() => isAdmin());
const u = ref(null);
const loading = ref(false);
const tab = ref('ledger');
const REASONS = [
  { value: '补偿：服务问题', label: '补偿：服务问题' },
  { value: '补偿：数据有误', label: '补偿：数据有误' },
  { value: '活动赠送', label: '活动赠送' },
  { value: '误操作更正', label: '误操作更正' },
  { value: '其他', label: '其他（请写补充说明）' },
];
const ledgerCols = [
  C.time('created_at', '时间', { width: 140 }),
  C.tag('kind', '类型', 80),
  C.num('delta', '变动', { width: 72 }),
  C.num('balance_after', '余额', { width: 80 }),
  C.text('note', '说明', 196),
];
const orderCols = [
  C.orderNo(),
  C.tag('kind', '类型', 88),
  C.status('status', '状态', 100),
  C.time('created_at', '下单时间', { width: 140 }),
];

async function load() {
  if (!props.visible || !props.userId) return;
  loading.value = true;
  phone.value = '';
  try { u.value = await call('/users/' + props.userId); } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
watch(() => [props.visible, props.userId], load, { immediate: true });
const phone = ref('');
async function reveal() {
  try { phone.value = (await call(`/users/${u.value.id}/phone`)).phone || ''; } catch (e) { MessagePlugin.error(e.message); }
}
const cpPhone = () => copy(phone.value, () => MessagePlugin.success('手机号已复制'));
const ban = reactive({ open: false, type: 'temporary', days: 7, reason: '', saving: false });
const openBan = () => Object.assign(ban, { open: true, type: 'temporary', days: 7, reason: '' });
async function doBan() {
  if (ban.reason.trim().length < 2) return MessagePlugin.warning('请填写封禁原因');
  ban.saving = true;
  try {
    const until = ban.type === 'temporary' ? new Date(Date.now() + ban.days * 86400000).toISOString() : null;
    await call(`/api/v1/admin/users/${u.value.id}/ban`, { method: 'POST', json: { type: ban.type, reason: ban.reason.trim(), until } });
    MessagePlugin.success('已封禁');
    ban.open = false;
    await load();
    emit('changed');
  } catch (e) { MessagePlugin.error(e.message); } finally { ban.saving = false; }
}
async function unban() {
  try {
    await call(`/api/v1/admin/users/${u.value.id}/unban`, { method: 'POST' });
    MessagePlugin.success('已解除封禁');
    await load();
    emit('changed');
  } catch (e) { MessagePlugin.error(e.message); }
}
const cpId = () => copy(u.value.id, () => MessagePlugin.success('用户 ID 已复制'));
const cpUid = () => copy(u.value.uid, () => MessagePlugin.success('SENH ID 已复制'));

const adj = reactive({ open: false, step: 1, dir: '1', n: 1, book: 'recharge', reason: '补偿：服务问题', extra: '', saving: false, requestId: '' });
const reasonText = computed(() => adj.reason + (adj.extra.trim() ? '：' + adj.extra.trim() : ''));
// loading 要等下一次渲染才挡住按钮，连点必须先看这个同步标志。
let adjBusy = false;
let adjArmedUntil = 0;
function openAdjust() {
  adjBusy = false;
  adjArmedUntil = 0;
  Object.assign(adj, {
    open: true, step: 1, dir: '1', n: 1, book: 'recharge', reason: '补偿：服务问题', extra: '', saving: false,
    requestId: crypto.randomUUID(),
  });
}
async function adjustNext() {
  if (adj.step === 1) {
    if (!adj.n || adj.n < 1) return MessagePlugin.warning('请填写灵石数');
    if (adj.reason === '其他' && adj.extra.trim().length < 2) return MessagePlugin.warning('选「其他」时请写补充说明');
    if (adj.dir === '-1' && adj.n > u.value.balance) return MessagePlugin.warning('扣减不能超过当前余额');
    adj.step = 2;
    // 连点「下一步」时，第二次会落在已经变成「确认调整」的按钮上。
    adjArmedUntil = Date.now() + 400;
    return;
  }
  if (adjBusy || Date.now() < adjArmedUntil) return;
  adjBusy = true;
  adj.saving = true;
  try {
    await call(`/users/${u.value.id}/adjust`, { method: 'POST', json: { delta: Number(adj.dir) * adj.n, note: reasonText.value, request_id: adj.requestId, book: adj.book || 'recharge' } });
    MessagePlugin.success('灵石余额已调整');
    adj.open = false;
    await load();
    emit('changed');
  } catch (e) {
    MessagePlugin.error(e.message);
    adjBusy = false;
    adj.saving = false;
  }
}

const ref_ = reactive({ open: false, n: 1, note: '', preview: null, saving: false });
let refundBusy = false;
const openRefund = () => {
  refundBusy = false;
  Object.assign(ref_, { open: true, n: 1, note: '', preview: null, saving: false });
};
async function refundNext() {
  if (refundBusy) return;
  if (!ref_.preview && ref_.note.trim().length < 2) return MessagePlugin.warning('请填写退款原因');
  refundBusy = true;
  ref_.saving = true;
  try {
    if (!ref_.preview) {
      ref_.preview = await call(`/users/${u.value.id}/bean-refund?beans=${ref_.n}`);
      return;
    }
    await call(`/users/${u.value.id}/bean-refund`, { method: 'POST', json: { beans: ref_.preview.beans, expected_fen: ref_.preview.amount_fen, confirm: true, request_id: crypto.randomUUID(), note: ref_.note.trim() } });
    MessagePlugin.success('已退灵石并记录退款');
    ref_.open = false;
    await load();
    emit('changed');
  } catch (e) { MessagePlugin.error(e.message); } finally {
    if (ref_.open) {
      refundBusy = false;
      ref_.saving = false;
    }
  }
}
</script>

<style scoped>
.top { display: flex; justify-content: space-between; align-items: flex-start; }
.name { font-size: 16px; font-weight: 600; margin-bottom: 4px; }
.bal { text-align: right; } .bal b { display: block; font-size: 24px; }
.small { font-size: 12px; }
.gap { margin-left: 8px; }
.acts { display: flex; gap: 8px; margin: 12px 0 4px; }
.tabs { margin-top: 12px; }
.plus { color: var(--td-success-color); } .minus { color: var(--td-error-color); }
.danger { color: var(--td-error-color); }
</style>
