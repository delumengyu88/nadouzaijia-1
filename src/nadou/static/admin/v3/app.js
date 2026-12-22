// 小律飞刀 后台 v3 — talks to /api/v1/admin/v3 with the staff session cookie.
const API = '/api/v1/admin/v3';
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const ST = { unpaid: '待支付', paid: '已支付', pending: '待处理', accepted: '已接单', done: '已完成', refunding: '退款中', refunded: '已退款', closed: '已关闭' };
const T = (iso) => (iso ? new Date(iso).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }).slice(0, 16) : '—');
let me = null, kind = 'evidence', page = 0;

const FIELD_ZH = {
  link: '网盘链接', code: '提取码', note: '备注', reason: '原因', confirm: '确认',
  platform_type: '平台类型', status: '状态', delta: '调整灵石数', request_id: '请求编号',
  beans: '灵石数', expected_fen: '金额', changes: '修改内容', username: '账号', password: '密码',
};
function fieldLabel(loc) {
  const parts = Array.isArray(loc) ? loc : [];
  for (let i = parts.length - 1; i >= 0; i--) {
    const p = parts[i];
    if (typeof p === 'string' && p !== 'body' && p !== 'query' && p !== 'path' && p !== 'header')
      return FIELD_ZH[p] || p;
  }
  return '该字段';
}
function formatIssue(item) {
  if (typeof item === 'string') return item;
  if (!item || typeof item !== 'object') return item == null ? '' : String(item);
  const label = fieldLabel(item.loc);
  const type = item.type || '';
  if (type === 'missing') return '请填写' + label;
  if (type === 'string_too_short') {
    const min = item.ctx && item.ctx.min_length;
    const input = typeof item.input === 'string' ? item.input.trim() : item.input;
    if (min === 1 || input == null || input === '') return '请填写' + label;
    return label + '过短';
  }
  if (type === 'string_too_long') return label + '过长';
  if (type === 'string_pattern_mismatch')
    return label === '网盘链接' ? '网盘链接需以 http:// 或 https:// 开头' : label + '格式不正确';
  if (typeof item.msg === 'string' && item.msg) return label + '：' + item.msg;
  if (typeof item.message === 'string' && item.message) return item.message;
  try { return JSON.stringify(item); } catch (err) { return label + '无效'; }
}
function formatDetail(detail) {
  if (detail == null || detail === '') return '';
  if (typeof detail === 'string') return detail;
  if (typeof detail === 'number' || typeof detail === 'boolean') return String(detail);
  if (Array.isArray(detail)) return detail.map(formatIssue).filter(Boolean).join('；');
  if (typeof detail === 'object') {
    if (detail.type || Array.isArray(detail.loc)) return formatIssue(detail);
    if (typeof detail.message === 'string' && detail.message) return detail.message;
    if (typeof detail.msg === 'string' && detail.msg) return detail.msg;
    try { return JSON.stringify(detail); } catch (err) { return '请求无效'; }
  }
  return '';
}
function apiError(data, status) {
  let text = '';
  if (data && typeof data === 'object' && !Array.isArray(data) && typeof data.message === 'string' && data.message)
    text = data.message;
  else if (data && typeof data === 'object') text = formatDetail(data.detail);
  if (typeof text !== 'string' || !text || text.indexOf('[object Object]') !== -1)
    text = '请求失败（HTTP ' + status + '）';
  return text;
}
async function call(path, opt = {}) {
  const res = await fetch(path.startsWith('/api/') ? path : API + path, { credentials: 'same-origin', ...opt,
    headers: { ...(opt.json ? { 'Content-Type': 'application/json' } : {}), ...(opt.headers || {}) },
    body: opt.json ? JSON.stringify(opt.json) : opt.body });
  if (res.status === 401) { show('login'); throw new Error('未登录'); }
  const type = res.headers.get('content-type') || '';
  const data = type.includes('json') ? await res.json() : await res.text();
  if (!res.ok) throw new Error(apiError(data, res.status));
  return data;
}
function toast(t) { const e = $('toast'); e.textContent = t; e.classList.add('on'); setTimeout(() => e.classList.remove('on'), 2200); }
function fail(e) {
  const msg = e && typeof e.message === 'string' ? e.message : '';
  toast(msg && msg.indexOf('[object Object]') === -1 ? msg : '请求失败');
}
function show(v) {
  document.querySelectorAll('.v').forEach((e) => e.classList.toggle('on', e.id === 'v-' + v));
  document.querySelectorAll('.sd a').forEach((a) => a.classList.toggle('on', a.dataset.v === v));
  ({ orders: loadOrders, price: loadPrice, data: loadData, users: loadUsers, info: loadInfo, support: loadSupport, logs: loadLogs })[v]?.();
}
function dialog(html, wide) { $('mkb').innerHTML = html; $('mkb').classList.toggle('wide', !!wide); $('mk').classList.add('on'); }
function close() { $('mk').classList.remove('on'); $('mkb').classList.remove('wide'); }
const chip = (s) => `<span class="chip ${s === 'done' ? 'k' : s === 'refunding' || s === 'refunded' ? 'p' : s === 'pending' ? 'o' : 'i'}">${ST[s] || s}</span>`;

function copyText(v) {
  const text = String(v ?? '');
  if (!text) return;
  const ok = () => toast('已复制');
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(ok, () => fallbackCopy(text, ok));
  } else fallbackCopy(text, ok);
}
function fallbackCopy(text, ok) {
  const ta = document.createElement('textarea');
  ta.value = text; document.body.appendChild(ta); ta.select();
  try { document.execCommand('copy'); ok(); } catch (e) { fail(e); }
  ta.remove();
}
document.addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-copy]'); if (!b) return;
  ev.preventDefault();
  copyText(b.getAttribute('data-copy'));
});
function contactBlock(o) {
  if (o.kind && o.kind !== 'evidence' && o.kind !== 'source') return '';
  const line = (label, v) => v ? `<div class="kv"><span class="mut">${label}</span><b>${esc(v)}</b> <button class="b" type="button" data-copy="${esc(v)}">复制</button></div>` : '';
  const body = line('手机', o.contact_phone) + line('微信', o.contact_wechat) + line('备注', o.contact_note);
  return body || `<div class="kv"><span class="mut">联系方式</span><span class="mut">旧单未留联系方式</span></div>`;
}
function contactCell(o) {
  const bits = [];
  const add = (label, v) => { if (v) bits.push(`${esc(label)} <b>${esc(v)}</b> <button class="b" type="button" data-copy="${esc(v)}">复制</button>`); };
  add('手机', o.contact_phone); add('微信', o.contact_wechat); add('备注', o.contact_note);
  return bits.length ? bits.join('<br>') : '<span class="mut">旧单未留</span>';
}


