var api = require('../api/v3')
var ui = require('./ui')

function confirmCancel(orderNo) {
  return new Promise(function (resolve) {
    if (!orderNo) {
      resolve(false)
      return
    }
    wx.showModal({
      title: '取消订单',
      content: '确认取消该笔待付款订单？取消后订单将归入「已作废」。',
      success: function (res) {
        if (!res.confirm) {
          resolve(false)
          return
        }
        ui.loading(true)
        api.cancelOrder(orderNo).then(function () {
          ui.loading(false)
          ui.tell('订单已取消')
          resolve(true)
        }, function (error) {
          ui.loading(false)
          var code = error && error.code
          if (code === 'bad_status' || code === 'already_paid' || (error && error.status === 409)) {
            ui.fail(error)
            resolve(true)
            return
          }
          ui.fail(error)
          resolve(false)
        })
      },
      fail: function () { resolve(false) }
    })
  })
}

module.exports = { confirmCancel: confirmCancel }
