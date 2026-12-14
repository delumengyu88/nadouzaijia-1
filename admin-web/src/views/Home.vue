<template>
  <div class="page">
    <div class="page-head"><h1>工作台</h1><span class="sub">今天要处理的事。数字每次打开页面时刷新。</span>
      <span style="flex: 1" /><t-button variant="outline" :loading="loading" @click="load">刷新</t-button></div>

    <t-alert v-for="a in h.pay_anomalies || []" :key="a.order_no + (a.action || '')" theme="error" class="mb">
      <template #message>
        <template v-if="a.action === 'merchant_refund_frozen'">订单 <span class="mono">{{ a.order_no }}</span> 在微信侧直接退款，回收不足，用户账户已冻结。</template>
        <template v-else-if="a.action === 'merchant_refund_source'">来源订单 <span class="mono">{{ a.order_no }}</span> 在商户后台被退款。这笔不是后台办理的来源退款，需要人工处理。</template>
        <template v-else-if="a.action === 'merchant_refund_clawback'">订单 <span class="mono">{{ a.order_no }}</span> 商户后台直接退款，已自动回收灵石或会员。</template>
        <template v-else>订单 <span class="mono">{{ a.order_no }}</span> 已关闭，却在 {{ time(a.created_at) }} 收到微信支付成功通知（{{ yuan(a.amount_fen) }}）。没有给用户入账，请到微信支付商户平台原路退款，退款后点「已处理」。</template>
      </template>
      <template #operation><t-button size="small" theme="danger" @click="resolve(a)">已处理</t-button></template>
    </t-alert>

    <div class="grid">
      <div class="card stat clickable" @click="go('/orders', 'evidence')">
        <div class="label">委托取证 · 待接单</div><b>{{ n('evidence', 'pending') }}</b>
        <span class="sub-line">处理中 {{ n('evidence', 'accepted') }} · 退款中 {{ n('evidence', 'refunding') }}</span>
      </div>
      <div class="card stat clickable" :class="{ warn: h.evidence_overdue }" @click="go('/orders', 'evidence')">
        <div class="label">取证已超时 / 3 天内到期</div><b>{{ h.evidence_overdue || 0 }} / {{ h.evidence_soon || 0 }}</b>
        <span class="sub-line">超过 {{ h.evidence_refund_days || 30 }} 天未交付可退款</span>
      </div>
      <div class="card stat clickable" @click="go('/orders', 'source')">
        <div class="label">获取来源 · 待接单</div><b>{{ n('source', 'pending') }}</b>
        <span class="sub-line">处理中 {{ n('source', 'accepted') }}</span>
      </div>
      <div class="card stat clickable" :class="{ warn: h.platforms_unclassified }" @click="router.push('/data?tab=todo')">
        <div class="label">待分类平台</div><b>{{ h.platforms_unclassified || 0 }}</b>
        <span class="sub-line">归类后才对外显示</span>
      </div>
    </div>

    <div class="grid">
      <div class="card stat clickable" :class="{ bad: batchBad }" @click="router.push('/data')">
        <div class="label">最近一次入库</div>
        <b class="small-b">{{ batchText }}</b>
        <span class="sub-line">{{ h.last_batch ? time(h.last_batch.started_at) : '还没有入库批次' }}<template v-if="h.last_batch && h.last_batch.error">：{{ h.last_batch.error }}</template></span>
      </div>
      <div class="card stat">
        <div class="label">截图覆盖率</div><b>{{ coverage }}</b>
        <span class="sub-line">有截图 {{ num(h.listings_with_frame) }} / 对外在架 {{ num(h.listings_visible) }}</span>
        <t-progress :percentage="pct" :label="false" size="small" class="mt8" />
      </div>
      <div class="card stat">
        <div class="label">数据更新至</div><b class="small-b">{{ h.data_updated_to || '—' }}</b>
        <span class="sub-line">维权延迟公开中 {{ num(h.listings_delayed) }} 条</span>
      </div>
      <div class="card stat">
        <div class="label">今天</div>
        <b class="small-b">新用户 {{ h.new_users_today || 0 }}</b>
        <span class="sub-line">充值 {{ h.today_orders?.recharge || 0 }} 笔<template v-if="h.today_recharge_fen !== undefined">（{{ yuan(h.today_recharge_fen) }}）</template> · 解锁 {{ h.today_orders?.unlock || 0 }} · 来源 {{ h.today_orders?.source || 0 }} · 取证 {{ h.today_orders?.evidence || 0 }}</span>
      </div>
    </div>
  </div>
</template>
<script setup>
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next';
import { call } from '../api.js';
import { time, yuan } from '../format.js';

const router = useRouter();
const h = ref({});
const loading = ref(false);
const n = (kind, status) => (h.value.todo && h.value.todo[kind] && h.value.todo[kind][status]) || 0;
const num = (v) => Number(v || 0).toLocaleString('zh-CN');
const pct = computed(() => (h.value.listings_visible ? Math.round((h.value.listings_with_frame / h.value.listings_visible) * 1000) / 10 : 0));
const coverage = computed(() => (h.value.listings_visible ? pct.value + '%' : '—'));
const BATCH = { success: '成功', failed: '失败', running: '进行中' };
const batchBad = computed(() => h.value.last_batch && h.value.last_batch.status === 'failed');
const batchText = computed(() => {
  const b = h.value.last_batch;
  if (!b) return '—';
  if (b.status === 'success') return `成功：新增 ${num(b.rows_new)}，更新 ${num(b.rows_updated)}`;
  return BATCH[b.status] || '进行中';
});
const go = (path, kind) => router.push({ path, query: kind ? { kind } : {} });

async function load() {
  loading.value = true;
  try { h.value = await call('/home'); } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
function resolve(a) {
  let note = '已在商户平台原路退款';
  const d = DialogPlugin.confirm({
    header: '标记为已处理',
    body: `确认订单 ${a.order_no} 已人工退款？处理说明会记入操作日志。`,
    confirmBtn: '确认已处理', cancelBtn: '取消',
    onConfirm: async () => {
      try {
        await call(`/pay-anomalies/${a.order_no}/resolve`, { method: 'POST', json: { note } });
        MessagePlugin.success('已标记处理');
        d.destroy();
        load();
      } catch (e) { MessagePlugin.error(e.message); }
    },
    onClose: () => d.destroy(),
  });
}
onMounted(load);
</script>
<style scoped>
.grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 16px; margin-bottom: 0; }
.stat { min-height: 96px; }
.stat .label { color: var(--td-text-color-secondary); font-size: 13px; margin-bottom: 6px; }
.stat b { font-size: 28px; font-weight: 600; display: block; line-height: 36px; }
.stat b.small-b { font-size: 16px; line-height: 24px; }
.stat.warn b { color: var(--td-warning-color); }
.stat.bad b { color: var(--td-error-color); }
.clickable { cursor: pointer; }
.clickable:hover { box-shadow: 0 2px 8px rgba(0, 0, 0, .08); }
.mb { margin-bottom: 16px; }
.mt8 { margin-top: 8px; }
</style>
