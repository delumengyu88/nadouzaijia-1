<template>
  <div class="page">
    <div class="page-head">
      <h1>订单</h1>
      <span class="sub">{{ NOTE[kind] }}</span>
    </div>

    <t-tabs :value="kind" @change="switchKind">
      <t-tab-panel v-for="k in KINDS" :key="k" :value="k">
        <template #label>
          {{ KIND[k] }}
          <span v-if="open[k]" class="badge" :title="'待处理 ' + open[k] + ' 单'">{{ open[k] }}</span>
        </template>
      </t-tab-panel>
    </t-tabs>

    <div ref="card" class="card">
      <div class="filters">
        <t-input v-model="f.q" clearable :placeholder="kind === 'recharge' || kind === 'unlock' ? '订单号 / 昵称' : '订单号 / 昵称 / 手机 / 微信 / 节目名'" style="width: 300px" @enter="search">
          <template #prefix-icon><search-icon /></template>
        </t-input>
        <t-select v-model="f.status" clearable placeholder="全部状态" style="width: 140px" :options="statusOptions" />
        <t-select v-if="channelOptions.length > 1" v-model="f.channel" clearable placeholder="全部支付方式" style="width: 150px" :options="channelOptions" />
        <t-date-range-picker v-model="f.days" clearable :placeholder="['下单开始日', '下单结束日']" style="width: 280px" />
        <t-button theme="primary" @click="search">查询</t-button>
        <t-button variant="outline" @click="reset">重置</t-button>
        <!-- 4.0.9：「全部」「获取来源」「委托取证」可打开「含未付款」，默认关（不含待支付、已关闭的来源/取证单）。 -->
        <label v-if="UNPAID_SWITCH_KINDS.includes(kind)" class="unpaid-switch">
          <t-switch v-model="includeUnpaid" size="small" @change="search" />含未付款
        </label>
        <t-tag v-if="kind === 'evidence' && overdue" theme="danger" variant="light" class="clickable" @click="onlyLate = !onlyLate">
          {{ overdue }} 单已超时 / 快超时{{ onlyLate ? '（只看这些）' : '' }}
        </t-tag>
        <span style="flex: 1" />
        <t-button v-if="admin" variant="outline" @click="exportCsv">
          <template #icon><download-icon /></template>导出当前筛选结果
        </t-button>
      </div>

      <t-table
        row-key="order_no"
        :data="shownRows"
        :columns="columns"
        :loading="loading"
        table-layout="fixed"
        hover
        size="medium"
        :empty="'没有符合条件的订单'"
      >
        <template #order_no="{ row }"><order-no :no="row.order_no" /></template>
        <template #kind="{ row }"><t-tag variant="light" size="small" :theme="KIND_THEME[row.kind] || 'default'">{{ KIND[row.kind] || row.kind }}</t-tag></template>
        <template #user="{ row }">
          <cell-text :text="userLabel({ display_name: row.display_name, id: row.user_id })" cls="cell-link" @click="openUser(row.user_id)" />
          <template v-if="row.kind === 'evidence' || row.kind === 'source'">
            <span v-if="!row.contact_phone && !row.contact_wechat" class="sub-line muted">未留联系方式</span>
            <span v-if="row.contact_phone" class="sub-line">手机 {{ maskPhone(row.contact_phone) }}</span>
            <cell-text v-if="row.contact_wechat" :text="'微信 ' + row.contact_wechat" cls="sub-line" />
          </template>
        </template>
        <template #content="{ row }">
          <cell-text :text="contentText(row)" />
        </template>
        <template #paid="{ row }">
          <b>{{ paid(row).main }}</b><span v-if="paid(row).sub" class="sub-line">{{ paid(row).sub }}</span>
          <span v-if="row.kind !== 'unlock'" class="sub-line">{{ CHANNEL[row.channel] || '其他' }}</span>
        </template>
        <template #created_at="{ row }">{{ time(row.created_at).slice(0, 10) }}<span class="sub-line">{{ time(row.created_at).slice(11) }}</span></template>
        <template #status="{ row }">
          <status-tag :status="row.status" />
          <cell-text v-if="late[row.order_no]" :text="late[row.order_no]" cls="sub-line danger" />
          <span v-else-if="hasDeliver(row)" class="sub-line">交付物 {{ deliverCount(row) }}/2</span>
        </template>
        <template #op="{ row }">
          <div class="ops">
            <t-button size="small" :theme="primary(row).theme" :variant="primary(row).variant" @click="act(primary(row).key, row)">{{ primary(row).label }}</t-button>
            <t-dropdown v-if="more(row).length" :options="more(row)" trigger="click" @click="(it) => act(it.value, row)">
              <t-button size="small" variant="text">更多<template #suffix><chevron-down-icon /></template></t-button>
            </t-dropdown>
          </div>
        </template>
      </t-table>
      <t-pagination v-model:current="page" v-model:page-size="size" :total="total" :page-size-options="[20, 50, 100]" class="pager" show-jumper @change="load" />
    </div>

    <order-drawer v-model:visible="drawer" :order-no="current" @changed="load" @upload="openUpload" @miss="askMiss" @source-refund="askSource" @close-order="askClose" @user="openUser" />
    <t-dialog v-model:visible="missDlg.open" header="确认退款？" :confirm-btn="{ content: '确认并退款', theme: 'danger', loading: missDlg.saving, disabled: missDlg.saving }" @confirm="doMiss">
      <p v-if="missDlg.order">订单 {{ missDlg.order.order_no }}：{{ contentText(missDlg.order) }}。此操作不可撤销。</p>
      <t-radio-group v-model="missDlg.mode">
        <t-radio value="fee">{{ missFeeLabel }}</t-radio>
        <t-radio value="full">全额退款</t-radio>
      </t-radio-group>
      <p class="miss-note">{{ missText }}</p>
      <t-input v-if="missDlg.mode === 'full'" v-model="missDlg.reason" placeholder="原因，至少 2 个字" />
    </t-dialog>
    <t-dialog v-model:visible="srcDlg.open" header="确认退款？" :confirm-btn="{ content: '确认并退款', theme: 'danger', loading: srcDlg.saving, disabled: srcDlg.saving }" @confirm="doSource">
      <p v-if="srcDlg.order">订单 {{ srcDlg.order.order_no }} 实付 {{ yuanTrim(srcDlg.order.amount_fen) }}，将全额原路退回微信。此操作不可撤销。</p>
      <p v-if="srcDlg.order && srcDlg.order.status === 'done'">该订单已交付来源，退款后客户已获取的内容不收回。</p>
      <t-input v-model="srcDlg.reason" placeholder="原因，至少 2 个字" />
    </t-dialog>
    <upload-dialog v-model:visible="uploading" :order-no="current" @saved="afterChange" />
    <user-drawer v-model:visible="userOpen" :user-id="userId" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue';