// ---------------------------------------------------------------- orders
const NOTES = {
  evidence: '客服依次点「接单 → 上传交付物 → 完成」。未取回时点「标记未取回」，二次确认后按通道退回：<b>灵石订单退灵石，微信订单原路退回</b>；退款只适用于委托取证，30 天内有效。自动退款开关默认关闭。',
  source: '来源订单：接单后上传<b>百度网盘链接 + 提取码，以及一份 PDF</b>，传完才能点完成。售后或退款事宜可联系客服核实办理。',
  unlock: '解锁订单只有「已支付」，没有状态操作。', recharge: '充值订单按灵石按量、基础套餐、豪华套餐区分。支付成功即到账，长期有效。会员单不在这里显示。',
};
function content(o) {
  if (o.kind === 'recharge') return esc(o.offer_text || o.package_id || '充值');
  return (o.items || []).map((i) => i.program_name ? `《${esc(i.program_name)}》${i.platform_name ? ' · ' + esc(i.platform_name) : ''}${i.discounted ? '（优惠）' : ''}` : esc(i.package_id)).join('<br>');
}
async function loadOrders() {
  $('onote').innerHTML = NOTES[kind];
  const q = new URLSearchParams({ kind, limit: 50, offset: page * 50 });
  if ($('os').value) q.set('status', $('os').value);
  if ($('oq').value.trim()) q.set('q', $('oq').value.trim());
  const data = await call('/orders?' + q).catch(fail); if (!data) return;
  const money = kind === 'evidence' || kind === 'recharge';
  const showCh = kind === 'unlock' || kind === 'recharge' || kind === 'evidence';
  $('oth').innerHTML = `<tr><th>订单号</th><th>用户</th>${kind === 'evidence' || kind === 'source' ? '<th>联系方式</th>' : ''}<th>${kind === 'evidence' || kind === 'source' ? '节目 · 平台' : '内容'}</th><th>${money ? '金额' : '消耗'}</th>${showCh ? '<th>通道</th>' : ''}<th>下单时间</th><th>状态</th>${kind === 'evidence' || kind === 'source' ? '<th>交付物</th><th>操作</th>' : ''}</tr>`;
  $('otb').innerHTML = data.items.map((o) => {
    const d = o.deliverable || {}; const has = d.link && d.code && d.pdf_name;
    let act = '';
    if (o.status === 'pending') act = `<button class="b k" data-a="accept" data-o="${o.order_no}">接单</button>`;
    if (o.status === 'accepted') act = `<button class="b i" data-a="up" data-o="${o.order_no}">${has ? '重新上传' : '上传交付物'}</button> <button class="b k" ${has ? '' : 'disabled'} data-a="complete" data-o="${o.order_no}">完成</button>`;
    if (o.status === 'done') act = `<button class="b" data-a="up" data-o="${o.order_no}">查看交付物</button>`;
    if (kind === 'evidence' && (o.status === 'pending' || o.status === 'accepted')) act += ` <button class="b" data-a="miss" data-o="${o.order_no}">标记未取回</button>`;
    if (o.status === 'refunding' && o.channel === 'jsapi') act += ` <button class="b" data-a="rsync" data-o="${o.order_no}">查询退款</button>`;
    const amount = (kind === 'evidence' && o.channel === 'beans') || !money ? o.beans + ' 灵石' : '¥' + (o.amount_fen / 100).toFixed(0);
    const extra = kind === 'evidence' || kind === 'source' ? `<td>${has ? '<span class="chip i">已上传</span>' : '<span class="mut">未上传</span>'}</td><td>${act || '<span class="mut">—</span>'}</td>` : '';
    const ch = showCh ? `<td>${o.channel}</td>` : '';
    const contact = kind === 'evidence' || kind === 'source' ? `<td class="w">${contactCell(o)}</td>` : '';
    return `<tr><td>${o.order_no}</td><td>${esc(o.display_name || o.user_id)}</td>${contact}<td class="w">${content(o)}</td><td><b>${amount}</b></td>${ch}<td>${T(o.created_at)}</td><td>${chip(o.status)}</td>${extra}</tr>`;
  }).join('') || '<tr><td colspan="9" class="mut">没有订单</td></tr>';
  $('opg').innerHTML = `共 ${data.total} 条 <button class="b" ${page ? '' : 'disabled'} id="pp">上一页</button><button class="b" ${(page + 1) * 50 < data.total ? '' : 'disabled'} id="pn">下一页</button>`;
  $('pp').onclick = () => { page--; loadOrders(); }; $('pn').onclick = () => { page++; loadOrders(); };
  if (kind === 'evidence') loadExpiring(); else $('expiring').innerHTML = '';
}
async function loadExpiring() {
  const data = await call('/orders/evidence-expiring?within_days=7').catch(fail); if (!data) return;
  const row = (o, tag) => `<tr><td>${o.order_no}</td><td>${esc(o.display_name || o.user_id)}</td><td class="w">${contactCell(o)}</td><td>${content(o)}</td><td>${o.channel === 'beans' ? (o.beans + ' 灵石') : ('¥' + (o.amount_fen/100).toFixed(0))}</td><td>${T(o.deadline_at)}</td><td>${chip(o.status)} <span class="chip ${tag==='已超时'?'p':'o'}">${tag}</span></td></tr>`;
  const rows = (data.overdue || []).map((o) => row(o, '已超时')).concat((data.soon || []).map((o) => row(o, '即将超时')));
  if (!rows.length) { $('expiring').innerHTML = ''; return; }
  $('expiring').innerHTML = `<div class="card" style="margin-bottom:12px"><div style="font-weight:800;padding:8px 0">即将超时 / 已超时（${data.evidence_refund_days} 天未交付；自动退款开关${data.evidence_auto_refund ? '已开' : '关闭'}）</div>
    <table><thead><tr><th>订单号</th><th>用户</th><th>联系方式</th><th>节目 · 平台</th><th>金额</th><th>截止</th><th>状态</th></tr></thead><tbody>${rows.join('')}</tbody></table></div>`;
}
$('otb').addEventListener('click', async (ev) => {
  const b = ev.target.closest('button[data-a]'); if (!b) return;
  const no = b.dataset.o, a = b.dataset.a;
  try {
    if (a === 'accept' || a === 'complete') { await call(`/orders/${no}/${a}`, { method: 'POST' }); toast(a === 'accept' ? '已接单' : '已完成'); }
    if (a === 'rsync') { const o = await call(`/orders/${no}/refund-sync`, { method: 'POST' }); toast(ST[o.status]); }
    if (a === 'miss') return askMiss(no);
    if (a === 'up') return openUpload(no);
    loadOrders();
  } catch (e) { fail(e); }
});
async function askMiss(no) {
  const o = await call('/orders/' + no);
  const beansOrder = o.channel === 'beans';
  const refundText = beansOrder ? '全额退回灵石余额（记入流水）' : '全额原路退回微信';
  const afterText = beansOrder ? '标记后订单变为「已退款」，<b>' + refundText + '</b>。此操作不可撤销。' : '标记后订单变为「退款中」，<b>' + refundText + '</b>，退款完成后变「已退款」。此操作不可撤销。';
  dialog(`<h3>确认标记未取回？</h3><p>${afterText}</p>
  <div class="kv"><span class="mut">订单</span><b>${no}</b></div><div class="kv"><span class="mut">节目 · 平台</span><b>${content(o)}</b></div>${contactBlock(o)}<div class="kv"><span class="mut">退款</span><b>${refundText}</b></div>
  <div style="text-align:right;margin-top:14px"><button class="b" id="c0">取消</button> <button class="b k" id="c1">确认并退款</button></div>`);
  $('c0').onclick = close;
  $('c1').onclick = async () => { try { const r = await call(`/orders/${no}/not-retrieved`, { method: 'POST', json: { confirm: true, reason: '未取回' } }); close(); toast(ST[r.status]); loadOrders(); } catch (e) { fail(e); } };
}
function fmtSize(n) {
  if (!n) return '';
  return n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
}
async function openUpload(no) {
  const o = await call('/orders/' + no); const d = o.deliverable || {};
  let file = null;
  dialog(`<h3>上传${o.kind === 'evidence' ? '取证' : '来源'}交付物</h3><p>交付物只有两项：百度网盘链接 + 提取码，以及一份 PDF。用户在「我的」记录详情里查看。</p>
  <div class="kv"><span class="mut">订单</span><b>${no}</b></div><div class="kv"><span class="mut">节目 · 平台</span><b>${content(o)}</b></div>${contactBlock(o)}
  <div style="margin:8px 0 4px;font-weight:700">① 百度网盘链接</div><div style="display:flex;gap:8px"><input class="fi2" style="flex:1" id="ulk" value="${esc(d.link)}" placeholder="粘贴百度网盘分享链接"><input class="fi2" style="width:92px;text-align:center" id="ucd" value="${esc(d.code)}" placeholder="提取码"></div>
  <div style="margin:14px 0 2px;font-weight:700">② PDF 文档</div>
  <div class="dz" id="upz">点击或拖入 PDF 文件上传<input type="file" accept="application/pdf" id="upf" style="display:none"></div>
  <div class="fl" id="upcard" style="${d.pdf_name ? '' : 'display:none'}">
    <i>PDF</i>
    <div style="flex:1"><b id="upn">${esc(d.pdf_name || '')}</b><div class="mut" style="font-size:11px" id="ups">${d.pdf_size ? fmtSize(d.pdf_size) + ' · 已选择' : (d.pdf_name ? '已选择' : '')}</div></div>
    ${d.pdf_url ? `<a href="${esc(d.pdf_url)}" target="_blank">查看</a>` : ''}
    <button class="b" type="button" id="uprm">移除</button>
  </div>
  <div style="text-align:right;margin-top:14px"><button class="b" id="c0">取消</button> <button class="b k" id="c1">保存交付物</button></div>`, true);
  const showFile = (f) => {
    file = f || null;
    if (!file && !d.pdf_name) { $('upcard').style.display = 'none'; return; }
    $('upcard').style.display = 'flex';
    if (file) { $('upn').textContent = file.name; $('ups').textContent = '已选择 · ' + fmtSize(file.size); }
    else { $('upn').textContent = d.pdf_name; $('ups').textContent = (d.pdf_size ? fmtSize(d.pdf_size) + ' · ' : '') + '已选择'; }
  };
  const take = (f) => { if (f && (f.type === 'application/pdf' || /\.pdf$/i.test(f.name))) showFile(f); else if (f) toast('请上传 PDF 文件'); };
  $('upz').onclick = (e) => { if (e.target.id !== 'upf') $('upf').click(); };
  $('upf').onchange = () => take($('upf').files[0]);
  $('upz').ondragover = (e) => { e.preventDefault(); $('upz').classList.add('on'); };
  $('upz').ondragleave = () => $('upz').classList.remove('on');
  $('upz').ondrop = (e) => { e.preventDefault(); $('upz').classList.remove('on'); take(e.dataTransfer.files[0]); };
  $('uprm').onclick = () => { $('upf').value = ''; d.pdf_name = ''; d.pdf_size = 0; d.pdf_url = ''; showFile(null); };
  $('c0').onclick = close;
  $('c1').onclick = async () => {
    const link = $('ulk').value.trim();
    const code = $('ucd').value.trim();
    if (!link || !code || !(file || d.pdf_name)) {
      toast('请填写百度网盘链接和提取码，并上传 PDF');
      return;
    }
    if (!/^https?:\/\//.test(link)) {
      toast('网盘链接需以 http:// 或 https:// 开头');
      return;
    }
    try {
      await call(`/orders/${no}/deliverable`, { method: 'PUT', json: { link, code } });
      if (file) await call(`/orders/${no}/pdf`, { method: 'PUT', body: file, headers: { 'Content-Type': 'application/pdf', 'X-Filename': encodeURIComponent(file.name) } });
      close(); toast('交付物已保存'); loadOrders();
    } catch (e) { fail(e); }
  };
}
$('otabs').addEventListener('click', (ev) => { const s = ev.target.closest('span[data-t]'); if (!s) return; kind = s.dataset.t; page = 0; document.querySelectorAll('#otabs span').forEach((x) => x.classList.toggle('on', x === s)); loadOrders(); });
$('ob').onclick = () => { page = 0; loadOrders(); };
$('oe').onclick = () => { const q = new URLSearchParams({ kind }); if ($('os').value) q.set('status', $('os').value); location.href = API + '/orders/export?' + q; };

