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
  ({ orders: loadOrders, price: loadPrice, data: loadData, users: loadUsers, logs: loadLogs })[v]?.();
}
function dialog(html) { $('mkb').innerHTML = html; $('mk').classList.add('on'); }
function close() { $('mk').classList.remove('on'); }
const chip = (s) => `<span class="chip ${s === 'done' ? 'k' : s === 'refunding' || s === 'refunded' ? 'p' : s === 'pending' ? 'o' : 'i'}">${ST[s] || s}</span>`;

// ---------------------------------------------------------------- orders
const NOTES = {
  evidence: '客服依次点「接单 → 上传交付物 → 完成」。未取回时点「标记未取回」，<b>二次确认后全额原路退款</b>。',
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
  $('oth').innerHTML = `<tr><th>订单号</th><th>用户</th><th>内容</th><th>${money ? '金额' : '消耗'}</th><th>通道</th><th>下单时间</th><th>状态</th>${kind === 'evidence' || kind === 'source' ? '<th>交付物</th><th>操作</th>' : ''}</tr>`;
  $('otb').innerHTML = data.items.map((o) => {
    const d = o.deliverable || {}; const has = d.link && d.code && d.pdf_name;
    let act = '';
    if (o.status === 'pending') act = `<button class="b k" data-a="accept" data-o="${o.order_no}">接单</button>`;
    if (o.status === 'accepted') act = `<button class="b i" data-a="up" data-o="${o.order_no}">${has ? '重新上传' : '上传交付物'}</button> <button class="b k" ${has ? '' : 'disabled'} data-a="complete" data-o="${o.order_no}">完成</button>`;
    if (o.status === 'done') act = `<button class="b" data-a="up" data-o="${o.order_no}">查看交付物</button>`;
    if (kind === 'evidence' && (o.status === 'pending' || o.status === 'accepted')) act += ` <button class="b" data-a="miss" data-o="${o.order_no}">标记未取回</button>`;
    if (o.status === 'refunding' && o.channel === 'jsapi') act += ` <button class="b" data-a="rsync" data-o="${o.order_no}">查询退款</button>`;
    const amount = money ? '¥' + (o.amount_fen / 100).toFixed(0) : o.beans + ' 豆';
    const extra = kind === 'evidence' || kind === 'source' ? `<td>${has ? '<span class="chip i">已上传</span>' : '<span class="mut">未上传</span>'}</td><td>${act || '<span class="mut">—</span>'}</td>` : '';
    return `<tr><td>${o.order_no}</td><td>${esc(o.user_id).slice(0, 8)}</td><td class="w">${content(o)}</td><td><b>${amount}</b></td><td>${o.channel}</td><td>${T(o.created_at)}</td><td>${chip(o.status)}</td>${extra}</tr>`;
  }).join('') || '<tr><td colspan="9" class="mut">没有订单</td></tr>';
  $('opg').innerHTML = `共 ${data.total} 条 <button class="b" ${page ? '' : 'disabled'} id="pp">上一页</button><button class="b" ${(page + 1) * 50 < data.total ? '' : 'disabled'} id="pn">下一页</button>`;
  $('pp').onclick = () => { page--; loadOrders(); }; $('pn').onclick = () => { page++; loadOrders(); };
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
  dialog(`<h3>确认标记未取回？</h3><p>标记后订单变为「退款中」，<b>全额原路退回</b>，退款完成后变「已退款」。此操作不可撤销。</p>
  <div class="kv"><span class="mut">订单</span><b>${no}</b></div><div class="kv"><span class="mut">节目 · 平台</span><b>${content(o)}</b></div><div class="kv"><span class="mut">退款</span><b>¥${(o.amount_fen / 100).toFixed(0)}</b></div>
  <div style="text-align:right;margin-top:14px"><button class="b" id="c0">取消</button> <button class="b k" id="c1">确认并退款</button></div>`);
  $('c0').onclick = close;
  $('c1').onclick = async () => { try { const r = await call(`/orders/${no}/not-retrieved`, { method: 'POST', json: { confirm: true, reason: '未取回' } }); close(); toast(ST[r.status]); loadOrders(); } catch (e) { fail(e); } };
}
async function openUpload(no) {
  const o = await call('/orders/' + no); const d = o.deliverable || {};
  dialog(`<h3>上传${o.kind === 'evidence' ? '取证' : '来源'}交付物</h3><p>交付物只有两项：百度网盘链接 + 提取码，以及一份 PDF。用户在「我的」记录详情里查看。</p>
  <div class="kv"><span class="mut">订单</span><b>${no}</b></div><div class="kv"><span class="mut">节目 · 平台</span><b>${content(o)}</b></div>
  <div style="margin:8px 0 4px;font-weight:700">① 百度网盘链接</div><div style="display:flex;gap:8px"><input class="fi2" style="flex:1" id="ulk" value="${esc(d.link)}" placeholder="粘贴百度网盘分享链接"><input class="fi2" style="width:92px;text-align:center" id="ucd" value="${esc(d.code)}" placeholder="提取码"></div>
  <div style="margin:14px 0 2px;font-weight:700">② PDF 文档</div><label class="dz" style="display:block">点击选择 PDF<input type="file" accept="application/pdf" id="upf" style="display:none"></label>
  <div class="fl"><i>PDF</i><div style="flex:1"><b id="upn">${esc(d.pdf_name || '未上传')}</b><div class="mut" style="font-size:11px">${d.pdf_size ? (d.pdf_size / 1048576).toFixed(1) + ' MB' : ''}</div></div>${d.pdf_url ? `<a href="${esc(d.pdf_url)}" target="_blank">查看</a>` : ''}</div>
  <div style="text-align:right;margin-top:14px"><button class="b" id="c0">取消</button> <button class="b k" id="c1">保存交付物</button></div>`);
  $('upf').onchange = () => { $('upn').textContent = $('upf').files[0]?.name || ''; };
  $('c0').onclick = close;
  $('c1').onclick = async () => {
    try {
      await call(`/orders/${no}/deliverable`, { method: 'PUT', json: { link: $('ulk').value.trim(), code: $('ucd').value.trim() } });
      const f = $('upf').files[0];
      if (f) await call(`/orders/${no}/pdf`, { method: 'PUT', body: f, headers: { 'Content-Type': 'application/pdf', 'X-Filename': encodeURIComponent(f.name) } });
      close(); toast('交付物已保存'); loadOrders();
    } catch (e) { fail(e); }
  };
}
$('otabs').addEventListener('click', (ev) => { const s = ev.target.closest('span[data-t]'); if (!s) return; kind = s.dataset.t; page = 0; document.querySelectorAll('#otabs span').forEach((x) => x.classList.toggle('on', x === s)); loadOrders(); });
$('ob').onclick = () => { page = 0; loadOrders(); };
$('oe').onclick = () => { const q = new URLSearchParams({ kind }); if ($('os').value) q.set('status', $('os').value); location.href = API + '/orders/export?' + q; };

