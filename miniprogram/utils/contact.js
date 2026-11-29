var PHONE = /^1[3-9]\d{9}$/
var WECHAT_MAX = 64
var NOTE_MAX = 200
var SUPPORT_KEY = 'nadou.support.v1'

function trim(value) {
  return String(value || '').trim()
}

function validate(input) {
  input = input || {}
  var phone = trim(input.phone)
  var wechat = trim(input.wechat)
  var note = trim(input.note)
  var phoneErr = ''
  var wechatErr = ''
  var noteErr = ''
  if (!phone) phoneErr = '请填写联系手机号'
  else if (!PHONE.test(phone)) phoneErr = '手机号格式不对'
  if (wechat.length > WECHAT_MAX) wechatErr = '微信号不超过 64 字'
  if (note.length > NOTE_MAX) noteErr = '备注不超过 200 字'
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
  if (code === 'invalid_phone') return '手机号格式不对'
  if (code === 'wechat_too_long') return '微信号不超过 64 字'
  if (code === 'note_too_long') return '备注不超过 200 字'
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
    if (support && (support.wecom_qr_url || support.wechat_kf || (support.faq && support.faq.length))) {
      wx.setStorageSync(SUPPORT_KEY, support)
    } else {
      wx.removeStorageSync(SUPPORT_KEY)
    }
  } catch (err) {}
}

function readSupport() {
  try {
    return wx.getStorageSync(SUPPORT_KEY) || null
  } catch (err) {
    return null
  }
}

function presentSupport(support) {
  var src = support || {}
  var kf = src.wechat_kf
  var show = false
  var label = '联系客服'
  var chat = null
  if (kf === true || kf === 'contact') show = true
  else if (kf && typeof kf === 'object') {
    label = kf.label || kf.text || label
    if (kf.url) chat = { corpId: kf.corp_id || kf.corpId || '', url: kf.url }
    else {
      var openType = kf.open_type || kf.opentype || 'contact'
      show = openType === 'contact' && kf.enabled !== false
    }
  } else if (typeof kf === 'string' && kf && kf !== '0' && kf !== 'false') {
    show = true
    if (kf !== 'contact' && kf !== 'true') label = kf
  }
  var faq = []
  ;(src.faq || []).forEach(function (item) {
    if (!item) return
    if (typeof item === 'string') faq.push({ q: item, a: '' })
    else faq.push({ q: item.q || item.question || item.title || '', a: item.a || item.answer || '' })
  })
  return {
    qr: src.wecom_qr_url || '',
    showContact: show,
    chat: chat,
    contactLabel: label,
    faq: faq.filter(function (item) { return item.q }),
    ready: !!(src.wecom_qr_url || show || chat || faq.length)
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