// ---------------------------------------------------------------- price & data config
const PRICE_FIELDS = [
  ['gem_fen', '灵石单价', '按颗购买，长期有效。用户实付 = 单价 × 数量', '元/颗'],
  ['gem_max_qty', '单次最多买', '一次下单最多买的颗数', '颗'],
  ['unlock_beans', '解锁', '每个节目扣的灵石数', '灵石/节目'],
  ['gem_xpay_product_id', '单颗道具编号', '虚拟支付按单价 × 数量，苹果和安卓用同一个编号', ''],
  ['source_beans', '获取来源（原价）', '按「节目 × 平台」计费', '灵石/条'],
  ['source_discount_rate', '同平台多节目折扣', '一笔订单只含 1 个平台、2 个及以上节目时每条打折；含 2 个及以上平台时全部原价', '折'],
  ['evidence_price_beans', '委托取证（扣灵石）', '按「节目 × 平台」单条从灵石余额扣除，可改；默认 28 灵石', '灵石/条'],
  ['evidence_fen', '委托取证（微信支付，兼容旧单）', '仅 jsapi / xpay 通道使用；存量微信取证单仍按此金额原路退', '元/条'],
  ['evidence_refund_days', '取证退款有效期', '未取回后 1 个月内有效（灵石订单退灵石，微信订单原路退）；固定，不可改', '天'],
];
const PRICE_CHAN = [
  ['source_discount_min_programs', '折扣起点', '同一平台节目数达到此值才打折'],
  ['recharge_channel', '充值通道（兜底）', '未传 client_os 时使用；前端应传 ios / android'],
  ['recharge_channel_ios', '充值 · iOS', '现用 jsapi（微信支付）；审核受阻时改 xpay，不用发版'],
  ['recharge_channel_android', '充值 · 安卓', '现用 jsapi'],
  ['evidence_channel', '取证通道（兜底）', 'jsapi（¥ 金额见取证价）/ xpay / beans（扣灵石）'],
  ['evidence_channel_ios', '取证 · iOS', '现用 jsapi'],
  ['evidence_channel_android', '取证 · 安卓', '现用 jsapi'],
  ['evidence_auto_refund', '取证超时自动退款', '超过有效期仍未交付时自动退回（灵石订单退灵石，微信订单原路退）；默认关闭'],
  ['evidence_xpay_product_id', '取证虚拟支付道具 id', 'xpay 时必填'],
  ['unlock_scope', '解锁口径', 'search / permanent / pass / free'],
  ['source_mode', '来源计价', 'beans / rmb；来源扣灵石，不走支付通道'],
];
const DATA_FIELDS = [
  ['delay_days', '维权片单命中延迟', '天'], ['rights_action', '维权命中处理', 'delay=延迟 / exclude=不入库'],
  ['require_frame', '无截图不对外', '默认关闭；搜索和匹配只看矩阵，截图不是上架门槛'], ['signed_url_ttl', '签名 URL 有效期', '秒'],
  ['blur_radius', '模糊半径', 'px'], ['fuzzy_limit', '模糊匹配个数上限', '每个检索词'], ['history_days', '数据保留', '天'],
  ['title_blacklist', '节目名黑名单（追加）', '逗号分隔；另会自动并入内置平台品牌和矩阵「平台」列'],
];
const TIER = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
function yuan(fen) { return (Number(fen) || 0) / 100; }
function zheOfRate(rate) { return Math.round(Number(rate) * 100) / 10; }
function packageZhe(p, beanFen) {
  const list = (Number(p.beans) || 0) * (Number(beanFen) || 0);
  if (!list) return 10;
  return Math.round((Number(p.amount_fen) / list) * 100) / 10;
}
function zheInput(z) { return z >= 10 ? '原价' : String(z); }
function parseZhe(v) {
  const s = String(v).trim();
  if (s === '原价' || s === '10' || s === '10折') return 10;
  return Number(s.replace(/折$/, ''));
}
function showPriceVal(k, v) {
  if (k === 'bean_price_fen' || k === 'evidence_fen' || k === 'gem_fen') return yuan(v);
  if (k === 'source_discount_rate') return zheOfRate(v);
  return showVal(v);
}
function priceForm(fields, cfg) {
  return fields.map(([k, t, s, unit]) => {
    const ro = k === 'evidence_refund_days' ? 'disabled' : '';
    return `<div class="fr"><div>${t}<small>${s}</small></div><div class="in"><input data-k="${k}" value="${esc(showPriceVal(k, cfg[k]))}" ${ro}><span class="un">${unit || ''}</span></div></div>`;
  }).join('');
}
function parsePriceField(k, raw, old) {
  const v = String(raw).trim();
  if (k === 'bean_price_fen' || k === 'evidence_fen' || k === 'gem_fen') return Math.round(Number(v) * 100);
  if (k === 'source_discount_rate') return Number(v) / 10;
  if (typeof old === 'number') return Number(v);
  if (typeof old === 'boolean') return v === 'true';
  if (Array.isArray(old) || k === 'title_blacklist') return v.split(/[,，\n]+/).map((s) => s.trim()).filter(Boolean);
  return v;
}
let pricing = null, dataCfg = null, loadedPackages = '[]';
const showVal = (v) => Array.isArray(v) ? v.join('，') : v;
const form = (fields, cfg) => fields.map(([k, t, s]) => `<div class="fr"><div>${t}<small>${s}</small></div><div class="in"><input data-k="${k}" value="${esc(showVal(cfg[k]))}" style="width:${Array.isArray(cfg[k]) || k === 'title_blacklist' ? 360 : 150}px"></div></div>`).join('');
function readForm(box, cfg) {
  const out = {};
  box.querySelectorAll('input[data-k]').forEach((i) => {
    const old = cfg[i.dataset.k], v = i.value.trim(); let val = v;
    if (typeof old === 'number') val = Number(v); else if (typeof old === 'boolean') val = v === 'true';
    else if (Array.isArray(old) || i.dataset.k === 'title_blacklist') val = v.split(/[,，\n]+/).map((s) => s.trim()).filter(Boolean);
    if (JSON.stringify(val) !== JSON.stringify(old)) out[i.dataset.k] = val;
  });
  return out;
}
function renderPackages() {
  const rows = pricing.gem_packages || [];
  $('ptb').innerHTML = rows.map((p, i) => `<tr>
    <td><input class="fi2" style="width:88px" data-p="${i}" data-f="id" value="${esc(p.id || '')}"></td>
    <td><input class="fi2" style="width:96px" data-p="${i}" data-f="title" value="${esc(p.title || '')}"></td>
    <td><input class="fi2" style="width:64px" data-p="${i}" data-f="beans" value="${p.beans ?? ''}"></td>
    <td><input class="fi2" style="width:72px" data-p="${i}" data-f="yuan" value="${yuan(p.amount_fen)}"></td>
    <td><input type="checkbox" data-p="${i}" data-f="on_sale" ${p.on_sale === false ? '' : 'checked'}></td>
    <td><input class="fi2" style="width:140px" data-p="${i}" data-f="xpay_product_id" value="${esc(p.xpay_product_id || '')}" placeholder="道具编号"></td>
    <td><button class="b" type="button" data-del="${i}">删除</button></td>
  </tr>`).join('') || '<tr><td colspan="7" class="mut">还没有套餐</td></tr>';
}
function readPriceBox(box, cfg) {
  const out = {};
  box.querySelectorAll('input[data-k]').forEach((i) => {
    if (i.disabled) return;
    const k = i.dataset.k, val = parsePriceField(k, i.value, cfg[k]);
    if (JSON.stringify(val) !== JSON.stringify(cfg[k])) out[k] = val;
  });
  return out;
}
async function loadPrice() {
  const r = await call('/config/pricing').catch(fail); if (!r) return; pricing = r.value;
  if (!pricing.gem_packages) pricing.gem_packages = [];
  if (!pricing.gem_packages.length) {
    pricing.gem_packages = [
      { id: 'basic', title: '基础套餐', beans: 10, amount_fen: 19900, on_sale: true, xpay_product_id: 'nadou_pack_10' },
      { id: 'luxury', title: '豪华套餐', beans: 100, amount_fen: 99900, on_sale: true, xpay_product_id: 'nadou_pack_100' },
    ];
  }
  loadedPackages = JSON.stringify(pricing.gem_packages || []);
  $('pform').innerHTML = priceForm(PRICE_FIELDS, pricing);
  $('pchan').innerHTML = priceForm(PRICE_CHAN, pricing);
  renderPackages();
  $('phist').innerHTML = r.history.slice(0, 5).map((h) => `${T(h.created_at)} · ${esc(h.created_by)}`).join('<br>') || '—';
}
$('padd').onclick = () => {
  if (!pricing || (pricing.gem_packages || []).length >= 8) return;
  const n = (pricing.gem_packages || []).length + 1;
  pricing.gem_packages = pricing.gem_packages || [];
  pricing.gem_packages.push({ id: 'p' + n, title: '新套餐', beans: 10, amount_fen: 19900, on_sale: true, xpay_product_id: '' });
  renderPackages();
};
$('ptb').addEventListener('click', (ev) => {
  const b = ev.target.closest('button[data-del]'); if (!b || !pricing) return;
  pricing.gem_packages.splice(Number(b.dataset.del), 1);
  renderPackages();
});
$('psave').onclick = async () => {
  const changes = { ...readPriceBox($('pform'), pricing), ...readPriceBox($('pchan'), pricing) };
  const pk = JSON.parse(JSON.stringify(pricing.gem_packages || []));
  let pchg = false;
  document.querySelectorAll('#ptb input').forEach((i) => {
    const p = pk[i.dataset.p]; if (!p) return;
    if (i.dataset.f === 'id') {
      const v = i.value.trim(); if (p.id !== v) { p.id = v; pchg = true; }
    } else if (i.dataset.f === 'title') {
      const v = i.value.trim(); if (p.title !== v) { p.title = v; pchg = true; }
    } else if (i.dataset.f === 'beans') {
      const v = Number(i.value); if (p.beans !== v) { p.beans = v; pchg = true; }
    } else if (i.dataset.f === 'yuan') {
      const v = Math.round(Number(i.value) * 100); if (p.amount_fen !== v) { p.amount_fen = v; pchg = true; }
    } else if (i.dataset.f === 'on_sale') {
      const v = i.checked; if (p.on_sale !== v) { p.on_sale = v; pchg = true; }
    } else if (i.dataset.f === 'xpay_product_id') {
      const v = i.value.trim(); if ((p.xpay_product_id || '') !== v) { p.xpay_product_id = v; pchg = true; }
    }
  });
  if (JSON.stringify(pk) !== loadedPackages) pchg = true;
  if (pchg) changes.gem_packages = pk;
  if (!Object.keys(changes).length) return toast('没有修改');
  try { await call('/config/pricing', { method: 'PUT', json: { changes } }); toast('已保存'); loadPrice(); } catch (e) { fail(e); }
};
async function loadData() {
  try {
    const [b, p, d, r] = await Promise.all([call('/ingest/batches'), call('/platforms?platform_type=' + encodeURIComponent('待分类')), call('/config/data'), call('/rights')]);
    $('dtb').innerHTML = b.items.map((x) => `<tr><td>${esc(x.id)}</td><td class="w">${esc(x.source)}</td><td>${x.status === 'success' ? '<span class="chip k">成功</span>' : x.status === 'failed' ? `<span class="chip p" title="${esc(x.error)}">失败</span>` : '<span class="chip i">进行中</span>'}</td><td>${x.rows_total}</td><td>${x.rows_new}</td><td>${x.rows_updated}</td><td>${x.rows_rights}</td><td title="${esc(JSON.stringify(x.excluded_by_reason))}">${x.rows_excluded}</td><td>${x.rows_unclassified}</td><td>${T(x.cursor_to)}</td><td>${T(x.started_at)}</td></tr>`).join('') || '<tr><td colspan="11" class="mut">还没有批次</td></tr>';
    const ex = (b.items[0] && b.items[0].excluded_by_reason) || {};
    const plat = (ex.examples && ex.examples.title_is_platform) || [];
    const tk = ex.tasks || {};
    let note = '';
    if (plat.length) note += `片名是平台名已过滤：${plat.join('、')}${ex.title_is_platform > plat.length ? '…' : ''}（${ex.title_is_platform} 条）。`;
    if (tk.total) note += `任务列表 ${tk.total} 条，采用 ${tk.used}，未完成 ${tk.not_done || 0}，测试 ${tk.test || 0}。`;
    const fi = ex.frames_index || {};
    if (fi.rows) note += `对照表 ${fi.rows} 帧、${fi.combos || 0} 个节目×平台组合。`;
    $('drep').textContent = note;
    const orphans = ex.orphan_frame_tasks || [];
    $('dorph').innerHTML = orphans.map((o) => `<tr><td>${esc(o.task_id)}</td><td>${esc(o.platform)}</td><td>${o.frames || ''}</td><td><span class="chip o">${esc(o.status || '待核验')}</span></td></tr>`).join('') || '<tr><td colspan="4" class="mut">没有待核验的帧任务</td></tr>';
    const opts = ['有线', 'IPTV', 'OTT', 'APP', '小程序'];
    $('dpt').innerHTML = p.items.map((x) => `<tr><td>${esc(x.platform_raw)}</td><td>${x.listings}</td><td>${opts.map((o) => `<button class="b" data-raw="${esc(x.platform_raw)}" data-t="${o}">${o}</button>`).join(' ')}</td></tr>`).join('') || '<tr><td colspan="3" class="mut">没有待分类平台</td></tr>';
    dataCfg = d.value; $('dform').innerHTML = form(DATA_FIELDS, dataCfg);
    $('drs').textContent = r.titles ? `维权片单：${r.titles} 部 / ${r.spellings} 个写法（${r.version}）` : '维权片单：未导入';
  } catch (e) { fail(e); }
}
$('dpt').addEventListener('click', async (ev) => { const b = ev.target.closest('button[data-raw]'); if (!b) return; try { const r = await call('/platforms/' + encodeURIComponent(b.dataset.raw), { method: 'PUT', json: { platform_type: b.dataset.t } }); toast(`已归类，${r.listings} 条记录更新`); loadData(); } catch (e) { fail(e); } });
$('dsave').onclick = async () => { const changes = readForm($('dform'), dataCfg); if (!Object.keys(changes).length) return toast('没有修改'); try { await call('/config/data', { method: 'PUT', json: { changes } }); toast('已保存'); loadData(); } catch (e) { fail(e); } };
let uploadTarget = null;
const pick = (t, accept) => { uploadTarget = t; $('dfile').accept = accept; $('dfile').value = ''; $('dfile').click(); };
$('dmx').onclick = () => pick('/ingest/matrix', '.csv');
$('drt').onclick = () => pick('/rights?kind=titles', '.csv,.xlsx');
$('dal').onclick = () => pick('/rights?kind=alias_map', '.json,.csv');
$('dfile').onchange = async () => { const f = $('dfile').files[0]; if (!f) return; toast('上传中…'); try { const r = await call(uploadTarget, { method: 'POST', body: f, headers: { 'Content-Type': 'application/octet-stream' } }); toast('完成：' + JSON.stringify(r).slice(0, 80)); loadData(); } catch (e) { fail(e); } };