import { useRoute } from 'vue-router';
import { DialogPlugin, MessagePlugin } from 'tdesign-vue-next';
import { ChevronDownIcon, DownloadIcon, SearchIcon } from 'tdesign-icons-vue-next';
import { V3, call, isAdmin, qs } from '../api.js';
import { CHANNEL, KIND, KIND_CHANNELS, KIND_STATUSES, STATUS } from '../dict.js';
import { maskPhone, time, userLabel, yuanTrim } from '../format.js';
import { loadPricing, packageTitle } from '../components/pricing.js';
import { paid } from '../components/money.js';
import { C, MORE, W, keepVisible } from '../components/table.js';
import OrderNo from '../components/OrderNo.vue';
import StatusTag from '../components/StatusTag.vue';
import OrderDrawer from '../components/OrderDrawer.vue';
import UploadDialog from '../components/UploadDialog.vue';
import UserDrawer from '../components/UserDrawer.vue';

const KINDS = ['all', 'evidence', 'source', 'unlock', 'recharge'];
const UNPAID_SWITCH_KINDS = ['all', 'evidence', 'source'];
const KIND_THEME = { evidence: 'warning', source: 'primary', unlock: 'success', recharge: 'default' };
const NOTE = {
  all: '四类订单合在一起，按下单时间从新到旧排列。默认不含未付款、已关闭的获取来源和委托取证单，打开「含未付款」可一起看。',
  evidence: '接单后上传网盘链接和 PDF 才能完成；取证失败时点「取证失败并退款」，默认扣该订单记下的失败扣款，其余原路退回，也可以改成全额退款。',
  source: '接单后上传网盘链接和 PDF 才能完成。交付前和已交付都可以全额退实付；已交付的退款不收回客户已经拿到的内容。',
  unlock: '用户解锁节目的记录，每个节目扣灵石，即时生效，无需处理。',
  recharge: '购买灵石和灵石套餐的记录，支付成功即到账。',
};
const admin = computed(() => isAdmin());
const route = useRoute();
const kind = ref(KINDS.includes(route.query.kind) ? route.query.kind : 'all');
const f = reactive({ q: '', status: '', channel: '', days: [] });
const page = ref(1);
const size = ref(20);
const total = ref(0);
const rows = ref([]);
const loading = ref(false);
const open = ref({});
const late = ref({});
const overdue = ref(0);
const onlyLate = ref(false);
const includeUnpaid = ref(false);
const drawer = ref(false);
const uploading = ref(false);
const current = ref('');
const userOpen = ref(false);
const userId = ref('');

