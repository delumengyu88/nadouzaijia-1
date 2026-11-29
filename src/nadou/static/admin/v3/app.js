// 那豆在架 后台 v3 — talks to /api/v1/admin/v3 with the staff session cookie.
const API = '/api/v1/admin/v3';
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const ST = { unpaid: '待支付', paid: '已支付', pending: '待处理', accepted: '已接单', done: '已完成', refunding: '退款中', refunded: '已退款', closed: '已关闭' };
const T = (iso) => (iso ? new Date(iso).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }).slice(0, 16) : '—');
let me = null, kind = 'evidence', page = 0;

async function call(path, opt = {}) {
  const res = await fetch(path.startsWith('/api/') ? path : API + path, { credentials: 'same-origin', ...opt,
    headers: { ...(opt.json ? { 'Content-Type': 'application/json' } : {}), ...(opt.headers || {}) },
    body: opt.json ? JSON.stringify(opt.json) : opt.body });
  if (res.status === 401) { show('login'); throw new Error('未登录'); }
  const type = res.headers.get('content-type') || '';
  const data = type.includes('json') ? await res.json() : await res.text();
  if (!res.ok) throw new Error((data && (data.message || data.detail)) || ('HTTP ' + res.status));
  return data;
}
function toast(t) { const e = $('toast'); e.textContent = t; e.classList.add('on'); setTimeout(() => e.classList.remove('on'), 2200); }
function fail(e) { toast(e.message || String(e)); }
function show(v) {
  document.querySelectorAll('.v').forEach((e) => e.classList.toggle('on', e.id === 'v-' + v));
  document.querySelectorAll('.sd a').forEach((a) => a.classList.toggle('on', a.dataset.v === v));
  ({ orders: loadOrders, recognize: loadRecognize, price: loadPrice, data: loadData, users: loadUsers, logs: loadLogs })[v]?.();
}
function dialog(html, wide) { $('mkb').innerHTML = html; $('mkb').classList.toggle('wide', !!wide); $('mk').classList.add('on'); }
function close() { $('mk').classList.remove('on'); $('mkb').classList.remove('wide'); }
const chip = (s) => `<span class="chip ${s === 'done' ? 'k' : s === 'refunding' || s === 'refunded' ? 'p' : s === 'pending' ? 'o' : 'i'}">${ST[s] || s}</span>`;

