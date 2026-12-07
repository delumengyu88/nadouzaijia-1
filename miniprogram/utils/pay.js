var config = require('../config')
var session = require('../api/session')
var v3 = require('../api/v3')

// 灵石和会员两端都走虚拟支付。取证和来源仍走微信支付。
// 充值下单要带 client_os（只能是 ios 或 android）。电脑和开发者工具按 android 送。
// 真正拉起哪种支付，只看响应里的 wechat_pay 或 virtual_payment。

function device() {
  try {
    if (typeof wx.getDeviceInfo === 'function') return wx.getDeviceInfo() || {}
    if (typeof wx.getSystemInfoSync === 'function') return wx.getSystemInfoSync() || {}
  } catch (err) {}
  return {}
}

function xpayReady(pay) {
  if (typeof wx.requestVirtualPayment !== 'function') return '当前微信版本不支持虚拟支付，请更新微信后再试'
  var info = device()
  var platform = String(info.platform || '').toLowerCase()
  if (platform === 'ios') {
    var system = /(?:iOS|iPadOS)\s*(\d+)/i.exec(String(info.system || ''))
    if (!system || Number(system[1]) < 15) return 'Apple 支付需 iOS 15 或更高版本'
  }
  if (!pay || pay.mode !== 'short_series_goods') return '支付订单信息不完整，请重试'
  if (!pay.signData || !pay.paySig || !pay.signature) return '支付订单信息不完整，请重试'
  return ''
}

function blocked() {
  if (config.trialMode) return '体验版暂不支持支付'
  if (config.calibrating) return '数据校准中，暂不能支付'
  return ''
}

function clientOs() {
  return String(device().platform || '').toLowerCase() === 'ios' ? 'ios' : 'android'
}

function channelFor(channels, kind) {
  var map = channels || {}
  var os = clientOs()
  var found = map[kind + '_channel_' + os] || map[kind + '_channel']
  if (found) return found
  return kind === 'recharge' ? 'xpay' : 'jsapi'
}

function codeFor(channel) {
  if (channel !== 'xpay') return Promise.resolve('')
  return session.wxCode()
}

function jsapi(pay) {
  return new Promise(function (resolve, reject) {
    wx.requestPayment({
      timeStamp: String(pay.timeStamp || ''),
      nonceStr: pay.nonceStr,
      package: pay.package,
      signType: pay.signType || 'RSA',
      paySign: pay.paySign,
      success: function () { resolve() },
      fail: function (err) {
        var msg = (err && err.errMsg) || ''
        var error = new Error(msg.indexOf('cancel') !== -1 ? '已取消支付' : '支付未完成')
        error.code = msg.indexOf('cancel') !== -1 ? 'cancel' : 'pay_failed'
        reject(error)
      }
    })
  })
}

function virtualPay(pay) {
  var problem = xpayReady(pay)
  if (problem) return Promise.reject(new Error(problem))
  return new Promise(function (resolve, reject) {
    wx.requestVirtualPayment({
      mode: pay.mode,
      signData: pay.signData,
      paySig: pay.paySig,
      signature: pay.signature,
      success: function () { resolve() },
      fail: function (err) {
        var msg = (err && err.errMsg) || ''
        var error = new Error(msg.indexOf('cancel') !== -1 ? '已取消支付' : '支付未完成')
        error.code = msg.indexOf('cancel') !== -1 ? 'cancel' : 'pay_failed'
        reject(error)
      }
    })
  })
}

function checkout(created) {
  var stop = blocked()
  if (stop && (created.wechat_pay || created.virtual_payment)) {
    return Promise.reject(new Error(stop))
  }
  var paid = created.wechat_pay ? jsapi(created.wechat_pay) : created.virtual_payment ? virtualPay(created.virtual_payment) : Promise.resolve()
  return paid.then(function () {
    if (!created.order || !created.order.order_no) return created
    if (!created.wechat_pay && !created.virtual_payment) return created
    return v3.sync(created.order.order_no)
  })
}

module.exports = {
  clientOs: clientOs,
  channelFor: channelFor,
  codeFor: codeFor,
  checkout: checkout,
  xpayReady: xpayReady
}
