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
          <h2>灵石 <span class="muted small">1 灵石解锁 1 个节目的检索结果；用户按颗买，可加减数量</span></h2>
          <div class="kv-grid">
            <div class="field">
              <div class="label">灵石单价<span class="hint">用户实付 = 单价 × 数量</span></div>
              <div class="ctl"><yuan-input v-model="d.gem_fen" :ro="!admin" /><span class="unit">元 / 颗</span></div>
            </div>
            <div class="field">
              <div class="label">单次最多买</div>
              <div class="ctl"><num v-model="d.gem_max_qty" :ro="!admin" :min="1" :width="100" /><span class="unit">颗</span></div>
            </div>
            <div class="field">
              <div class="label">解锁<span class="hint">每个节目扣的灵石数</span></div>
              <div class="ctl"><num v-model="d.unlock_beans" :ro="!admin" :min="1" :width="100" /><span class="unit">灵石 / 节目</span></div>
            </div>
            <div class="field">
              <div class="label">单颗道具编号<span class="hint">虚拟支付按单价 × 数量。同一个编号苹果、安卓通用</span></div>
              <div class="ctl"><text-input v-model="d.gem_xpay_product_id" :ro="!admin" /></div>
            </div>
          </div>
        </div>

        <div class="card">
          <h2>灵石套餐 <span class="muted small">一次买固定颗数，长期有效。没有天数、查看次数、下载次数</span></h2>
          <t-table row-key="id" :data="d.gem_packages" :columns="packCols" size="medium" table-layout="fixed">
            <template #id="{ row }"><text-input v-model="row.id" :ro="!admin" :width="90" /></template>
            <template #title="{ row }"><text-input v-model="row.title" :ro="!admin" :width="110" /></template>
            <template #beans="{ row }"><num v-model="row.beans" :ro="!admin" :min="1" :width="80" /></template>
            <template #amount="{ row }"><yuan-input v-model="row.amount_fen" :ro="!admin" :width="120" /></template>
            <template #sale="{ row }"><t-switch v-if="admin" v-model="row.on_sale" /><span v-else>{{ row.on_sale === false ? '下架' : '在售' }}</span></template>
            <template #xpay="{ row }"><text-input v-model="row.xpay_product_id" :ro="!admin" :width="140" /></template>
            <template #op="{ rowIndex }"><t-button v-if="admin" size="small" variant="text" theme="danger" @click="d.gem_packages.splice(rowIndex, 1)">删除</t-button></template>
          </t-table>
          <t-button v-if="admin" class="mt" variant="dashed" :disabled="d.gem_packages.length >= 8" @click="addPack">+ 新增套餐</t-button>
        </div>

        <div class="card">
          <h2>查看来源 <span class="muted small">只走微信支付，灵石不能抵；查不到来源不退</span></h2>
          <div class="kv-grid">
            <div class="field">
              <div class="label">单条<span class="hint">同一平台一条记录</span></div>
              <div class="ctl"><yuan-input v-model="d.source_unit_fen" :ro="!admin" /><span class="unit">元 / 条</span></div>
            </div>
            <div class="field">
              <div class="label">同平台第 2 条起<span class="hint">第 1 条按上面的单价，从第 2 条起每条按这个价，可以填 99.5</span></div>
              <div class="ctl">
                <yuan-input v-model="d.source_bulk_fen" :ro="!admin" /><span class="unit">元 / 条，起点</span>
                <num v-model="d.source_bulk_min" :ro="!admin" :min="2" :width="80" /><span class="unit">条</span>
              </div>
            </div>
          </div>
        </div>

        <div class="card">
          <h2>委托取证 <span class="muted small">只走微信支付。失败只指平台已下架、无法完成录屏公证，扣下面的金额，其余原路退回。超时按实际档退差价，超过 168 小时按一周档，一周档不退</span></h2>
          <t-table row-key="id" :data="d.evidence_tiers" :columns="evCols" size="medium" table-layout="fixed">
            <template #id="{ row }"><b>{{ row.id }}</b></template>
            <template #title="{ row }"><text-input v-model="row.title" :ro="!admin" :width="150" /></template>
            <template #hours="{ row }"><num v-model="row.hours" :ro="!admin" :min="1" :width="90" /></template>
            <template #amount="{ row }"><yuan-input v-model="row.amount_fen" :ro="!admin" :width="120" /></template>
            <template #def="{ row }"><t-radio v-if="admin" :checked="d.evidence_default_tier === row.id" @change="d.evidence_default_tier = row.id">默认</t-radio><t-tag v-else-if="d.evidence_default_tier === row.id" size="small" theme="primary" variant="light">默认</t-tag></template>
            <template #op="{ row, rowIndex }"><t-button v-if="admin" size="small" variant="text" theme="danger" :disabled="d.evidence_tiers.length <= 1 || d.evidence_default_tier === row.id" @click="d.evidence_tiers.splice(rowIndex, 1)">删除</t-button></template>
          </t-table>
          <t-button v-if="admin" class="mt" variant="dashed" :disabled="d.evidence_tiers.length >= 6" @click="addEvidence">+ 新增档位</t-button>
          <div class="kv-grid mt">
            <div class="field">
              <div class="label">取证失败扣款<span class="hint">员工点「未取回」时默认扣这个金额；勾选全额退款时不扣</span></div>
              <div class="ctl"><yuan-input v-model="d.evidence_fail_fee_fen" :ro="!admin" :min="0" /><span class="unit">元</span></div>
            </div>
          </div>
        </div>
      </div>

      <div class="card">
        <t-collapse :default-value="[]" borderless>
          <t-collapse-panel value="ch" header="购买灵石的支付方式（技术设置，一般不用改）">
            <div class="kv-grid">
              <div v-for="k in RECHARGE_KEYS" :key="k" class="field">
                <div class="label">{{ FIELDS[k].label }}</div>
                <div class="ctl"><pick v-model="d[k]" :options="RECHARGE_CHANNELS" :ro="!admin" /></div>
              </div>
            </div>
            <p class="muted small">购买灵石：苹果、安卓都走虚拟支付，同一个道具编号两端通用。查看来源、委托取证暂时维持微信支付。</p>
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
import { MessagePlugin, Input, InputNumber, Select } from 'tdesign-vue-next';
import { call, isAdmin } from '../api.js';
import { RECHARGE_CHANNELS, optionLabel } from '../dict.js';
import { time } from '../format.js';
import { loadPricing, pricing } from '../components/pricing.js';
import { FIELDS, diff } from './price.js';
import { C } from '../components/table.js';