// ---------------------------------------------------------------- orders
const NOTES = {
  evidence: '客服依次点「接单 → 上传交付物 → 完成」。未取回时点「标记未取回」，二次确认后按通道退回：<b>豆订单退豆，微信订单原路退回</b>；退款只适用于委托取证，30 天内有效。自动退款开关默认关闭。',
  source: '来源订单：接单后上传<b>百度网盘链接 + 提取码，以及一份 PDF</b>，传完才能点完成。来源不退款。',
  unlock: '解锁订单只有「已支付」，没有状态操作。', recharge: '充值订单：支付成功即到账。',
};
function content(o) {
  return (o.items || []).map((i) => i.program_name ? `《${esc(i.program_name)}》${i.platform_name ? ' · ' + esc(i.platform_name) : ''}${i.discounted ? '（五折）' : ''}` : esc(i.package_id)).join('<br>');
}
async function loadOrders() {
  $('onote').innerHTML = NOTES[kind];
  const q = new URLSearchParams({ kind, limit: 50, offset: page * 50 });
  if ($('os').value) q.set('status', $('os').value);
  if ($('oq').value.trim()) q.set('q', $('oq').value.trim());
  const data = await call('/orders?' + q).catch(fail); if (!data) return;
  const money = kind === 'evidence' || kind === 'recharge';
  const showCh = kind === 'unlock' || kind === 'recharge' || kind === 'evidence';
  $('oth').innerHTML = `<tr><th>订单号</th><th>用户</th><th>${kind === 'evidence' || kind === 'source' ? '节目 · 平台' : '内容'}</th><th>${money ? '金额' : '消耗'}</th>${showCh ? '<th>通道</th>' : ''}<th>下单时间</th><th>状态</th>${kind === 'evidence' || kind === 'source' ? '<th>交付物</th><th>操作</th>' : ''}</tr>`;
  $('otb').innerHTML = data.items.map((o) => {
    const d = o.deliverable || {}; const has = d.link && d.code && d.pdf_name;
    let act = '';
    if (o.status === 'pending') act = `<button class="b k" data-a="accept" data-o="${o.order_no}">接单</button>`;
    if (o.status === 'accepted') act = `<button class="b i" data-a="up" data-o="${o.order_no}">${has ? '重新上传' : '上传交付物'}</button> <button class="b k" ${has ? '' : 'disabled'} data-a="complete" data-o="${o.order_no}">完成</button>`;
    if (o.status === 'done') act = `<button class="b" data-a="up" data-o="${o.order_no}">查看交付物</button>`;
    if (kind === 'evidence' && (o.status === 'pending' || o.status === 'accepted')) act += ` <button class="b" data-a="miss" data-o="${o.order_no}">标记未取回</button>`;
    if (o.status === 'refunding' && o.channel === 'jsapi') act += ` <button class="b" data-a="rsync" data-o="${o.order_no}">查询退款</button>`;
    const amount = (kind === 'evidence' && o.channel === 'beans') || !money ? o.beans + ' 豆' : '¥' + (o.amount_fen / 100).toFixed(0);
    const extra = kind === 'evidence' || kind === 'source' ? `<td>${has ? '<span class="chip i">已上传</span>' : '<span class="mut">未上传</span>'}</td><td>${act || '<span class="mut">—</span>'}</td>` : '';
    const ch = showCh ? `<td>${o.channel}</td>` : '';
    return `<tr><td>${o.order_no}</td><td>${esc(o.display_name || o.user_id)}</td><td class="w">${content(o)}</td><td><b>${amount}</b></td>${ch}<td>${T(o.created_at)}</td><td>${chip(o.status)}</td>${extra}</tr>`;
  }).join('') || '<tr><td colspan="9" class="mut">没有订单</td></tr>';
  $('opg').innerHTML = `共 ${data.total} 条 <button class="b" ${page ? '' : 'disabled'} id="pp">上一页</button><button class="b" ${(page + 1) * 50 < data.total ? '' : 'disabled'} id="pn">下一页</button>`;
  $('pp').onclick = () => { page--; loadOrders(); }; $('pn').onclick = () => { page++; loadOrders(); };
  if (kind === 'evidence') loadExpiring(); else $('expiring').innerHTML = '';
}
async function loadExpiring() {
  const data = await call('/orders/evidence-expiring?within_days=7').catch(fail); if (!data) return;
  const row = (o, tag) => `<tr><td>${o.order_no}</td><td>${esc(o.display_name || o.user_id)}</td><td>${content(o)}</td><td>${o.channel === 'beans' ? (o.beans + ' 豆') : ('¥' + (o.amount_fen/100).toFixed(0))}</td><td>${T(o.deadline_at)}</td><td>${chip(o.status)} <span class="chip ${tag==='已超时'?'p':'o'}">${tag}</span></td></tr>`;
  const rows = (data.overdue || []).map((o) => row(o, '已超时')).concat((data.soon || []).map((o) => row(o, '即将超时')));
  if (!rows.length) { $('expiring').innerHTML = ''; return; }
  $('expiring').innerHTML = `<div class="card" style="margin-bottom:12px"><div style="font-weight:800;padding:8px 0">即将超时 / 已超时（${data.evidence_refund_days} 天未交付；自动退款开关${data.evidence_auto_refund ? '已开' : '关闭'}）</div>
    <table><thead><tr><th>订单号</th><th>用户</th><th>节目 · 平台</th><th>金额</th><th>截止</th><th>状态</th></tr></thead><tbody>${rows.join('')}</tbody></table></div>`;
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
  const refundText = beansOrder ? '全额退回豆余额（记入流水）' : '全额原路退回微信';
  const afterText = beansOrder ? '标记后订单变为「已退款」，<b>' + refundText + '</b>。此操作不可撤销。' : '标记后订单变为「退款中」，<b>' + refundText + '</b>，退款完成后变「已退款」。此操作不可撤销。';
  dialog(`<h3>确认标记未取回？</h3><p>${afterText}</p>
  <div class="kv"><span class="mut">订单</span><b>${no}</b></div><div class="kv"><span class="mut">节目 · 平台</span><b>${content(o)}</b></div><div class="kv"><span class="mut">退款</span><b>${refundText}</b></div>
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
  <div class="kv"><span class="mut">订单</span><b>${no}</b></div><div class="kv"><span class="mut">节目 · 平台</span><b>${content(o)}</b></div>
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
    try {
      await call(`/orders/${no}/deliverable`, { method: 'PUT', json: { link: $('ulk').value.trim(), code: $('ucd').value.trim() } });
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
  ['bean_price_fen', '豆单价', '1 豆 = 18 元，仅用于对账和充值定价，不在用户端展示', '元/豆'],
  ['unlock_beans', '解锁', '按节目计费；多个或全部解锁按节目数累加，无折扣', '豆/节目'],
  ['source_beans', '获取来源（原价）', '按「节目 × 平台」计费', '豆/条'],
  ['source_discount_rate', '同平台多节目折扣', '一笔订单只含 1 个平台、2 个及以上节目时每条打折；含 2 个及以上平台时全部原价', '折'],
  ['evidence_price_beans', '委托取证（扣豆）', '按「节目 × 平台」单条从豆余额扣除，可改；默认 28 豆', '豆/条'],
  ['evidence_fen', '委托取证（微信支付，兼容旧单）', '仅 jsapi / xpay 通道使用；存量微信取证单仍按此金额原路退', '元/条'],
  ['evidence_refund_days', '取证退款有效期', '未取回后 1 个月内有效（豆订单退豆，微信订单原路退）；固定，不可改', '天'],
];
const PRICE_CHAN = [
  ['source_discount_min_programs', '折扣起点', '同一平台节目数达到此值才打折'],
  ['recharge_channel', '充值通道（兜底）', '未传 client_os 时使用；前端应传 ios / android'],
  ['recharge_channel_ios', '充值 · iOS', '默认 xpay'],
  ['recharge_channel_android', '充值 · 安卓', '默认 xpay'],
  ['evidence_channel', '取证通道（兜底）', '默认 beans（扣豆）；jsapi / xpay 仅兼容旧单'],
  ['evidence_channel_ios', '取证 · iOS', '默认 beans'],
  ['evidence_channel_android', '取证 · 安卓', '默认 beans'],
  ['evidence_auto_refund', '取证超时自动退款', '超过有效期仍未交付时自动退回（豆订单退豆，微信订单原路退）；默认关闭'],
  ['evidence_xpay_product_id', '取证虚拟支付道具 id', 'xpay 时必填'],
  ['unlock_scope', '解锁口径', 'search / permanent / pass / free'],
  ['source_mode', '来源计价', 'beans / rmb；来源扣豆，不走支付通道'],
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
  if (k === 'bean_price_fen' || k === 'evidence_fen') return yuan(v);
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
  if (k === 'bean_price_fen' || k === 'evidence_fen') return Math.round(Number(v) * 100);
  if (k === 'source_discount_rate') return Number(v) / 10;
  if (typeof old === 'number') return Number(v);
  if (typeof old === 'boolean') return v === 'true';
  if (Array.isArray(old) || k === 'title_blacklist') return v.split(/[,，\n]+/).map((s) => s.trim()).filter(Boolean);
  return v;
}
let pricing = null, dataCfg = null;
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
  const fen = pricing.bean_price_fen;
  $('ptb').innerHTML = (pricing.packages || []).map((p, i) => {
    const z = packageZhe(p, fen);
    return `<tr><td><b>${TIER[i] || esc(p.id)}</b></td><td><input class="fi2" style="width:80px" data-p="${i}" data-f="beans" value="${p.beans ?? ''}"></td><td><div class="in"><input class="fi2" style="width:64px" data-p="${i}" data-f="zhe" value="${zheInput(z)}"><span class="un">${z >= 10 ? '' : '折'}</span></div></td><td><span class="chip o">${p.xpay_product_id ? '已配置' : '待定'}</span></td></tr>`;
  }).join('');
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
  $('pform').innerHTML = priceForm(PRICE_FIELDS, pricing);
  $('pchan').innerHTML = priceForm(PRICE_CHAN, pricing);
  renderPackages();
  $('phist').innerHTML = r.history.slice(0, 5).map((h) => `${T(h.created_at)} · ${esc(h.created_by)}`).join('<br>') || '—';
}
$('padd').onclick = () => {
  if (!pricing) return;
  const n = (pricing.packages || []).length + 1;
  const beans = 10;
  pricing.packages = pricing.packages || [];
  pricing.packages.push({ id: 'p' + n, beans, amount_fen: beans * (pricing.bean_price_fen || 0), title: beans + ' 豆', xpay_product_id: '' });
  renderPackages();
};
$('psave').onclick = async () => {
  const changes = { ...readPriceBox($('pform'), pricing), ...readPriceBox($('pchan'), pricing) };
  const beanFen = changes.bean_price_fen ?? pricing.bean_price_fen;
  const pk = JSON.parse(JSON.stringify(pricing.packages || [])); let pchg = pk.length !== (pricing.packages || []).length;
  document.querySelectorAll('#ptb input').forEach((i) => {
    const p = pk[i.dataset.p]; if (!p) return;
    if (i.dataset.f === 'beans') {
      const v = Number(i.value); if (p.beans !== v) { p.beans = v; pchg = true; }
    }
  });
  document.querySelectorAll('#ptb input[data-f="zhe"]').forEach((i) => {
    const p = pk[i.dataset.p]; if (!p) return;
    const z = parseZhe(i.value);
    const amount = Math.round((p.beans || 0) * beanFen * (z / 10));
    if (p.amount_fen !== amount) { p.amount_fen = amount; pchg = true; }
  });
  if (pchg) changes.packages = pk;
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

// ---------------------------------------------------------------- recognize review
const RST = { queued: '排队中', running: '识别中', needs_confirm: '待用户确认', escalated: '待复核', confirmed: '已确认', failed: '失败', cancelled: '已取消', expired: '已过期' };
let rpage = 0;
async function loadRecognize() {
  const q = new URLSearchParams({ limit: 50, offset: rpage * 50, status: $('rs').value });
  if ($('rq').value.trim()) q.set('q', $('rq').value.trim());
  const data = await call('/recognize/jobs?' + q).catch(fail); if (!data) return;
  $('rtb').innerHTML = data.items.map((j) => `<tr>
    <td>${esc(j.id.slice(0, 8))}</td>
    <td class="w">${esc(j.user_id)}</td>
    <td>${esc(j.source_kind)}</td>
    <td>${j.title_count}</td>
    <td>${j.conflicts} / ${j.unrecognized}</td>
    <td>${T(j.escalated_at || j.created_at)}</td>
    <td>${esc(j.claimed_by || '—')}</td>
    <td><span class="chip ${j.status === 'escalated' ? 'o' : j.status === 'confirmed' ? 'k' : 'i'}">${RST[j.status] || j.status}</span></td>
    <td><button class="b k" data-j="${j.id}">打开</button></td></tr>`).join('') || '<tr><td colspan="9" class="mut">没有任务</td></tr>';
  $('rpg').innerHTML = `共 ${data.total} 条 <button class="b" ${rpage ? '' : 'disabled'} id="rpp">上一页</button><button class="b" ${(rpage + 1) * 50 < data.total ? '' : 'disabled'} id="rpn">下一页</button>`;
  $('rpp').onclick = () => { rpage--; loadRecognize(); };
  $('rpn').onclick = () => { rpage++; loadRecognize(); };
}
$('rb').onclick = () => { rpage = 0; loadRecognize(); };
$('rs').onchange = () => { rpage = 0; loadRecognize(); };
$('rtb').addEventListener('click', async (ev) => {
  const b = ev.target.closest('button[data-j]'); if (!b) return;
  const j = await call('/recognize/jobs/' + b.dataset.j).catch(fail); if (!j) return;
  const loc = (i) => {
    const pts = (i.locations && i.locations.length)
      ? i.locations
      : ((i.page != null || i.row != null) ? [{ page: i.page, row: i.row }] : []);
    const text = pts.map((p) => [p.page, p.row].filter((x) => x != null).join(':')).filter(Boolean).join('、');
    return text || '—';
  };
  const rows = (j.items || []).map((i) => `<tr>
    <td>${i.line_no}</td><td class="w">${esc(i.raw_text)}</td><td>${esc(i.verdict)}</td>
    <td>${esc(i.matrix_title || '—')}</td>
    <td class="mut">${esc(loc(i))}</td>
    <td><input class="fi2" data-item="${i.id}" value="${esc(i.selected_title || '')}" style="width:160px"></td>
    <td>${i.no_listing ? '暂无在架记录' : esc(i.catalog_title || '')}</td></tr>`).join('');
  const trail = (j.reviews || []).map((r) => `<div class="mut">${T(r.created_at)} · ${esc(r.staff_username || '用户')} · ${esc(r.action)}${r.note ? '：' + esc(r.note) : ''}</div>`).join('');
  dialog(`<h3>片单 ${esc(j.id.slice(0, 8))}</h3>
    <p>用户 ${esc(j.user_id)} · ${RST[j.status] || j.status} · 矩阵 ${esc(j.matrix_version || '—')}${j.truncated ? ' · 已截断' : ''}</p>
    <table><thead><tr><th>#</th><th>原文</th><th>判定</th><th>矩阵名</th><th>位置</th><th>标准片名</th><th>在架</th></tr></thead><tbody>${rows}</tbody></table>
    <div style="margin-top:10px">${trail || ''}</div>
    <div style="display:flex;gap:8px;margin-top:12px;align-items:center">
      <input class="fi2" id="rn2" placeholder="备注（可选）" style="flex:1">
      <button class="b i" id="rc">领取</button>
      <button class="b k" id="rr">审结</button>
      <button class="b" id="rnote">只记备注</button>
    </div>`, true);
  $('rc').onclick = async () => { try { await call(`/recognize/jobs/${j.id}/claim`, { method: 'POST' }); toast('已领取'); close(); loadRecognize(); } catch (e) { fail(e); } };
  $('rnote').onclick = async () => { try { await call(`/recognize/jobs/${j.id}/note`, { method: 'POST', json: { note: $('rn2').value } }); toast('已记录'); close(); loadRecognize(); } catch (e) { fail(e); } };
  $('rr').onclick = async () => {
    const items = [...document.querySelectorAll('input[data-item]')].map((el) => ({ id: Number(el.dataset.item), selected_title: el.value.trim() })).filter((x) => x.selected_title);
    try { await call(`/recognize/jobs/${j.id}/resolve`, { method: 'POST', json: { items, note: $('rn2').value } }); toast('已审结，用户可确认'); close(); loadRecognize(); } catch (e) { fail(e); }
  };
});

// ---------------------------------------------------------------- users & logs
async function loadUsers() {
  const q = $('uq').value.trim(); const r = await call('/users?' + new URLSearchParams(q ? { q } : {})).catch(fail); if (!r) return;
  $('utb').innerHTML = r.items.map((u) => `<tr><td>${esc(u.display_name || u.id.slice(0, 8))}${u.banned ? ' <span class="chip p">封禁</span>' : ''}<div class="mut" style="font-size:11px">${esc(u.id)}</div></td><td>${T(u.created_at)}</td><td><b>${u.balance}</b></td><td><button class="b" data-u="${u.id}">详情</button></td></tr>`).join('') || '<tr><td colspan="4" class="mut">没有用户</td></tr>';
}
$('ub').onclick = loadUsers;
$('utb').addEventListener('click', async (ev) => {
  const b = ev.target.closest('button[data-u]'); if (!b) return;
  const u = await call('/users/' + b.dataset.u).catch(fail); if (!u) return;
  $('ud').innerHTML = `<b>${esc(u.display_name || u.id)}</b><div class="kv"><span class="mut">豆余额</span><b>${u.balance}</b></div>
  ${me && me.role === 'admin' ? `<div style="display:flex;gap:6px;margin:8px 0"><input class="fi2" id="ad" style="width:80px" placeholder="±豆"><input class="fi2" id="an" style="flex:1" placeholder="原因（必填）"><button class="b k" id="ab">调整</button></div>
  <div style="display:flex;gap:6px;margin:8px 0"><input class="fi2" id="rb" style="width:80px" placeholder="退豆数"><input class="fi2" id="rn" style="flex:1" placeholder="退款原因（必填）"><button class="b" id="rf">按实付价退款</button></div>` : ''}
  <div style="font-weight:700;margin-top:8px">流水</div><table>${u.ledger.map((l) => `<tr><td>${T(l.created_at)}</td><td>${esc(l.kind)}</td><td><b>${l.delta > 0 ? '+' : ''}${l.delta}</b></td><td>${l.balance_after}</td><td class="w mut">${esc(l.note)}</td></tr>`).join('')}</table>
  <div style="font-weight:700;margin-top:8px">订单</div><table>${u.orders.map((o) => `<tr><td>${o.order_no}</td><td>${o.kind}</td><td>${chip(o.status)}</td><td>${T(o.created_at)}</td></tr>`).join('')}</table>`;
  if ($('ab')) $('ab').onclick = async () => { try { await call(`/users/${u.id}/adjust`, { method: 'POST', json: { delta: Number($('ad').value), note: $('an').value, request_id: crypto.randomUUID() } }); toast('已调整'); b.click(); loadUsers(); } catch (e) { fail(e); } };
  if ($('rf')) $('rf').onclick = async () => {
    try {
      const beans = Number($('rb').value);
      const pre = await call(`/users/${u.id}/bean-refund?beans=${beans}`);
      if (!confirm(`确认退 ${pre.beans} 豆，按实付价 ¥${(pre.amount_fen/100).toFixed(2)} 记录退款？此操作不可撤销。`)) return;
      await call(`/users/${u.id}/bean-refund`, { method: 'POST', json: { beans: pre.beans, expected_fen: pre.amount_fen, confirm: true, request_id: crypto.randomUUID(), note: $('rn').value } });
      toast('已退豆'); b.click(); loadUsers();
    } catch (e) { fail(e); }
  };
});
async function loadLogs() {
  const r = await call('/api/v1/admin/audit-logs?limit=100').catch(fail); if (!r) return;
  const items = r.items || r;
  $('ltb').innerHTML = items.map((l) => `<tr><td>${T(l.created_at)}</td><td>${esc(l.actor_username || '系统')}</td><td>${esc(l.object_type)} · ${esc(String(l.object_id).slice(0, 24))}</td><td>${esc(l.action)}</td><td>${esc(l.ip)}</td><td class="w"><pre>${esc(JSON.stringify(l.after || l.after_json || {}, null, 0)).slice(0, 300)}</pre></td></tr>`).join('');
}

// ---------------------------------------------------------------- boot
document.querySelectorAll('.sd a').forEach((a) => (a.onclick = () => show(a.dataset.v)));
$('mk').addEventListener('click', (ev) => { if (ev.target.id === 'mk') close(); });
$('lb').onclick = async () => {
  try { const r = await call('/api/v1/admin/auth/login', { method: 'POST', json: { username: $('lu').value, password: $('lp').value } }); me = { username: r.username, role: r.role }; $('who').textContent = `${r.username} · ${r.role}`; show('orders'); } catch (e) { $('le').textContent = e.message; }
};
call('/api/v1/admin/auth/me').then((r) => { me = r; $('who').textContent = `${r.username} · ${r.role}`; show('orders'); }).catch(() => show('login'));
