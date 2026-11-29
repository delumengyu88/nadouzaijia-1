// 开发版 mode=mock 时，取证/来源下单、客服和订单详情走这里。
// 充值、解锁、来源询价不带联系方式，也不在这里拦截。
var PHONE = '13800138000'

var support = {
  wecom_qr_url: '',
  wechat_kf: { open_type: 'contact', label: '微信客服' },
  faq: [{ q: '多久能联系我？', a: '提交后客服会通过企业微信联系你。' }]
}

function orderView(kind, body) {
  body = body || {}
  return {
    order_no: kind === 'evidence' ? 'NE-MOCK-1' : 'NS-MOCK-1',
    kind: kind,
    status: kind === 'evidence' ? 'pending' : 'pending',
    status_text: '待处理',
    beans: kind === 'source' ? 10 : 0,
    amount_fen: kind === 'evidence' ? 50000 : 0,
    created_at: '2026-11-29T10:00:00+08:00',
    contact_phone: body.contact_phone || PHONE,
    contact_wechat: body.contact_wechat || null,
    contact_note: body.contact_note || null,
    items: [{ program_name: '示例节目', platform_name: '示例平台' }]
  }
}

function reject(code) {
  var contact = require('../utils/contact')
  var err = new Error(contact.message(code) || '请检查输入')
  err.code = code
  err.status = 422
  return Promise.reject(err)
}

function check(body) {
  body = body || {}
  var phone = String(body.contact_phone || '')
  var wechat = String(body.contact_wechat || '')
  var note = String(body.contact_note || '')
  if (!phone.trim()) return reject('contact_required')
  if (!/^1[3-9]\d{9}$/.test(phone)) return reject('invalid_phone')
  if (wechat.length > 64) return reject('wechat_too_long')
  if (note.length > 200) return reject('note_too_long')
  return null
}

function match(path, data, options) {
  options = options || {}
  var method = options.method || 'GET'
  if (method === 'POST' && (path === '/api/v3/source/orders' || path === '/api/v3/evidence/orders')) {
    var kind = path.indexOf('evidence') >= 0 ? 'evidence' : 'source'
    if (kind === 'source' && data && data.expected_total === 0) {
      return Promise.resolve({ order: null, already_purchased: true, total: 0, replayed: false })
    }
    var bad = check(data)
    if (bad) return bad
    var order = orderView(kind, data)
    return Promise.resolve({ order: order, replayed: false, support: support })
  }
  if (method === 'GET' && path === '/api/v3/support') return Promise.resolve(support)
  if (method === 'GET' && path.indexOf('/api/v3/orders/') === 0) {
    var no = path.split('/').pop()
    if (no.indexOf('NE') !== 0 && no.indexOf('NS') !== 0) return null
    var kind = no.indexOf('NE') === 0 ? 'evidence' : 'source'
    return Promise.resolve(orderView(kind, { contact_phone: PHONE }))
  }
  return null
}

module.exports = {
  support: support,
  match: match,
  errors: ['contact_required', 'invalid_phone', 'wechat_too_long', 'note_too_long']
}