const statusOptions = computed(() => {
  const k = kind.value;
  const list = k === 'all' ? [...new Set(Object.values(KIND_STATUSES).flat())] : KIND_STATUSES[k];
  return list.map((s) => ({ value: s, label: STATUS[s] }));
});
const channelOptions = computed(() => {
  const k = kind.value;
  const list = k === 'all' ? [...new Set(Object.values(KIND_CHANNELS).flat())] : KIND_CHANNELS[k];
  return list.map((c) => ({ value: c, label: CHANNEL[c] }));
});
const shownRows = computed(() => (onlyLate.value ? rows.value.filter((r) => late.value[r.order_no]) : rows.value));

const columns = computed(() => {
  const k = kind.value;
  const all = k === 'all';
  const service = k === 'evidence' || k === 'source';
  // 操作列宽按这一页可能出现的按钮组合算：取证/来源最宽是「上传交付物 + 更多」，充值管理员有「查询退款 + 更多」。
  const ops = service ? [['上传交付物', MORE], ['完成交付', MORE]] : k === 'recharge' ? [['查询退款', MORE], ['详情', MORE]] : [['详情']];
  const cols = [
    C.orderNo(),
    ...(all ? [C.text('kind', '类型', 96)] : []),
    C.text('user', service || all ? '用户 · 联系方式' : '用户', W.user),
    C.text('content', service ? '节目 · 平台' : k === 'recharge' ? '商品' : all ? '节目 · 商品' : '节目', 184),
    C.money('paid', k === 'unlock' ? '消耗' : '实付'),
    C.time2('created_at', '下单时间'),
    C.status('status', '状态', k === 'evidence' ? 104 : W.status),
    C.ops('操作', ops),
  ];
  // 1024 等窄屏表格要横向滚动时，收窄「用户」「节目」列，让「实付 / 消耗」列不滚动也完整可见、不被固定的操作列压住。
  return keepVisible(cols, boxWidth.value, 'paid', { user: 140, content: 120 });
});

// 表格可视宽度（卡片内容区宽），窗口或侧栏变化时跟着变。
const card = ref(null);
const boxWidth = ref(0);
let ro = null;
onMounted(() => {
  if (typeof ResizeObserver === 'undefined' || !card.value) return;
  ro = new ResizeObserver((es) => { boxWidth.value = Math.floor(es[0].contentRect.width); });
  ro.observe(card.value);
});
onBeforeUnmount(() => { if (ro) ro.disconnect(); });