// ---------------------------------------------------------------- users & logs
async function loadUsers() {
  const q = $('uq').value.trim(); const r = await call('/users?' + new URLSearchParams(q ? { q } : {})).catch(fail); if (!r) return;
  $('utb').innerHTML = r.items.map((u) => {
    const latest = u.latest_order ? `${esc(u.latest_order.label)} · ${esc(u.latest_order.status_text)}<div class="mut" style="font-size:11px">${T(u.latest_order.created_at)}</div>` : '—';
    return `<tr><td>${esc(u.display_name || '')}${u.banned ? ' <span class="chip p">封禁</span>' : ''}<div class="mut" style="font-size:11px">${esc(u.uid || '')}</div></td><td>${T(u.created_at)}</td><td>${T(u.first_order_at)}</td><td>¥${((u.paid_fen || 0) / 100).toFixed(2)}</td><td>${latest}</td><td>${u.open_errand ? '<span class="chip o">有</span>' : '无'}</td><td><b>${u.balance}</b></td><td><button class="b" data-u="${u.id}">详情</button></td></tr>`;
  }).join('') || '<tr><td colspan="8" class="mut">没有用户</td></tr>';
}
$('ub').onclick = loadUsers;
$('utb').addEventListener('click', async (ev) => {
  const b = ev.target.closest('button[data-u]'); if (!b) return;
  const u = await call('/users/' + b.dataset.u).catch(fail); if (!u) return;
  $('ud').innerHTML = `<b>${esc(u.display_name || u.id)}</b><div class="kv"><span class="mut">灵石余额</span><b>${u.balance}</b></div>
  ${me && me.role === 'admin' ? `<div style="display:flex;gap:6px;margin:8px 0"><input class="fi2" id="ad" style="width:80px" placeholder="±灵石"><input class="fi2" id="an" style="flex:1" placeholder="原因（必填）"><button class="b k" id="ab">调整</button></div>
  <div style="display:flex;gap:6px;margin:8px 0"><input class="fi2" id="rb" style="width:80px" placeholder="退灵石数"><input class="fi2" id="rn" style="flex:1" placeholder="退款原因（必填）"><button class="b" id="rf">按实付价退款</button></div>` : ''}
  <div style="font-weight:700;margin-top:8px">流水</div><table>${u.ledger.map((l) => `<tr><td>${T(l.created_at)}</td><td>${esc(l.kind)}</td><td><b>${l.delta > 0 ? '+' : ''}${l.delta}</b></td><td>${l.balance_after}</td><td class="w mut">${esc(l.note)}</td></tr>`).join('')}</table>
  <div style="font-weight:700;margin-top:8px">订单</div><table>${u.orders.map((o) => `<tr><td>${o.order_no}</td><td>${o.kind}</td><td>${chip(o.status)}</td><td>${T(o.created_at)}</td></tr>`).join('')}</table>`;
  if ($('ab')) $('ab').onclick = async () => { try { await call(`/users/${u.id}/adjust`, { method: 'POST', json: { delta: Number($('ad').value), note: $('an').value, request_id: crypto.randomUUID() } }); toast('已调整'); b.click(); loadUsers(); } catch (e) { fail(e); } };
  if ($('rf')) $('rf').onclick = async () => {
    try {
      const beans = Number($('rb').value);
      const pre = await call(`/users/${u.id}/bean-refund?beans=${beans}`);
      if (!confirm(`确认退 ${pre.beans} 灵石，按实付价 ¥${(pre.amount_fen/100).toFixed(2)} 记录退款？此操作不可撤销。`)) return;
      await call(`/users/${u.id}/bean-refund`, { method: 'POST', json: { beans: pre.beans, expected_fen: pre.amount_fen, confirm: true, request_id: crypto.randomUUID(), note: $('rn').value } });
      toast('已退灵石'); b.click(); loadUsers();
    } catch (e) { fail(e); }
  };
});
async function loadLogs() {
  const r = await call('/api/v1/admin/audit-logs?limit=100').catch(fail); if (!r) return;
  const items = r.items || r;
  $('ltb').innerHTML = items.map((l) => `<tr><td>${T(l.created_at)}</td><td>${esc(l.actor_username || '系统')}</td><td>${esc(l.object_type)} · ${esc(String(l.object_id).slice(0, 24))}</td><td>${esc(l.action)}</td><td>${esc(l.ip)}</td><td class="w"><pre>${esc(JSON.stringify(l.after || l.after_json || {}, null, 0)).slice(0, 300)}</pre></td></tr>`).join('');
}


