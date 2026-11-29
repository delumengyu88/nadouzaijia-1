var PHONE = /^1[3-9]\d{9}$/
var WECHAT_MAX = 64
var NOTE_MAX = 200
var SUPPORT_KEY = 'nadou.support.v1'

function trim(value) {
  return String(value || '').trim()
}

function digits(value) {
  return String(value || '').replace(/[０-９]/g, function (ch) {
    return String.fromCharCode(ch.charCodeAt(0) - 0xFEE0)
  })
}

function normalizePhone(value) {
  var text = digits(value).trim().replace(/[\s\-()+]/g, '')
  if (text.indexOf('86') === 0 && text.length === 13) text = text.slice(2)
  return text
}

function validate(input) {
  input = input || {}
  var phone = normalizePhone(input.phone)
  var wechat = trim(input.wechat)
  var note = trim(input.note)
  var phoneErr = ''
  var wechatErr = ''
  var noteErr = ''
  if (!phone) phoneErr = '请填写联系手机号'
  else if (!PHONE.test(phone)) phoneErr = '请填写正确的大陆手机号'
  if (wechat.length > WECHAT_MAX) wechatErr = '微信号不能超过 64 字'
  if (note.length > NOTE_MAX) noteErr = '备注不能超过 200 字'
  return {
    ok: !phoneErr && !wechatErr && !noteErr,
    phone: phone,
    wechat: wechat,
    note: note,
    phoneErr: phoneErr,
    wechatErr: wechatErr,
    noteErr: noteErr
  }
}

function message(code) {
  if (code === 'contact_required') return '请填写联系手机号'
  if (code === 'invalid_phone') return '请填写正确的大陆手机号'
  if (code === 'wechat_too_long') return '微信号不能超过 64 字'
  if (code === 'note_too_long') return '备注不能超过 200 字'
  return ''
}

function fieldErrors(code) {
  var text = message(code)
  if (!text) return null
  if (code === 'wechat_too_long') return { wechatErr: text, phoneErr: '', noteErr: '' }
  if (code === 'note_too_long') return { noteErr: text, phoneErr: '', wechatErr: '' }
  return { phoneErr: text, wechatErr: '', noteErr: '' }
}

function payload(checked) {
  var body = { contact_phone: checked.phone }
  if (checked.wechat) body.contact_wechat = checked.wechat
  if (checked.note) body.contact_note = checked.note
  return body
}

function quoteBoughtAll(quote) {
  if (!quote || quote.total) return false
  return !!((quote.items || []).length)
}

function orderBoughtAll(result) {
  return !!(result && result.already_purchased === true && !result.order)
}

function keepSupport(support) {
  try {
    if (support && typeof support === 'object') wx.setStorageSync(SUPPORT_KEY, support)
    else wx.removeStorageSync(SUPPORT_KEY)
  } catch (err) {}
}

function readSupport() {
  try {
    return wx.getStorageSync(SUPPORT_KEY) || null
  } catch (err) {
    return null
  }
}

var KF_PREFIX = 'https://work.weixin.qq.com/kfid/'

function absoluteUrl(url) {
  if (!url) return ''
  if (url.indexOf('http://') === 0 || url.indexOf('https://') === 0) return url
  return require('../config').apiUrl(url)
}

function presentSupport(support) {
  var src = support || {}
  var kf = src.wechat_kf && typeof src.wechat_kf === 'object' ? src.wechat_kf : {}
  var enabled = kf.enabled === true
  var mode = enabled ? kf.mode : null
  var showContact = mode === 'contact'
  var url = typeof kf.url === 'string' ? kf.url : ''
  var chat = null
  if (mode === 'wecom' && kf.corp_id && url.indexOf(KF_PREFIX) === 0) {
    chat = { corpId: String(kf.corp_id), url: url }
  }
  var qr = typeof src.wecom_qr_url === 'string' && src.wecom_qr_url ? absoluteUrl(src.wecom_qr_url) : ''
  var faq = []
  ;(src.faq || []).forEach(function (item) {
    if (!item) return
    if (typeof item === 'string') faq.push({ q: item, a: '' })
    else faq.push({ q: item.q || item.question || item.title || '', a: item.a || item.answer || '' })
  })
  faq = faq.filter(function (item) { return item.q })
  return {
    qr: qr,
    qrNote: qr ? (src.wecom_qr_note || '') : '',
    showContact: showContact,
    chat: chat,
    contactLabel: '联系客服',
    workHours: src.work_hours || '',
    replyNote: src.reply_note || '',
    faq: faq,
    ready: !!(qr || showContact || chat || faq.length || src.work_hours || src.reply_note)
  }
}

module.exports = {
  validate: validate,
  message: message,
  fieldErrors: fieldErrors,
  payload: payload,
  quoteBoughtAll: quoteBoughtAll,
  orderBoughtAll: orderBoughtAll,
  keepSupport: keepSupport,
  readSupport: readSupport,
  presentSupport: presentSupport
}
