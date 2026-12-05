<template>
  <t-drawer :visible="visible" size="560px" :header="'订单详情'" :footer="false" @close="$emit('update:visible', false)">
    <t-loading :loading="loading" style="min-height: 200px">
      <template v-if="o">
        <div class="top">
          <status-tag :status="o.status" />
          <span class="kind">{{ KIND[o.kind] }}</span>
          <span style="flex: 1" />
          <t-button v-if="canUpload" size="small" variant="outline" @click="$emit('upload', o.order_no)">上传交付物</t-button>
          <t-button v-if="canMiss" size="small" theme="danger" variant="outline" @click="$emit('miss', o.order_no)">取证失败并退款</t-button>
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
            {{ ACTION[t.action] || '其他操作' }}<span class="muted"> · {{ t.actor || '系统' }}</span>
          </t-timeline-item>
          <t-timeline-item v-if="o.refunded_at" :label="time(o.refunded_at)">退款完成</t-timeline-item>
        </t-timeline>

        <h3>内部备注 <span class="muted small">只有后台能看到</span></h3>
        <t-textarea v-model="note" :maxlength="500" :autosize="{ minRows: 3, maxRows: 6 }" placeholder="例如：已电话联系，用户同意顺延两天" />
        <div class="right"><t-button size="small" :disabled="note === (o.staff_note || '')" :loading="saving" @click="saveNote">保存备注</t-button></div>
      </template>
    </t-loading>
  </t-drawer>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { call, isAdmin } from '../api.js';
import { ACTION, CHANNEL, KIND } from '../dict.js';
import { copy, time, userLabel } from '../format.js';
import { packageTitle } from './pricing.js';
import { paid } from './money.js';
import OrderNo from './OrderNo.vue';
import StatusTag from './StatusTag.vue';

const props = defineProps({ visible: Boolean, orderNo: String });
const emit = defineEmits(['update:visible', 'changed', 'upload', 'miss', 'close-order', 'user']);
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