// Small read-or-edit controls so support sees plain text, never an input.
const Num = defineComponent({
  props: { modelValue: Number, ro: Boolean, min: Number, width: { type: Number, default: 120 } },
  emits: ['update:modelValue'],
  setup(p, { emit }) {
    return () => (p.ro ? h('span', { class: 'ro-value' }, String(p.modelValue))
      : h(InputNumber, { modelValue: p.modelValue, min: p.min, decimalPlaces: 0, theme: 'normal', style: { width: p.width + 'px' }, 'onUpdate:modelValue': (v) => emit('update:modelValue', v) }));
  },
});
// Edits yuan, stores an exact integer of fen.
const YuanInput = defineComponent({
  props: { modelValue: Number, ro: Boolean, min: { type: Number, default: 0.01 }, width: { type: Number, default: 120 } },
  emits: ['update:modelValue'],
  setup(p, { emit }) {
    return () => (p.ro ? h('span', { class: 'ro-value' }, (Number(p.modelValue) / 100).toFixed(2).replace(/\.00$/, ''))
      : h(InputNumber, { modelValue: Number(p.modelValue) / 100, min: p.min, decimalPlaces: 2, theme: 'normal', style: { width: p.width + 'px' }, 'onUpdate:modelValue': (v) => emit('update:modelValue', Math.round(Number(v) * 100)) }));
  },
});
const TextInput = defineComponent({
  props: { modelValue: String, ro: Boolean, width: { type: Number, default: 200 } },
  emits: ['update:modelValue'],
  setup(p, { emit }) {
    return () => (p.ro ? h('span', { class: 'ro-value' }, p.modelValue || '未填写')
      : h(Input, { modelValue: p.modelValue, placeholder: '未填写', style: { width: p.width + 'px' }, 'onUpdate:modelValue': (v) => emit('update:modelValue', (v || '').trim()) }));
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
const d = ref(null);
const confirmOpen = ref(false);
const saving = ref(false);

const packCols = computed(() => [
  C.fixed('id', '编号', 110),
  C.fixed('title', '名称', 134),
  C.fixed('beans', '颗数', 100),
  C.fixed('amount', '价格（元）', 144),
  C.fixed('sale', '在售', 72),
  C.fixed('xpay', '虚拟支付道具编号', 164),
  ...(admin.value ? [C.ops('操作', [['删除']])] : []),
]);
const evCols = computed(() => [
  C.fixed('id', '编号', 80),
  C.fixed('title', '名称', 174),
  C.fixed('hours', '时效（小时）', 114),
  C.fixed('amount', '价格（元）', 144),
  C.fixed('def', '默认', 90),
  ...(admin.value ? [C.ops('操作', [['删除']])] : []),
]);
const diffCols = [C.wrap('label', '项目', 180), C.wrap('before', '原值', 220), C.wrap('after', '新值', 220)];

function init(v) {
  const copy = JSON.parse(JSON.stringify(v));
  const fallback = [
    { id: 'basic', title: '基础套餐', beans: 10, amount_fen: 19900, on_sale: true, xpay_product_id: 'nadou_pack_10' },
    { id: 'luxury', title: '豪华套餐', beans: 100, amount_fen: 99900, on_sale: true, xpay_product_id: 'nadou_pack_100' },
  ];
  const rows = copy.gem_packages == null ? fallback : copy.gem_packages;
  copy.gem_packages = rows.map((t) => ({ on_sale: true, xpay_product_id: '', ...t }));
  d.value = copy;
}
const changes = computed(() => (d.value && pricing.value ? diff(pricing.value, d.value) : []));
const hist = computed(() => {
  const list = pricing.history || [];
  return list.slice(0, 8).map((x, i) => ({ ...x, changes: list[i + 1] ? diff(list[i + 1].value, x.value) : [] }));
});
const newId = (prefix, list) => {
  let i = list.length + 1;
  while (list.some((t) => t.id === prefix + i)) i += 1;
  return prefix + i;
};
function addPack() {
  d.value.gem_packages.push({ id: newId('p', d.value.gem_packages), title: '新套餐', beans: 10, amount_fen: 19900, on_sale: true, xpay_product_id: '' });
}
function addEvidence() {
  d.value.evidence_tiers.push({ id: newId('e', d.value.evidence_tiers), title: '新档位', hours: 72, amount_fen: 79900 });
}
const discard = () => init(pricing.value);

function review() {
  if (d.value.gem_packages.some((t) => !t.id || !t.title || !t.beans || !t.amount_fen)) return MessagePlugin.warning('灵石套餐要有编号、名称、颗数和价格');
  if (new Set(d.value.gem_packages.map((t) => t.id)).size !== d.value.gem_packages.length) return MessagePlugin.warning('灵石套餐编号不能重复');
  if (d.value.evidence_tiers.some((t) => !t.title || !t.amount_fen || !t.hours)) return MessagePlugin.warning('取证档位要有名称、时效和价格');
  if (d.value.source_bulk_fen > d.value.source_unit_fen) return MessagePlugin.warning('同平台多条的单价不能高于单条价');
  confirmOpen.value = true;
}
async function save() {
  const payload = {};
  Object.keys(d.value).forEach((k) => { if (JSON.stringify(d.value[k]) !== JSON.stringify(pricing.value[k])) payload[k] = d.value[k]; });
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
.hrow { padding: 8px 0; border-bottom: 1px solid var(--td-component-stroke); line-height: 1.7; }
.hrow:last-child { border-bottom: 0; }
</style>
