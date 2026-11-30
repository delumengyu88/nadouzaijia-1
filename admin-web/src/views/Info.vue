<template>
  <div class="page">
    <div class="page-head"><h1>数据说明</h1><span class="sub">{{ d ? `数字来自生产库，统计于 ${time(d.generated_at)}（北京时间），5 分钟内重复打开用缓存。` : '' }}</span>
      <span style="flex: 1" /><t-button variant="outline" :loading="loading" @click="load(true)">重新统计</t-button></div>
    <template v-if="d">
      <div class="grid">
        <div class="card stat" :title="num(d.listings_visible)"><div class="label">「节目 × 平台」在架记录</div><b>{{ wan(d.listings_visible) }}</b></div>
        <div class="card stat" :title="num(d.programs)"><div class="label">节目</div><b>{{ wan(d.programs) }}</b></div>
        <div class="card stat"><div class="label">平台</div><b>{{ num(d.platforms) }}</b></div>
        <div class="card stat"><div class="label">检测任务</div><b>{{ num(d.tasks) }}</b></div>
        <div class="card stat"><div class="label">检测起始</div><b>{{ (d.detect_since || '—').slice(0, 7) }}</b></div>
        <div class="card stat"><div class="label">数据更新至</div><b>{{ d.data_updated_to || '—' }}</b></div>
      </div>
      <div class="card">
        <h2>五类平台分布与截图覆盖</h2>
        <t-table row-key="type" :data="typeRows" :columns="typeCols" size="small" table-layout="fixed">
          <template #cover="{ row }"><t-progress :percentage="row.pct" size="small" class="cover-bar" /></template>
        </t-table>
        <p class="muted small">一条记录 = 一个节目在一个平台上被检测到在架。平台只归五类：有线 / IPTV / OTT / APP / 小程序；归不了的进「待分类」，人工归类后才对外。</p>
      </div>
      <div class="card">
        <t-collapse :default-value="['1']" borderless expand-mutex>
          <t-collapse-panel value="1" header="1 · 数据从哪来">
            <p>在架数据来自「视频消消乐」对各平台菜单的录屏和截图检测。检测结果经过延迟、复核后进入那豆在架自己的数据库，再供小程序检索和交付。那豆只读检测方导出的文件，不改对方的规则和数据。</p>
          </t-collapse-panel>
          <t-collapse-panel value="2" header="2 · 入库规则">
            <ol><li>只用已完成的检测任务，测试任务不入库。</li>
              <li>上架日期优先取录屏文件名上的日期；文件名没有日期时，用该次检测的完成时间。</li>
              <li>过滤识别错误：把平台名、导航文字当成节目名的，以及停用词，一律去掉（黑名单在「数据入库 → 数据配置」维护）。</li>
              <li>平台归入五类，归不了的进「待分类」。</li></ol>
          </t-collapse-panel>
          <t-collapse-panel value="3" header="3 · 去重">
            <ol><li>唯一键是「节目 + 平台」。同一节目在同一平台多次检测只保留一条，记最早和最近一次日期；「近 N 个月内」按最近一次算。</li>
              <li>节目名先归一（去空格、书名号，统一全角半角），英文名、又名合并到正名。</li>
              <li>增量按同一规则合并，只更新日期和截图，不产生重复记录。</li></ol>
          </t-collapse-panel>
          <t-collapse-panel value="4" header="4 · 怎样更新">
            <ol><li>每天自动同步一次，按任务完成时间接着上一次成功批次往后取。</li>
              <li>校验不通过（文件没更新、行数异常、格式不对）整批跳过，线上继续用上一批数据；失败会显示在「工作台」和「数据入库」。</li>
              <li>需要全量对账时由技术手动跑一次全量；源数据里已经没有的记录标为下架，不删除。</li>
              <li>小程序首页显示「数据更新至 {{ d.data_updated_to || '某日' }}」；列表里的上架时间只显示「近 N 个月内」。</li></ol>
            <p class="muted">{{ lastText }}</p>
          </t-collapse-panel>
          <t-collapse-panel value="5" header="5 · 维权片单">
            <p>维权片单共 <b>{{ num(d.rights_titles) }}</b> 部。命中的记录照常入库，但<b>{{ d.rights_action === 'exclude' ? '不公开' : `延迟 ${d.delay_days} 天后才公开` }}</b>；未到时间的不出现在搜索结果里，到期自动可见。当前等待公开 <b>{{ num(d.listings_delayed) }}</b> 条。</p>
          </t-collapse-panel>
          <t-collapse-panel value="6" header="6 · 计费口径（以「价格配置」为准）">
            <t-table row-key="a" :data="priceRows" :columns="priceCols" size="small" table-layout="fixed" />
          </t-collapse-panel>
          <t-collapse-panel value="7" header="7 · 片单识别">
            <ol><li>截图和 PDF 交给识别服务（独立部署，只读片名库）；Excel、CSV 和手输的片单由后端直接解析。</li>
              <li>只把<b>一致</b>的片名提供给用户确认并检索；<b>分歧</b>和<b>未识别</b>都按未识别展示，不进入检索。</li>
              <li>源文件保留 30 天，识别结果保留 90 天，到期自动清理。</li></ol>
            <p>识别服务：<b>{{ d.recognize?.service_configured ? '已接入' : '未接入' }}</b>；识别任务 {{ num(d.recognize?.jobs_total) }} 个，已确认 {{ num(d.recognize?.jobs_confirmed) }} 个。</p>
          </t-collapse-panel>
          <t-collapse-panel value="8" header="8 · 使用时请了解">
            <ol><li>检测结果是某一时刻的在架证据，不保证现在仍在架。</li>
              <li>节目名来自画面识别，可能有误。</li>
              <li>截图上的日期可能被伪造或抹掉。正式维权以委托取证的结果为准。</li></ol>
          </t-collapse-panel>
        </t-collapse>
      </div>
    </template>
  </div>
