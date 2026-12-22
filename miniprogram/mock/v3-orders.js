// 开发版 mode=mock 时，取证/来源下单、客服和订单详情走这里。
// 充值、解锁、来源询价不带联系方式，也不在这里拦截。
var contact = require('../utils/contact')

var PHONE = '13800138000'
var KF_URL = 'https://work.weixin.qq.com/kfid/demo'

function kf(enabled, mode, corpId, url) {
  return { enabled: enabled, mode: mode, corp_id: corpId || '', url: url || '' }
}

var supports = {
  contact: {
    wecom_qr_url: null,
    wecom_qr_note: '',
    wechat_kf: kf(true, 'contact', '', ''),
    work_hours: '工作日 9:30–18:30',
    reply_note: '非工作时间留言，次个工作日内回复',
    faq: [{ q: '搜索收费吗？', a: '搜索免费。APP 平台的结果直接看，其他平台用 1 灵石解锁。' }],
    url_ttl: null
  },
  wecom: {
    wecom_qr_url: 'https://example.invalid/support/qr.png',
    wecom_qr_note: '扫码添加企业微信客服',
    wechat_kf: kf(true, 'wecom', 'wwdemo', KF_URL),
    work_hours: '工作日 9:30–18:30',
    reply_note: '',
    faq: [{ q: '多久能联系我？', a: '提交后客服会通过企业微信联系你。' }],
    url_ttl: 300
  },
  off: {
    wecom_qr_url: null,
    wecom_qr_note: '',
    wechat_kf: kf(false, null, '', ''),
    work_hours: '',
    reply_note: '',
    faq: [],
    url_ttl: null
  },
  qrOnly: {
    wecom_qr_url: '/api/v3/support/qr',
    wecom_qr_note: '扫码添加企业微信客服',
    wechat_kf: kf(false, null, 'ignored', KF_URL),
    work_hours: '',
    reply_note: '',
    faq: [],
    url_ttl: null
  }
}

function orderView(kind, body) {
  body = body || {}
  var checked = contact.validate({
    phone: body.contact_phone || PHONE,
    wechat: body.contact_wechat,
    note: body.contact_note
  })
  return {
    order_no: kind === 'evidence' ? 'NE-MOCK-1' : 'NS-MOCK-1',
    kind: kind,
    status: 'pending',
    status_text: '待处理',
    beans: 0,
    amount_fen: kind === 'evidence' ? 99900 : 19900,
    tier_id: kind === 'evidence' ? 'h48' : undefined,
    tier_title: kind === 'evidence' ? '48 小时内交付' : undefined,
    tier_hours: kind === 'evidence' ? 48 : undefined,
    fail_fee_fen: kind === 'evidence' ? 20000 : undefined,
    created_at: '2026-11-29T10:00:00+08:00',
    contact_phone: checked.phone || null,
    contact_wechat: checked.wechat || null,
    contact_note: checked.note || null,
    items: [{ program_name: '示例节目', platform_name: '示例平台' }]
  }
}

function reject(code) {
  var err = new Error(contact.message(code) || '请检查输入')
  err.code = code
  err.status = 422
  return Promise.reject(err)
}

function check(body) {
  body = body || {}
  var checked = contact.validate({
    phone: body.contact_phone,
    wechat: body.contact_wechat,
    note: body.contact_note
  })
  if (checked.ok) return null
  if (!String(body.contact_phone || '').trim()) return reject('contact_required')
  if (checked.phoneErr) return reject('invalid_phone')
  if (checked.wechatErr) return reject('wechat_too_long')
  if (checked.noteErr) return reject('note_too_long')
  return reject('contact_required')
}

function match(path, data, options) {
  options = options || {}
  var method = options.method || 'GET'
  if (method === 'POST' && (path === '/api/v3/source/orders' || path === '/api/v3/evidence/orders')) {
    var kind = path.indexOf('evidence') >= 0 ? 'evidence' : 'source'
    if (kind === 'source' && data && data.expected_total === 0) {
      return Promise.resolve({ order: null, already_purchased: true, total: 0, replayed: false, support: supports.contact })
    }
    var bad = check(data)
    if (bad) return bad
    return Promise.resolve({ order: orderView(kind, data), replayed: false, support: supports.contact })
  }
  if (method === 'POST' && /\/api\/v3\/orders\/[^/]+\/cancel$/.test(path)) {
    var cancelParts = path.split('/')
    var cancelNo = cancelParts[cancelParts.length - 2]
    var cancelKind = cancelNo.indexOf('NE') === 0 ? 'evidence' : 'source'
    var closed = orderView(cancelKind, { contact_phone: PHONE })
    closed.order_no = cancelNo
    closed.status = 'closed'
    closed.status_text = '已关闭'
    closed.tab = 'void'
    closed.tab_text = '已作废'
    return Promise.resolve({ order: closed })
  }
  if (method === 'POST' && /\/api\/v3\/orders\/[^/]+\/repay$/.test(path)) {
    var parts = path.split('/')
    var repayNo = parts[parts.length - 2]
    var repayKind = repayNo.indexOf('NE') === 0 ? 'evidence' : 'source'
    var again = orderView(repayKind, { contact_phone: PHONE })
    again.order_no = repayNo
    again.status = 'unpaid'
    again.status_text = '待支付'
    again.continue_pay = { payable: true, reason: null, message: null }
    return Promise.resolve({
      order: again,
      payable: true,
      reused: true,
      wechat_pay: {
        timeStamp: '1700000000',
        nonceStr: 'example',
        package: 'prepay_id=example',
        signType: 'RSA',
        paySign: 'example'
      }
    })
  }
  if (method === 'GET' && path === '/api/v3/support') return Promise.resolve(supports.contact)
  if (method === 'GET' && path.indexOf('/api/v3/orders/') === 0) {
    var no = path.split('/').pop()
    if (no.indexOf('NE') !== 0 && no.indexOf('NS') !== 0) return null
    var orderKind = no.indexOf('NE') === 0 ? 'evidence' : 'source'
    return Promise.resolve(orderView(orderKind, { contact_phone: PHONE }))
  }
  return null
}

module.exports = {
  support: supports.contact,
  supports: supports,
  match: match,
  errors: ['contact_required', 'invalid_phone', 'wechat_too_long', 'note_too_long']
}
