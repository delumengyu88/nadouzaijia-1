<template>
  <div class="page">
    <div class="page-head">
      <h1>价格配置</h1>
      <span class="sub">改价只影响之后的新订单，已下单的按下单时的价格结算。</span>
      <t-tag v-if="!admin" theme="warning" variant="light">只读：价格只有管理员能修改</t-tag>
    </div>

    <template v-if="d">
      <div class="stack">
        <div class="card">
          <h2>基础价格与各业务定价</h2>
          <div class="kv-grid">
          <div class="field">
            <div class="label">豆单价<span class="hint">1 豆值多少钱，用于充值定价和对账，用户端不显示</span></div>
            <div class="ctl">
              <t-input-number v-if="admin" v-model="beanYuan" :min="0.01" :decimal-places="2" theme="normal" style="width: 120px" />
              <span v-else class="ro-value">{{ beanYuan }}</span><span class="unit">元 / 豆</span>
            </div>
          </div>
          <div class="field">
            <div class="label">解锁<span class="hint">按节目计，多个节目按数量累加，不打折</span></div>
            <div class="ctl"><num v-model="d.unlock_beans" :ro="!admin" :min="0" /><span class="unit">豆 / 节目</span></div>
          </div>
          <div class="field">
            <div class="label">获取来源（原价）<span class="hint">按「节目 × 平台」一条计</span></div>
            <div class="ctl"><num v-model="d.source_beans" :ro="!admin" :min="1" /><span class="unit">豆 / 条</span></div>
          </div>
          <div class="field">
            <div class="label">同平台多节目折扣<span class="hint">一笔订单只有 1 个平台、节目数达到起点时每条打折；跨平台全部原价</span></div>
            <div class="ctl">
              <t-select v-if="admin" v-model="discountZhe" :options="ZHE" style="width: 120px" />
              <span v-else class="ro-value">{{ FIELDS.source_discount_rate.text(d.source_discount_rate) }}</span>
              <span class="unit">起点</span>
              <num v-model="d.source_discount_min_programs" :ro="!admin" :min="2" :width="80" /><span class="unit">个节目</span>
            </div>
          </div>
          <div class="field">
            <div class="label">委托取证（扣豆）<t-tag v-if="evidenceUses('beans')" size="small" theme="primary" variant="light" class="gap">当前在用</t-tag>
              <span class="hint">按「节目 × 平台」一条，从豆余额扣</span></div>
            <div class="ctl"><num v-model="d.evidence_price_beans" :ro="!admin" :min="1" /><span class="unit">豆 / 条</span></div>
          </div>
          <div class="field">
            <div class="label">委托取证（微信支付）<t-tag v-if="evidenceUses('jsapi') || evidenceUses('xpay')" size="small" theme="primary" variant="light" class="gap">当前在用</t-tag>
              <span class="hint">只在取证走微信支付时用；存量微信支付的取证单按这个金额原路退</span></div>
            <div class="ctl">
              <t-input-number v-if="admin" v-model="evidenceYuan" :min="1" :decimal-places="2" theme="normal" style="width: 120px" />
              <span v-else class="ro-value">{{ evidenceYuan }}</span><span class="unit">元 / 条</span>
            </div>
          </div>
          <div class="field">
            <div class="label">取证退款有效期<span class="hint">未取回时在这个期限内全额退：扣豆的退豆，微信支付的原路退</span></div>
            <div class="ctl"><span class="ro-value">{{ d.evidence_refund_days }} 天</span><span class="unit">固定</span></div>
          </div>
          </div>
          <t-alert v-if="mismatch" theme="info" class="mt" :message="mismatch" />
        </div>

        <div class="card">
          <h2>充值套餐 <span class="muted small">用户端显示豆数和折扣，最低五折，最多 8 档</span></h2>
          <t-table row-key="id" :data="pk" :columns="pkCols" size="medium" table-layout="fixed">
            <template #tier="{ rowIndex }"><b>{{ TIER[rowIndex] }}</b></template>
            <template #title="{ row }"><t-input v-if="admin" v-model="row.title" :placeholder="row.beans + ' 豆'" /><span v-else>{{ row.title || row.beans + ' 豆' }}</span></template>
            <template #beans="{ row }"><num v-model="row.beans" :ro="!admin" :min="1" :width="90" /></template>
            <template #zhe="{ row }">
              <t-select v-if="admin" v-model="row.zhe" :options="ZHE" />
              <span v-else>{{ zheText(row.zhe) }}</span>
            </template>
            <template #pay="{ row }"><b>{{ yuan(amountOf(row), 2) }}</b><span class="sub-line">折合 {{ perBean(row) }} 元 / 豆</span></template>
            <template #xpay="{ row }"><t-input v-if="admin" v-model="row.xpay_product_id" placeholder="未填写" /><span v-else>{{ row.xpay_product_id || '未填写' }}</span></template>
            <template #state="{ row }">
              <t-tag v-if="sellable(row).ok" theme="success" variant="light" size="small">可售</t-tag>
              <t-tooltip v-else :content="sellable(row).why"><t-tag theme="warning" variant="light" size="small">缺道具编号</t-tag></t-tooltip>
            </template>
            <template #op="{ rowIndex }">
              <div class="ops">
                <t-button size="small" variant="text" shape="square" :disabled="rowIndex === 0" title="上移" @click="move(rowIndex, -1)"><template #icon><arrow-up-icon /></template></t-button>
                <t-button size="small" variant="text" shape="square" :disabled="rowIndex === pk.length - 1" title="下移" @click="move(rowIndex, 1)"><template #icon><arrow-down-icon /></template></t-button>
                <t-button size="small" variant="text" theme="danger" :disabled="pk.length <= 1" @click="remove(rowIndex)">删除</t-button>
              </div>
            </template>
          </t-table>
          <t-button v-if="admin" class="mt" variant="dashed" :disabled="pk.length >= 8" @click="addTier">+ 新增档位</t-button>
          <p class="muted small mt">「缺道具编号」：充值走虚拟支付时，每档都要在微信后台建好道具并把编号填在这里，否则这一档用户买不了。</p>
        </div>
      </div>

      <div class="card">
        <t-collapse :default-value="[]" borderless>
          <t-collapse-panel value="ch" header="支付方式与计费口径（技术设置，一般不用改）">
            <div class="kv-grid">
              <div v-for="k in RECHARGE_KEYS" :key="k" class="field">
                <div class="label">{{ FIELDS[k].label }}</div>
                <div class="ctl"><pick v-model="d[k]" :options="RECHARGE_CHANNELS" :ro="!admin" /></div>
              </div>
              <div v-for="k in EVIDENCE_KEYS" :key="k" class="field">
                <div class="label">{{ FIELDS[k].label }}</div>
                <div class="ctl"><pick v-model="d[k]" :options="EVIDENCE_CHANNELS" :ro="!admin" /></div>
              </div>
              <div class="field">
                <div class="label">取证超时自动退款<span class="hint">超过有效期仍未交付时自动退</span></div>
                <div class="ctl"><t-switch v-if="admin" v-model="d.evidence_auto_refund" :label="['开', '关']" /><span v-else class="ro-value">{{ d.evidence_auto_refund ? '开启' : '关闭' }}</span></div>
              </div>
              <div class="field">
                <div class="label">取证虚拟支付道具编号<span class="hint">取证走虚拟支付时必填</span></div>
                <div class="ctl"><t-input v-if="admin" v-model="d.evidence_xpay_product_id" placeholder="未填写" style="width: 200px" /><span v-else class="ro-value">{{ d.evidence_xpay_product_id || '未填写' }}</span></div>
              </div>
              <div class="field">
                <div class="label">解锁有效范围</div>
                <div class="ctl"><pick v-model="d.unlock_scope" :options="UNLOCK_SCOPE" :ro="!admin" /></div>
              </div>
              <div class="field">
                <div class="label">获取来源计价</div>
                <div class="ctl"><pick v-model="d.source_mode" :options="SOURCE_MODE" :ro="!admin" /></div>
              </div>
            </div>
          </t-collapse-panel>
        </t-collapse>
      </div>

      <div class="card">
        <h2>变更历史</h2>
        <div v-if="!hist.length" class="muted">还没有修改记录</div>
        <div v-for="(h, i) in hist" :key="i" class="hrow">
          <div class="muted small">{{ time(h.created_at) }} · {{ h.created_by || '系统' }}</div>
          <div v-if="h.changes.length"><div v-for="(c, j) in h.changes" :key="j">{{ c.label }}：{{ c.before }} → {{ c.after }}</div></div>
          <div v-else class="muted">首次保存</div>
        </div>
      </div>

      <div v-if="admin" class="savebar">
        <span class="count">{{ changes.length ? `已修改 ${changes.length} 项，还没保存` : '没有未保存的修改' }}</span>
        <t-button variant="outline" :disabled="!changes.length" @click="discard">放弃修改</t-button>
        <t-button theme="primary" :disabled="!changes.length" @click="review">保存</t-button>
      </div>
    </template>

    <t-dialog v-model:visible="confirmOpen" header="确认保存以下修改" width="680px" :confirm-btn="{ content: '确认保存', loading: saving }" @confirm="save">
      <t-table row-key="label" size="small" :data="changes" :columns="diffCols" bordered />
      <p class="muted small mt">保存后立即生效，只影响之后的新订单。本次修改会记入变更历史和操作日志。</p>
    </t-dialog>
  </div>