</template>
<script setup>
import { C } from '../components/table.js';
import { computed, onMounted, ref } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { call } from '../api.js';
import { CHANNEL, PLATFORM_TYPES, UNLOCK_SCOPE, optionLabel } from '../dict.js';
import { time } from '../format.js';

const d = ref(null);
const loading = ref(false);
const num = (n) => (n == null ? '—' : Number(n).toLocaleString('zh-CN'));
const wan = (n) => (n == null ? '—' : n >= 10000 ? '约 ' + (n / 10000).toFixed(n >= 1000000 ? 0 : 1).replace(/\.0$/, '') + ' 万' : num(n));
const yuanFen = (fen) => '¥' + (fen / 100).toFixed(fen % 100 ? 2 : 0);
// 覆盖率进度条随列宽伸缩，表格拉宽时不留大块空白
const typeCols = [
  C.tag('type', '类型', 120),
  C.num('n', '在架记录', { width: 160 }),
  C.num('f', '有截图', { width: 160 }),
  C.fixed('cover', '截图覆盖', 400, { className: 'cover-col' }),
];
const typeRows = computed(() => [...PLATFORM_TYPES, '待分类'].filter((t) => t !== '待分类' || (d.value.by_type || {})[t]).map((t) => {
  const n = (d.value.by_type || {})[t] || 0, f = (d.value.frames_by_type || {})[t] || 0;
  return { type: t, n: n ? num(n) : '暂无记录', f: num(f), pct: n ? Math.round((f / n) * 1000) / 10 : 0 };
}));
const lastText = computed(() => (d.value.last_import ? `最近一次成功入库：${time(d.value.last_import.finished_at)}，新增 ${num(d.value.last_import.rows_new)}、更新 ${num(d.value.last_import.rows_updated)}。` : '还没有成功的入库批次。'));
const priceCols = [C.tag('a', '动作', 120), C.wrap('b', '计费', 220), C.wrap('c', '说明', 420)];
const priceRows = computed(() => {
  const p = d.value.pricing || {};
  const evBeans = p.evidence_channel_ios === 'beans' && p.evidence_channel_android === 'beans';
  return [
    { a: '搜索', b: '免费', c: '按片单或节目名匹配。' },
    { a: '解锁', b: `每个节目 ${p.unlock_beans} 豆`, c: optionLabel(UNLOCK_SCOPE, p.unlock_scope) },
    { a: '获取来源', b: `每条 ${p.source_beans} 豆`, c: `按「节目 × 平台」计；同一平台 ${p.source_discount_min_programs} 个及以上节目打 ${Math.round(p.source_discount_rate * 100) / 10} 折。` },
    { a: '委托取证', b: evBeans ? `每条 ${p.evidence_price_beans} 豆` : `每条 ${yuanFen(p.evidence_fen || 0)}（${CHANNEL[p.evidence_channel_ios] || '微信支付'}）`, c: '交付网盘链接、提取码和 PDF；取不回的全额退款。' },
    { a: '充值', b: `1 豆 = ${yuanFen(p.bean_price_fen || 0)}`, c: `苹果 ${CHANNEL[p.recharge_channel_ios] || '—'}，安卓 ${CHANNEL[p.recharge_channel_android] || '—'}；套餐见「价格配置」。` },
  ];
});
async function load(refresh) {
  loading.value = true;
  try { d.value = await call('/data-overview' + (refresh ? '?refresh=true' : '')); } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
onMounted(() => load(false));
</script>
<style scoped>
.grid { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 16px; }
.stat .label { color: var(--td-text-color-secondary); font-size: 13px; margin-bottom: 6px; }
.stat b { font-size: 22px; font-weight: 600; }
.small { font-size: 12px; }
ol { padding-left: 20px; line-height: 1.9; margin: 0; }
p { line-height: 1.8; }
.cover-bar { width: 100%; max-width: 520px; }
</style>