function contentText(o) {
  if (o.kind === 'recharge') return o.offer_text || packageTitle(o.package_id || (o.items && o.items[0] && o.items[0].package_id), o);
  if (o.kind === 'evidence' && o.tier_title) return (o.items || []).map((i) => `《${i.program_name}》 · ${i.platform_name || ''}`).join('；') + ` · ${o.tier_title}`;
  return (o.items || [])
    .map((i) => (i.program_name ? `《${i.program_name}》${i.platform_name ? ' · ' + i.platform_name : ''}${i.discounted ? '（折扣）' : ''}` : ''))
    .filter(Boolean).join('；') || '—';
}
const hasDeliver = (o) => (o.kind === 'evidence' || o.kind === 'source') && (o.status === 'accepted' || o.status === 'done');
const deliverCount = (o) => { const d = o.deliverable || {}; return (d.link && d.code ? 1 : 0) + (d.pdf_name ? 1 : 0); };
const ready = (o) => deliverCount(o) === 2;

function primary(o) {
  const service = o.kind === 'evidence' || o.kind === 'source';
  if (service && o.status === 'pending') return { key: 'accept', label: '接单', theme: 'primary', variant: 'base' };
  if (service && o.status === 'accepted') return ready(o)
    ? { key: 'complete', label: '完成交付', theme: 'primary', variant: 'base' }
    : { key: 'upload', label: '上传交付物', theme: 'primary', variant: 'outline' };
  if (o.status === 'refunding' && o.channel === 'jsapi') return { key: 'rsync', label: '查询退款', theme: 'default', variant: 'outline' };
  return { key: 'detail', label: '详情', theme: 'default', variant: 'outline' };
}
function more(o) {
  const p = primary(o).key;
  const list = [];
  if (p !== 'detail') list.push({ content: '查看详情', value: 'detail' });
  if (o.status === 'accepted' && ready(o)) list.push({ content: '重新上传交付物', value: 'upload' });
  if (o.kind === 'evidence' && (o.status === 'pending' || o.status === 'accepted')) list.push({ content: '取证失败并退款', value: 'miss', theme: 'error' });
  if (o.kind === 'source' && ['pending', 'accepted', 'done'].includes(o.status)) list.push({ content: '退款', value: 'source-refund', theme: 'error' });
  if (admin.value && o.status === 'unpaid' && o.channel === 'jsapi') list.push({ content: '关闭订单', value: 'close', theme: 'error' });
  return list;
}

async function act(key, o) {
  current.value = o.order_no;
  if (key === 'detail') { drawer.value = true; return; }
  if (key === 'upload') { uploading.value = true; return; }
  if (key === 'miss') { askMiss(o.order_no); return; }
  if (key === 'source-refund') { askSource(o.order_no); return; }
  if (key === 'close') { askClose(o.order_no); return; }
  try {
    if (key === 'accept') { await call(`/orders/${o.order_no}/accept`, { method: 'POST' }); MessagePlugin.success('已接单'); }
    if (key === 'complete') {
      const ok = await confirm('确认完成交付？', '完成后用户可在小程序里查看网盘链接和 PDF。');
      if (!ok) return;
      await call(`/orders/${o.order_no}/complete`, { method: 'POST' }); MessagePlugin.success('已完成交付');
    }
    if (key === 'rsync') { const r = await call(`/orders/${o.order_no}/refund-sync`, { method: 'POST' }); MessagePlugin.info('当前状态：' + (STATUS[r.status] || '处理中')); }
    load();
  } catch (e) { MessagePlugin.error(e.message); }
}

function confirm(header, body, danger) {
  return new Promise((resolve) => {
    const d = DialogPlugin.confirm({
      header, body, theme: danger ? 'danger' : 'info',
      confirmBtn: { content: danger ? '确认并退款' : '确认', theme: danger ? 'danger' : 'primary' },
      cancelBtn: '取消',
      onConfirm: () => { d.destroy(); resolve(true); },
      onClose: () => { d.destroy(); resolve(false); },
    });
  });
}