</template>

<script setup>
import { computed, defineComponent, h, onMounted, ref } from 'vue';
import { MessagePlugin, InputNumber, Select } from 'tdesign-vue-next';
import { ArrowDownIcon, ArrowUpIcon } from 'tdesign-icons-vue-next';
import { call, isAdmin } from '../api.js';
import { EVIDENCE_CHANNELS, RECHARGE_CHANNELS, SOURCE_MODE, UNLOCK_SCOPE, optionLabel } from '../dict.js';
import { time, yuan } from '../format.js';
import { loadPricing, pricing } from '../components/pricing.js';
import { FIELDS, TIER, diff, zheOf, zheText } from './price.js';

// Small read-or-edit controls so support sees plain text, never an input.
const Num = defineComponent({
  props: { modelValue: Number, ro: Boolean, min: Number, width: { type: Number, default: 120 } },
  emits: ['update:modelValue'],
  setup(p, { emit }) {
    return () => (p.ro ? h('span', { class: 'ro-value' }, String(p.modelValue))
      : h(InputNumber, { modelValue: p.modelValue, min: p.min, decimalPlaces: 0, theme: 'normal', style: { width: p.width + 'px' }, 'onUpdate:modelValue': (v) => emit('update:modelValue', v) }));
  },
});
const Pick = defineComponent({
  props: { modelValue: String, ro: Boolean, options: Array },
  emits: ['update:modelValue'],
  setup(p, { emit }) {
    return () => (p.ro ? h('span', { class: 'ro-value' }, optionLabel(p.options, p.modelValue))
      : h(Select, { modelValue: p.modelValue, options: p.options, style: { width: '180px' }, 'onUpdate:modelValue': (v) => emit('update:modelValue', v) }));
  },
});

