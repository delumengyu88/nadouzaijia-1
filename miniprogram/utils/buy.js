// 3.9 购买：灵石按个买（package_id = gem, qty），会员按档位买。
// 灵石和会员两端都走虚拟支付（要先取 wx.login 的 code）。来源和取证仍走微信支付。
var api = require('../api/v3')
var pay = require('./pay')

var channels = null

function loadChannels() {
  if (channels) return Promise.resolve(channels)
  return api.packages().then(function (body) {
    channels = body.channels || {
      recharge_channel: 'xpay',
      recharge_channel_ios: 'xpay',
      recharge_channel_android: 'xpay'
    }
    return channels
  }, function () {
    return {
      recharge_channel: 'xpay',
      recharge_channel_ios: 'xpay',
      recharge_channel_android: 'xpay'
    }
  })
}

function arrived(result) {
  var order = (result && result.order) || {}
  return !!(order.status && order.status !== 'unpaid' && order.status !== 'closed')
}

function finish(created) {
  if (created && created.acceptance_settle && created.order && created.order.order_no) {
    return api.acceptanceSettle(created.order.order_no).then(function (body) {
      return { arrived: true, result: body }
    })
  }
  if (created.replayed && !created.wechat_pay && !created.virtual_payment && created.order && created.order.status === 'unpaid') {
    throw new Error('请重新发起支付')
  }
  return pay.checkout(created).then(function (result) {
    return { arrived: arrived(result), result: result }
  })
}

function gems(qty) {
  return loadChannels().then(function (map) {
    return pay.codeFor(pay.channelFor(map, 'recharge'))
  }).then(function (code) {
    return api.recharge('gem', api.requestId(), code, pay.clientOs(), qty)
  }).then(finish)
}

function member(tierId) {
  return loadChannels().then(function (map) {
    return pay.codeFor(pay.channelFor(map, 'recharge'))
  }).then(function (code) {
    return api.memberOrder(tierId, api.requestId(), code, pay.clientOs())
  }).then(finish)
}

module.exports = { gems: gems, member: member, arrived: arrived }