const missDlg = reactive({ open: false, order: null, mode: 'fee', reason: '', saving: false });
const srcDlg = reactive({ open: false, order: null, reason: '', saving: false });
let missBusy = false;
let sourceBusy = false;
let closeBusy = false;

function missFee(o) {
  if (!o || o.fail_fee_fen == null) return 0;
  return Math.min(Number(o.fail_fee_fen) || 0, Number(o.amount_fen) || 0);
}
const missFeeLabel = computed(() => {
  const o = missDlg.order;
  if (!o) return '扣失败扣款退余额';
  if (o.channel === 'beans') return `退回全部 ${o.beans || 0} 灵石`;
  return `扣 ${yuanTrim(missFee(o))} 退余额`;
});
const missText = computed(() => {
  const o = missDlg.order;
  if (!o) return '';
  if (o.channel === 'beans') {
    const n = o.beans || 0;
    return missDlg.mode === 'full' ? `全额 ${n} 灵石退回用户灵石余额` : `全部 ${n} 灵石退回用户灵石余额`;
  }
  if (missDlg.mode === 'full') return `全额 ${yuanTrim(o.amount_fen)} 原路退回`;
  const fee = missFee(o);
  const back = Math.max(0, (Number(o.amount_fen) || 0) - fee);
  return `将扣 ${yuanTrim(fee)}，${yuanTrim(back)} 原路退回微信`;
});

async function askMiss(no) {
  missBusy = false;
  missDlg.saving = false;
  try {
    const o = await call('/orders/' + no);
    missDlg.order = o;
    missDlg.mode = 'fee';
    missDlg.reason = '';
    missDlg.open = true;
  } catch (e) { MessagePlugin.error(e.message); }
}

async function doMiss() {
  if (missBusy) return;
  const o = missDlg.order;
  if (!o) return;
  const full = missDlg.mode === 'full';
  const reason = missDlg.reason.trim();
  if (full && reason.length < 2) {
    MessagePlugin.warning('请填写原因（至少 2 个字）');
    return;
  }
  missBusy = true;
  missDlg.saving = true;
  try {
    const json = { confirm: true, full };
    if (full) json.reason = reason;
    await call(`/orders/${o.order_no}/not-retrieved`, { method: 'POST', json });
    MessagePlugin.success(o.channel === 'beans' ? '已退灵石' : '已发起退款');
    missDlg.open = false;
    afterChange();
  } catch (e) {
    MessagePlugin.error(e.message);
    missBusy = false;
    missDlg.saving = false;
  }
}

async function askSource(no) {
  sourceBusy = false;
  srcDlg.saving = false;
  try {
    const o = await call('/orders/' + no);
    srcDlg.order = o;
    srcDlg.reason = '';
    srcDlg.open = true;
  } catch (e) { MessagePlugin.error(e.message); }
}

async function doSource() {
  if (sourceBusy) return;
  const o = srcDlg.order;
  if (!o) return;
  const reason = srcDlg.reason.trim();
  if (reason.length < 2) {
    MessagePlugin.warning('请填写原因（至少 2 个字）');
    return;
  }
  sourceBusy = true;
  srcDlg.saving = true;
  try {
    await call(`/orders/${o.order_no}/source-refund`, { method: 'POST', json: { confirm: true, reason } });
    MessagePlugin.success('已发起退款');
    srcDlg.open = false;
    afterChange();
  } catch (e) {
    MessagePlugin.error(e.message);
    sourceBusy = false;
    srcDlg.saving = false;
  }
}