const admin = computed(() => isAdmin());
const RECHARGE_KEYS = ['recharge_channel_ios', 'recharge_channel_android', 'recharge_channel'];
const EVIDENCE_KEYS = ['evidence_channel_ios', 'evidence_channel_android', 'evidence_channel'];
const ZHE = [10, 9.5, 9, 8.5, 8, 7.5, 7, 6.5, 6, 5.5, 5].map((z) => ({ value: z, label: zheText(z) }));
const d = ref(null);
const pk = ref([]);
const confirmOpen = ref(false);
const saving = ref(false);

const beanYuan = computed({ get: () => d.value.bean_price_fen / 100, set: (v) => (d.value.bean_price_fen = Math.round(Number(v) * 100)) });
const evidenceYuan = computed({ get: () => d.value.evidence_fen / 100, set: (v) => (d.value.evidence_fen = Math.round(Number(v) * 100)) });
const discountZhe = computed({ get: () => Math.round(d.value.source_discount_rate * 100) / 10, set: (z) => (d.value.source_discount_rate = Math.round(z * 10) / 100) });
const amountOf = (p) => Math.round((Number(p.beans) || 0) * d.value.bean_price_fen * (p.zhe / 10));
const perBean = (p) => (p.beans ? (amountOf(p) / p.beans / 100).toFixed(2) : '—');
const evidenceUses = (ch) => d.value.evidence_channel_ios === ch || d.value.evidence_channel_android === ch;
const mismatch = computed(() => {
  const value = d.value.evidence_price_beans * d.value.bean_price_fen;
  if (value === d.value.evidence_fen) return '';
  return `扣豆价 ${d.value.evidence_price_beans} 豆 × 豆单价 ${d.value.bean_price_fen / 100} 元 = ${value / 100} 元，微信支付价是 ${d.value.evidence_fen / 100} 元，两者不一致。这里照实显示，以哪个为准待定。`;
});
function sellable(p) {
  const xpay = RECHARGE_KEYS.filter((k) => d.value[k] === 'xpay');
  if (!xpay.length || p.xpay_product_id) return { ok: true };
  const who = xpay.map((k) => (k.endsWith('ios') ? '苹果' : k.endsWith('android') ? '安卓' : '未识别系统的')).join('、');
  return { ok: false, why: `充值走虚拟支付，没填道具编号时${who}用户买不了这一档` };
}

