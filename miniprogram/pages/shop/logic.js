var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var pay = require('../../utils/pay')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

function create(tab) {
  return {
    data: {
      statusBarHeight: 20,
      navHeight: 64,
      tab: tab,
      balanceText: '--',
      packages: [],
      selectedId: '',
      selectedTitle: '请选择',
      paying: false
    },
    onLoad: function () {
      var box = nav.layout()
      box.tab = tab
      this.setData(box)
    },
    onShow: function () {
      if (tab) nav.syncTab(this, 1)
      if (!guard.ensure()) return
      this.load()
    },
    onPullDownRefresh: function () {
      var self = this
      this.load().then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
    },
    load: function () {
      var self = this
      var packs = api.packages().then(function (body) {
        var list = (body.packages || []).filter(function (item) { return item.kind !== 'pass' }).map(function (item) {
          return {
            id: item.id,
            beans: item.beans,
            hint: view.packageHint(item.discount),
            discountText: view.discountText(item.discount),
            rateOn: Number(item.discount) < 0.99,
            price: view.yuanLabel(item.amount_fen)
          }
        })
        var selected = self.data.selectedId
        if (!list.some(function (item) { return item.id === selected })) selected = list.length ? list[list.length - 1].id : ''
        var title = '请选择'
        list.forEach(function (item) { if (item.id === selected) title = item.beans + ' 豆' })
        self.channels = body.channels || { recharge_channel: body.channel || 'jsapi' }
        self.setData({ packages: list, selectedId: selected, selectedTitle: title })
      }, ui.fail)
      var balance = api.beans(1).then(function (body) {
        self.setData({ balanceText: String(body.balance) })
      }, function () {})
      return Promise.all([packs, balance])
    },
    choose: function (e) {
      var id = e.currentTarget.dataset.id
      var title = '请选择'
      this.data.packages.forEach(function (item) { if (item.id === id) title = item.beans + ' 豆' })
      this.setData({ selectedId: id, selectedTitle: title })
    },
    openLedger: function () {
      wx.navigateTo({ url: '/pages/beans/index' })
    },
    back: function () { nav.back('/pages/shop/index') },
    pay: function () {
      var self = this
      if (self.data.paying) return
      if (!guard.ensure()) return
      var pkg = null
      self.data.packages.forEach(function (item) { if (item.id === self.data.selectedId) pkg = item })
      if (!pkg) {
        ui.tell('请选择套餐')
        return
      }
      self.setData({ paying: true })
      pay.codeFor(pay.channelFor(self.channels, 'recharge')).then(function (code) {
        return api.recharge(pkg.id, api.requestId(), code, pay.clientOs())
      }).then(function (created) {
        if (created.replayed && (!created.wechat_pay && !created.virtual_payment) && created.order && created.order.status === 'unpaid') {
          throw new Error('请重新发起支付')
        }
        return pay.checkout(created)
      }).then(function (result) {
        self.setData({ paying: false })
        var order = (result && result.order) || {}
        var arrived = order.status && order.status !== 'unpaid' && order.status !== 'closed'
        ui.tell(arrived ? '充值成功' : '支付结果确认中，请稍后在明细里查看')
        self.load()
        if (arrived && !tab) {
          try { wx.setStorageSync('nadou.payHint', '充值成功，请再点一次') } catch (err) {}
          setTimeout(function () { wx.navigateBack() }, 500)
        }
      }, function (error) {
        self.setData({ paying: false })
        ui.fail(error)
        self.load()
      })
    }
  }
}

module.exports = { create: create }
