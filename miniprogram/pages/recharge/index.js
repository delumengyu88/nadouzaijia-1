var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var buy = require('../../utils/buy')

function yuan(fen) {
  return view.yuanLabel(fen)
}

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    guest: false,
    frozen: false,
    paying: false,
    qty: 1,
    maxQty: 99,
    gemFen: 2900,
    gemPrice: '¥29',
    picked: 'luxury',
    packages: [],
    payText: '¥999',
    paySub: '已选 100 颗'
  },
  onLoad: function () {
    this.setData(nav.layout())
  },
  onShow: function () {
    this.load()
  },
  onPullDownRefresh: function () {
    this.load().then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  load: function () {
    var self = this
    var guest = !guard.loggedIn()
    this.setData({ guest: guest })
    var packs = api.packages().then(function (body) {
      var gemFen = body.gem_fen || 2900
      var rows = (body.packages || []).filter(function (row) { return row.id && row.id !== 'gem' })
      self.setData({
        gemFen: gemFen,
        gemPrice: yuan(gemFen),
        maxQty: body.gem_max_qty || 99,
        packages: rows.map(function (row) {
          return {
            id: row.id,
            title: row.title || row.id,
            beans: Number(row.beans) || 0,
            price: yuan(Number(row.amount_fen) || 0),
            amount_fen: Number(row.amount_fen) || 0
          }
        })
      })
      self.syncPay()
    }, ui.fail)
    if (guest) return packs
    return Promise.all([
      packs,
      api.me().then(function (me) { self.setData({ frozen: !!(me && me.frozen) }) }, function () {})
    ])
  },
  syncPay: function () {
    var picked = this.data.picked
    if (picked === 'gem') {
      this.setData({
        payText: yuan(this.data.qty * this.data.gemFen),
        paySub: '已选 ' + this.data.qty + ' 颗'
      })
      return
    }
    var row = (this.data.packages || []).filter(function (item) { return item.id === picked })[0]
    if (!row && this.data.packages.length) {
      row = this.data.packages[this.data.packages.length - 1]
      picked = row.id
    }
    this.setData({
      picked: picked,
      payText: row ? row.price : '¥0',
      paySub: row ? ('已选 ' + row.beans + ' 颗') : ''
    })
  },
  pick: function (e) {
    this.setData({ picked: e.currentTarget.dataset.id })
    this.syncPay()
  },
  minus: function () {
    if (this.data.qty <= 1) return
    this.setData({ qty: this.data.qty - 1, picked: 'gem' })
    this.syncPay()
  },
  plus: function () {
    if (this.data.qty >= this.data.maxQty) {
      ui.tell('一次最多买 ' + this.data.maxQty + ' 颗')
      return
    }
    this.setData({ qty: this.data.qty + 1, picked: 'gem' })
    this.syncPay()
  },
  explain: function () {
    wx.navigateTo({ url: '/pages/legal-doc/index?id=member' })
  },
  pay: function () {
    var self = this
    if (self.data.paying) return
    if (!guard.loggedIn()) {
      wx.navigateTo({ url: '/pages/login/index' })
      return
    }
    if (self.data.frozen) {
      ui.tell('账户因退款冻结，请联系客服')
      return
    }
    var packageId = self.data.picked === 'gem' ? 'gem' : self.data.picked
    var qty = packageId === 'gem' ? self.data.qty : 1
    self.setData({ paying: true })
    buy.rechargeOffer(packageId, qty).then(function (done) {
      self.setData({ paying: false })
      if (!done.arrived) {
        ui.tell('支付结果确认中，请到灵石明细查看')
        return
      }
      ui.tell('支付成功')
      self.load()
    }, function (error) {
      self.setData({ paying: false })
      ui.fail(error)
    })
  },
  back: function () { nav.back('/pages/me/index') },
  home: function () { nav.home() }
})