const pkCols = computed(() => [
  { colKey: 'tier', title: '档位', width: 56 },
  { colKey: 'title', title: '展示名', width: 120 },
  { colKey: 'beans', title: '豆数', width: 110 },
  { colKey: 'zhe', title: '折扣', width: 110 },
  { colKey: 'pay', title: '用户实付', width: 130 },
  { colKey: 'xpay', title: '虚拟支付道具编号', width: 160 },
  { colKey: 'state', title: '状态', width: 100 },
  ...(admin.value ? [{ colKey: 'op', title: '操作', width: 130 }] : []),
]);
const diffCols = [
  { colKey: 'label', title: '项目', width: 180 },
  { colKey: 'before', title: '原值' },
  { colKey: 'after', title: '新值' },
];

function init(v) {
  d.value = JSON.parse(JSON.stringify(v));
  pk.value = (v.packages || []).map((p) => ({ ...p, title: p.title || '', xpay_product_id: p.xpay_product_id || '', zhe: zheOf(p, v.bean_price_fen) }));
}
function draft() {
  const out = JSON.parse(JSON.stringify(d.value));
  out.packages = pk.value.map((p) => {
    const { zhe, ...rest } = p;
    return { ...rest, kind: rest.kind || 'beans', beans: Number(rest.beans), title: rest.title || rest.beans + ' 豆', amount_fen: amountOf(p) };
  });
  // Unchanged tiers keep their exact stored amount (avoid rounding noise).
  out.packages.forEach((p, i) => {
    const old = (pricing.value.packages || []).find((x) => x.id === p.id);
    if (old && old.beans === p.beans && pricing.value.bean_price_fen === out.bean_price_fen && Math.abs(zheOf(old, pricing.value.bean_price_fen) - pk.value[i].zhe) < 1e-9) p.amount_fen = old.amount_fen;
    if (old && !old.title && p.title === p.beans + ' 豆') p.title = old.title;
  });
  return out;
}
const changes = computed(() => (d.value && pricing.value ? diff(pricing.value, draft()) : []));
const hist = computed(() => {
  const list = pricing.history || [];
  return list.slice(0, 8).map((h, i) => ({ ...h, changes: list[i + 1] ? diff(list[i + 1].value, h.value) : [] }));
});

function move(i, dir) { const a = pk.value; [a[i], a[i + dir]] = [a[i + dir], a[i]]; }
function remove(i) { pk.value.splice(i, 1); }
function addTier() {
  const top = Math.max(0, ...pk.value.map((p) => Number(p.beans) || 0));
  pk.value.push({ id: 'p' + Date.now().toString(36), kind: 'beans', beans: top ? top * 2 : 10, title: '', xpay_product_id: '', zhe: 10 });
}
const discard = () => init(pricing.value);

function review() {
  if (pk.value.some((p) => !p.beans || p.beans < 1)) return MessagePlugin.warning('每档豆数至少 1');
  if (new Set(pk.value.map((p) => p.beans)).size !== pk.value.length) return MessagePlugin.warning('有两档豆数相同，请调整');
  if (pk.value.length > 8) return MessagePlugin.warning('最多 8 档');
  confirmOpen.value = true;
}
async function save() {
  const next = draft();
  const payload = {};
  Object.keys(next).forEach((k) => { if (JSON.stringify(next[k]) !== JSON.stringify(pricing.value[k])) payload[k] = next[k]; });
  saving.value = true;
  try {
    await call('/config/pricing', { method: 'PUT', json: { changes: payload } });
    MessagePlugin.success('价格已保存');
    confirmOpen.value = false;
    init(await loadPricing(true));
  } catch (e) { MessagePlugin.error(e.message); } finally { saving.value = false; }
}

onMounted(async () => {
  try { init(await loadPricing(true)); } catch (e) { MessagePlugin.error(e.message); }
});
</script>

<style scoped>
.stack .card { margin-bottom: 16px; }
.mt { margin-top: 16px; }
.small { font-size: 12px; font-weight: 400; }
.gap { margin-left: 6px; }
.ops { display: flex; gap: 2px; align-items: center; }
.hrow { padding: 8px 0; border-bottom: 1px solid var(--td-component-stroke); line-height: 1.7; }
.hrow:last-child { border-bottom: 0; }
</style>