// ---------------------------------------------------------------- 数据说明
const N = (n) => (n == null ? '—' : Number(n).toLocaleString('zh-CN'));
const W = (n) => (n == null ? '—' : n >= 10000 ? '约 ' + (n / 10000).toFixed(n >= 1000000 ? 0 : 1).replace(/\.0$/, '') + ' 万' : N(n));
const stat = (v, l, title) => `<div title="${esc(title || '')}"><b>${v}</b><span>${l}</span></div>`;
const yuanFen = (fen) => '¥' + (fen / 100).toFixed(fen % 100 ? 2 : 0);
const CH = { jsapi: '微信支付', xpay: '虚拟支付', beans: '扣灵石' };
async function loadInfo(refresh) {
  const d = await call('/data-overview' + (refresh ? '?refresh=true' : '')).catch(fail); if (!d) return;
  const p = d.pricing, t = d.by_type, rc = d.recognize;
  $('igen').textContent = `数字取自生产库，统计于 ${T(d.generated_at)}（北京时间），5 分钟内重复打开用缓存。`;
  const evPay = p.evidence_channel_ios === 'beans' && p.evidence_channel_android === 'beans' ? `${p.evidence_price_beans} 灵石` : `${yuanFen(p.evidence_fen)}，${CH[p.evidence_channel_ios] || p.evidence_channel_ios}`;
  const last = d.last_import ? `最近一次成功入库：${T(d.last_import.finished_at)}，新增 ${N(d.last_import.rows_new)}、更新 ${N(d.last_import.rows_updated)}。` : '还没有成功的入库批次。';
  $('ibody').innerHTML = `
  <div class="ic"><h3>1 · 数据从哪来</h3>
   <p>在架数据来自 W3「视频消消乐」对各平台菜单的录屏和截图检测。检测结果经过延迟、复核后进入飞刀帮自己的数据库，再供小程序检索和交付。那灵石只读 W3 导出的文件，不改 W3 的规则和数据。</p>
   <div class="st">${stat(W(d.listings_visible), '「节目 × 平台」在架记录', N(d.listings_visible))}${stat(W(d.programs), '节目', N(d.programs))}${stat(N(d.platforms), '平台')}${stat(N(d.tasks), '检测任务')}${stat(esc((d.detect_since || '—').slice(0, 7)), '检测起始')}${stat(esc(d.data_updated_to || '—'), '数据更新至')}</div>
   <b>五类分布</b>
   <div class="st">${['IPTV', 'OTT', 'APP', '有线', '小程序'].map((k) => stat(t[k] ? W(t[k]) : '—', k + (t[k] ? '' : '（暂无记录）'), N(t[k]))).join('')}${t['待分类'] ? stat(N(t['待分类']), '待分类') : ''}</div>
   <div class="mut">一条记录 = 一个节目在一个平台上被检测到在架。平台只归五类：有线 / IPTV / OTT / APP / 小程序。悬停数字可看精确值。</div></div>
  <div class="ic"><h3>2 · 入库规则</h3><ol>
   <li>只用已完成的检测任务，测试任务不入库。</li>
   <li>上架日期优先取录屏文件名上的日期；文件名没有日期时，用该次检测的完成时间。</li>
   <li>过滤识别错误：把平台名、导航文字当成节目名的，以及停用词，一律去掉。</li>
   <li>平台归入五类。归不了的进「待分类」，人工归类后再对外展示。</li></ol></div>
  <div class="ic"><h3>3 · 去重</h3><ol>
   <li>唯一键是「节目 + 平台」。同一节目在同一平台多次检测，只保留一条，记最早和最近一次日期；「近 N 个月内」按最近一次算。</li>
   <li>节目名先归一（去空格、书名号，统一全角半角），英文名、又名等其他写法合并到正名。</li>
   <li>增量按同一规则合并，只更新日期和截图，不产生重复记录。</li></ol></div>
  <div class="ic"><h3>4 · 怎样更新</h3>
   <div class="flw"><span>每天 05:30（东京）/ 04:30（北京）</span><i>→</i><span>读 W3 导出的矩阵和任务列表</span><i>→</i><span>入库前校验</span><i>→</i><span>按「节目 + 平台」合并</span></div>
   <ol><li>增量按任务完成时间往后取，接在上一次成功批次之后。</li>
   <li>校验不通过（文件没更新、行数异常、格式不对）整批跳过，线上继续用上一批数据。</li>
   <li>需要全量对账时由后端手动跑一次全量；源数据里已经没有的记录标为下架，不删除。</li>
   <li>小程序首页显示「数据更新至 ${esc(d.data_updated_to || 'X 月 X 日')}」；列表里的上架时间只显示「近 N 个月内」。</li></ol>
   <div class="mut">${last}</div></div>
  <div class="ic"><h3>5 · 维权片单</h3>
   <p>维权片单共 <b>${N(d.rights_titles)}</b> 部。命中的记录照常入库，但${d.rights_action === 'exclude' ? '<b>不公开</b>' : `<b>延迟 ${d.delay_days} 天</b>后才公开`}；未到时间的不出现在搜索结果里，到期自动可见。当前等待公开 <b>${N(d.listings_delayed)}</b> 条。</p></div>
  <div class="ic"><h3>6 · 怎么用</h3>
   <div class="flw"><span>提交片单或节目名</span><i>→</i><span>免费搜索</span><i>→</i><span>未解锁：平台类型 + 近 N 个月内 + 打码图</span><i>→</i><span>扣 1 灵石解锁</span><i>→</i><span>真实平台名和截图</span></div>
   <table><thead><tr><th>动作</th><th>计费</th><th>说明</th></tr></thead><tbody>
    <tr><td>搜索</td><td>免费</td><td>按片单或节目名匹配。</td></tr>
    <tr><td>解锁</td><td>每个节目 ${p.unlock_beans} 灵石</td><td>只扣灵石。会员已停售，不再用次数。</td></tr>
    <tr><td>获取来源</td><td>首次 ${yuanFen(p.source_unit_fen)}，之后 ${yuanFen(p.source_bulk_fen)}</td><td>每个节目 × 平台。同一平台首次一条价，之后每条另一个价。只能微信支付。</td></tr>
    <tr><td>委托取证</td><td>${(p.evidence_tiers || []).map((t) => esc(t.title) + ' ' + yuanFen(t.amount_fen)).join('、') || evPay}</td><td>失败扣 ${yuanFen(p.evidence_fail_fee_fen)}，其余原路退回。</td></tr>
    <tr><td>充值</td><td>${yuanFen(p.gem_fen)}/颗${(p.gem_packages || []).length ? '；' + (p.gem_packages || []).map((g) => esc(g.title) + ' ' + g.beans + ' 颗 ' + yuanFen(g.amount_fen)).join('、') : ''}</td><td>长期有效，不赠送。iOS ${CH[p.recharge_channel_ios] || p.recharge_channel_ios}，安卓 ${CH[p.recharge_channel_android] || p.recharge_channel_android}。</td></tr>
   </tbody></table></div>
  <div class="ic"><h3>7 · 片单识别</h3>
   <div class="flw"><span>上传片单</span><i>→</i><span>截图 / PDF：识别服务</span><span>Excel / 手输：本地解析</span><i>→</i><span>逐条比对片名库</span><i>→</i><span>用户确认</span><i>→</i><span>检索</span></div>
   <ol><li>截图和 PDF 交给识别服务（大刀维护，独立部署，只读 W3 片名矩阵，约 33 万个片名）；Excel、CSV 和手输的片单由后端直接解析，不经过识别服务。</li>
   <li>只把<b>一致</b>的片名提供给用户确认并检索。用户可取消勾选不想查的一致条目。</li>
   <li><b>分歧</b>和<b>未识别</b>在用户端都按未识别展示，只显示原文，不给出候选、不进入检索，也没有人工复核。</li>
   <li>源文件保留 30 天，识别结果保留 90 天，到期自动清理。</li></ol>
   <div class="st">${stat(rc.service_configured ? '已接入' : '未接入', '识别服务')}${stat(N(rc.jobs_total), '识别任务')}${stat(N(rc.jobs_confirmed), '已确认')}</div></div>
  <div class="ic"><h3>8 · 使用时请了解</h3><ol>
   <li>检测结果是某一时刻的在架证据，不保证现在仍在架。</li>
   <li>节目名来自画面识别（OCR），可能有误。</li>
   <li>截图上的日期可能被伪造或抹掉。正式维权以委托取证的结果为准。</li></ol></div>`;
}
$('iref').onclick = () => loadInfo(true);

