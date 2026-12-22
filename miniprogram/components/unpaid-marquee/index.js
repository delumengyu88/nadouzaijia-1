var api = require('../../api/v3')
var guard = require('../../utils/guard')
var view = require('../../utils/view')

function dueTextOf(sum) {
  var unpaid = Number((sum && (sum.unpaid_count || sum.unpaid)) || 0)
  var amount = Number((sum && sum.unpaid_amount_fen) || 0)
  if (!unpaid) return ''
  return '你有 ' + unpaid + ' 笔订单待付款 ' + view.yuanLabel(amount)
}

Component({
  data: {
    visible: false,
    dueText: ''
  },
  lifetimes: {
    attached: function () {
      this.refresh()
    }
  },
  pageLifetimes: {
    show: function () {
      this.refresh()
    }
  },
  methods: {
    refresh: function () {
      var self = this
      if (!guard.loggedIn()) {
        self.setData({ visible: false, dueText: '' })
        self.triggerEvent('change', { visible: false })
        return
      }
      api.orderSummary().then(function (sum) {
        var text = dueTextOf(sum)
        var visible = !!text
        self.setData({ visible: visible, dueText: text })
        self.triggerEvent('change', { visible: visible })
      }, function () {
        self.setData({ visible: false, dueText: '' })
        self.triggerEvent('change', { visible: false })
      })
    },
    goPay: function () {
      wx.navigateTo({ url: '/pages/orders/index?status=unpaid' })
    }
  }
})