function askClose(no) {
  if (closeBusy) return;
  closeBusy = true;
  let started = false;
  const confirmBtn = { content: '查询并关单', theme: 'danger', loading: false, disabled: false };
  const d = DialogPlugin.confirm({
    header: '确认关闭这笔待支付订单？',
    body: `订单 ${no}。会先向微信查询：确认未支付才在微信侧关单，再把这里改为「已关闭」；如果微信显示已支付，会按支付成功入账，不会关单。操作记入日志。`,
    theme: 'warning',
    confirmBtn,
    cancelBtn: '取消',
    closeOnOverlayClick: false,
    onConfirm: () => {
      if (started) return;
      started = true;
      d.update({ confirmBtn: { content: '查询并关单', theme: 'danger', loading: true, disabled: true } });
      call(`/orders/${no}/close`, { method: 'POST', json: { confirm: true, reason: '后台关单' } }).then((r) => {
        if (r.outcome === 'closed') MessagePlugin.success('已关闭（微信侧已同步关单）');
        else MessagePlugin.warning('微信显示这笔订单已支付，已按支付成功入账，没有关单');
        closeBusy = false;
        d.destroy();
        afterChange();
      }, (e) => {
        MessagePlugin.error(e.message);
        started = false;
        d.update({ confirmBtn: { content: '查询并关单', theme: 'danger', loading: false, disabled: false } });
      });
    },
    onClose: () => {
      if (started) return;
      closeBusy = false;
      d.destroy();
    },
  });
}

const openUpload = (no) => { current.value = no; uploading.value = true; };
const openUser = (id) => { userId.value = id; userOpen.value = true; };
function afterChange() { load(); if (drawer.value) { const n = current.value; current.value = ''; setTimeout(() => (current.value = n)); } }

function filters() {
  const [from, to] = f.days || [];
  const base = { kind: kind.value, status: f.status, channel: f.channel, q: f.q.trim(), day_from: from, day_to: to };
  // 只在「全部 / 获取来源 / 委托取证」带上开关；其余标签的请求与 4.0.8 完全一样。
  if (UNPAID_SWITCH_KINDS.includes(kind.value) && includeUnpaid.value) base.include_unpaid = true;
  return base;
}
async function load() {
  loading.value = true;
  try {
    const data = await call('/orders?' + qs({ ...filters(), limit: size.value, offset: (page.value - 1) * size.value }));
    rows.value = data.items;
    total.value = data.total;
  } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
  if (kind.value === 'evidence') loadLate();
  // 订单类型标签上的待处理角标跟着列表一起刷新：接单、完成交付、取证失败退款、关单、上传交付物和抽屉 @changed 都会走 load()。
  loadOpen();
}
async function loadLate() {
  try {
    const d = await call('/orders/evidence-expiring?within_days=7');
    const m = {};
    (d.overdue || []).forEach((o) => (m[o.order_no] = '已超时，' + time(o.deadline_at) + ' 截止'));
    (d.soon || []).forEach((o) => (m[o.order_no] = '快超时，' + time(o.deadline_at) + ' 截止'));
    late.value = m;
    overdue.value = Object.keys(m).length;
  } catch { /* the list still works */ }
}
async function loadOpen() {
  try {
    const o = await call('/overview');
    open.value = o.open_orders || {};
  } catch { /* badges are optional */ }
}
const search = () => { page.value = 1; load(); };
function reset() { Object.assign(f, { q: '', status: '', channel: '', days: [] }); onlyLate.value = false; search(); }
function switchKind(k) { kind.value = k; f.status = ''; f.channel = ''; onlyLate.value = false; search(); }
function exportCsv() {
  location.href = V3 + '/orders/export?' + qs(filters());
  MessagePlugin.info('正在导出当前筛选结果，本次导出会记入日志');
}

onMounted(async () => {
  await loadPricing().catch(() => null);
  load();
});
</script>

<style scoped>
.badge { margin-left: 6px; display: inline-block; min-width: 18px; height: 18px; line-height: 18px; padding: 0 5px; border-radius: 9px; background: var(--td-error-color); color: #fff; font-size: 12px; text-align: center; box-sizing: border-box; }
.pager { margin-top: 16px; }
.unpaid-switch { display: inline-flex; align-items: center; gap: 6px; font-size: 14px; white-space: nowrap; }
.miss-note { margin: 12px 0; }
.danger { color: var(--td-error-color); }
.clickable { cursor: pointer; }
:deep(.t-tabs__nav-item) { font-size: 14px; }
:deep(.t-tabs) { margin-bottom: 12px; background: transparent; }
:deep(.t-tabs__header) { background: transparent; }
</style>