// ---------------------------------------------------------------- 客服设置
let support = null;
async function loadSupport() {
  const r = await call('/config/support').catch(fail); if (!r) return; support = r.value;
  const ro = me && me.role !== 'admin' ? 'disabled' : '';
  const f = (k, label, ph) => `<div class="sf"><label>${label}</label><input class="fi2" data-k="${k}" value="${esc(support[k])}" placeholder="${esc(ph || '')}" ${ro}></div>`;
  $('sform').innerHTML = `
   <div class="sf"><label>微信客服按钮</label><div class="rd" style="padding-top:8px"><input type="checkbox" id="skf" ${support.wechat_kf_enabled ? 'checked' : ''} ${ro}> <span>在客服页显示</span></div></div>
   ${f('wechat_kf_corp_id', '企业微信 corpId', '留空：用小程序自带客服（open-type=contact）')}
   ${f('wechat_kf_url', '企业微信客服链接', 'https://work.weixin.qq.com/kfid/…，和 corpId 一起填')}
   ${f('wecom_qr_note', '二维码说明', '')}
   ${f('work_hours', '工作时间', '')}
   ${f('reply_note', '回复说明', '')}
   <div class="sf"><label>常见问题</label><div style="flex:1"><textarea id="sfaq" ${ro} placeholder="每条两行：第一行「问：」，第二行「答：」，条目之间空一行">${esc((support.faq || []).map((x) => '问：' + x.q + '\n答：' + x.a).join('\n\n'))}</textarea><div class="mut" style="font-size:12px">每条两行：「问：」一行、「答：」一行，条目之间空一行。最多 20 条。</div></div></div>`;
  $('shist').innerHTML = r.history.slice(0, 5).map((h) => `${T(h.created_at)} · ${esc(h.created_by)}`).join('<br>') || '—';
  showQr();
}
async function showQr() {
  if (!support || !support.wecom_qr_key) { $('sqr').textContent = '未上传'; return; }
  try {
    const res = await fetch(API + '/support/qr-preview', { credentials: 'same-origin' });
    if (!res.ok) throw new Error();
    const url = URL.createObjectURL(await res.blob());
    $('sqr').innerHTML = `<img src="${url}" alt="企业微信二维码">`;
  } catch (e) { $('sqr').textContent = '预览失败'; }
}
function parseFaq(text) {
  const out = [];
  for (const block of text.split(/\n\s*\n/)) {
    const lines = block.split('\n').map((l) => l.trim()).filter(Boolean);
    if (!lines.length) continue;
    const q = lines[0].replace(/^问[:：]\s*/, '');
    const a = lines.slice(1).join(' ').replace(/^答[:：]\s*/, '');
    out.push({ q, a });
  }
  return out;
}
$('ssave').onclick = async () => {
  if (!support) return;
  const changes = {};
  document.querySelectorAll('#sform input[data-k]').forEach((i) => { if (i.value.trim() !== support[i.dataset.k]) changes[i.dataset.k] = i.value.trim(); });
  if ($('skf').checked !== support.wechat_kf_enabled) changes.wechat_kf_enabled = $('skf').checked;
  const faq = parseFaq($('sfaq').value);
  if (JSON.stringify(faq) !== JSON.stringify(support.faq)) changes.faq = faq;
  if (!Object.keys(changes).length) return toast('没有修改');
  try { await call('/config/support', { method: 'PUT', json: { changes } }); toast('已保存'); loadSupport(); } catch (e) { fail(e); }
};
$('squp').onclick = () => $('sqf').click();
$('sqf').onchange = async () => {
  const file = $('sqf').files[0]; $('sqf').value = ''; if (!file) return;
  try { await call('/support/qr', { method: 'POST', body: file, headers: { 'Content-Type': file.type || 'application/octet-stream' } }); toast('二维码已上传'); loadSupport(); } catch (e) { fail(e); }
};
$('sqclr').onclick = async () => {
  if (!support || !support.wecom_qr_key) return toast('还没有二维码');
  if (!confirm('小程序客服页将不再显示二维码，确定？')) return;
  try { await call('/support/qr', { method: 'DELETE' }); toast('已停止显示'); loadSupport(); } catch (e) { fail(e); }
};

// ---------------------------------------------------------------- boot
document.querySelectorAll('.sd a').forEach((a) => (a.onclick = () => show(a.dataset.v)));
$('mk').addEventListener('click', (ev) => { if (ev.target.id === 'mk') close(); });
$('lb').onclick = async () => {
  try { const r = await call('/api/v1/admin/auth/login', { method: 'POST', json: { username: $('lu').value, password: $('lp').value } }); me = { username: r.username, role: r.role }; $('who').textContent = `${r.username} · ${r.role}`; show('orders'); } catch (e) { $('le').textContent = e.message; }
};
call('/api/v1/admin/auth/me').then((r) => { me = r; $('who').textContent = `${r.username} · ${r.role}`; show('orders'); }).catch(() => show('login'));