// ---------------------------------------------------------------- price & data config
const PRICE_FIELDS = [
  ['bean_price_fen', '豆单价（分）', '1 豆 = 18 元 → 1800'], ['unlock_beans', '解锁', '豆/节目'],
  ['source_beans', '获取来源（原价）', '豆/条'], ['source_discount_rate', '同平台多节目折扣', '0.5 = 五折'],
  ['source_discount_min_programs', '折扣起点', '同一平台节目数'], ['evidence_fen', '委托取证（分）', '50000 = ¥500'],
  ['evidence_refund_days', '取证退款有效期', '天'], ['recharge_channel', '充值通道', 'jsapi / xpay'],
  ['evidence_channel', '取证通道', 'jsapi / xpay'], ['evidence_xpay_product_id', '取证虚拟支付道具 id', 'xpay 时必填'],
  ['unlock_scope', '解锁口径', 'search / permanent / pass / free'], ['source_mode', '来源计价', 'beans / rmb'],
];
const DATA_FIELDS = [
  ['delay_days', '维权片单命中延迟', '天'], ['rights_action', '维权命中处理', 'delay=延迟 / exclude=不入库'],
  ['require_frame', '无截图不对外', 'true / false'], ['signed_url_ttl', '签名 URL 有效期', '秒'],
  ['blur_radius', '模糊半径', 'px'], ['fuzzy_limit', '模糊匹配个数上限', '每个检索词'], ['history_days', '数据保留', '天'],
  ['title_blacklist', '节目名黑名单（追加）', '逗号分隔；另会自动并入内置平台品牌和矩阵「平台」列'],
];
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
async function loadPrice() {
  const r = await call('/config/pricing').catch(fail); if (!r) return; pricing = r.value;
  $('pform').innerHTML = form(PRICE_FIELDS, pricing);
  $('ptb').innerHTML = pricing.packages.map((p, i) => `<tr><td>${esc(p.id)}</td><td><input class="fi2" style="width:70px" data-p="${i}" data-f="beans" value="${p.beans ?? ''}"></td><td><input class="fi2" style="width:90px" data-p="${i}" data-f="amount_fen" value="${p.amount_fen}"></td><td><input class="fi2" style="width:90px" data-p="${i}" data-f="title" value="${esc(p.title)}"></td><td><input class="fi2" style="width:110px" data-p="${i}" data-f="xpay_product_id" value="${esc(p.xpay_product_id || '')}"></td></tr>`).join('');
  $('phist').innerHTML = r.history.slice(0, 5).map((h) => `${T(h.created_at)} · ${esc(h.created_by)}`).join('<br>') || '—';
}
$('psave').onclick = async () => {
  const changes = readForm($('pform'), pricing);
  const pk = JSON.parse(JSON.stringify(pricing.packages)); let pchg = false;
  document.querySelectorAll('#ptb input').forEach((i) => { const p = pk[i.dataset.p], f = i.dataset.f; const v = f === 'beans' || f === 'amount_fen' ? Number(i.value) : i.value.trim(); if (p[f] !== v && !(v === '' && p[f] === undefined)) { p[f] = v; pchg = true; } });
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
    $('drep').textContent = note;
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
  $('utb').innerHTML = r.items.map((u) => `<tr><td>${esc(u.display_name || u.id.slice(0, 8))}${u.banned ? ' <span class="chip p">封禁</span>' : ''}<div class="mut" style="font-size:11px">${esc(u.id)}</div></td><td>${T(u.created_at)}</td><td><b>${u.balance}</b></td><td><button class="b" data-u="${u.id}">详情</button></td></tr>`).join('') || '<tr><td colspan="4" class="mut">没有用户</td></tr>';
}
$('ub').onclick = loadUsers;
$('utb').addEventListener('click', async (ev) => {
  const b = ev.target.closest('button[data-u]'); if (!b) return;
  const u = await call('/users/' + b.dataset.u).catch(fail); if (!u) return;
  $('ud').innerHTML = `<b>${esc(u.display_name || u.id)}</b><div class="kv"><span class="mut">豆余额</span><b>${u.balance}</b></div>
  ${me && me.role === 'admin' ? `<div style="display:flex;gap:6px;margin:8px 0"><input class="fi2" id="ad" style="width:80px" placeholder="±豆"><input class="fi2" id="an" style="flex:1" placeholder="原因（必填）"><button class="b k" id="ab">调整</button></div>` : ''}
  <div style="font-weight:700;margin-top:8px">流水</div><table>${u.ledger.map((l) => `<tr><td>${T(l.created_at)}</td><td>${esc(l.kind)}</td><td><b>${l.delta > 0 ? '+' : ''}${l.delta}</b></td><td>${l.balance_after}</td><td class="w mut">${esc(l.note)}</td></tr>`).join('')}</table>
  <div style="font-weight:700;margin-top:8px">订单</div><table>${u.orders.map((o) => `<tr><td>${o.order_no}</td><td>${o.kind}</td><td>${chip(o.status)}</td><td>${T(o.created_at)}</td></tr>`).join('')}</table>`;
  if ($('ab')) $('ab').onclick = async () => { try { await call(`/users/${u.id}/adjust`, { method: 'POST', json: { delta: Number($('ad').value), note: $('an').value, request_id: crypto.randomUUID() } }); toast('已调整'); b.click(); loadUsers(); } catch (e) { fail(e); } };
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
