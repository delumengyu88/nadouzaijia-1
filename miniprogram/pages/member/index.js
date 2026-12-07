var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var memberPay = require('../../utils/member-pay')

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    guest: false,
    current: null,
    expiredText: '',
    tiers: [],
    picked: '',
    paySub: '',
    payMain: '请选择档位',
    payUntil: '',
    paying: false,
    agreed: false,
    frozen: false,
    daysLeft: 0,
    sheet: '',
    upName: '',
    upPrice: '',
    upDays: 30
  },
  onLoad: function (query) {
    this.setData(nav.layout())
    this.want = (query && query.tier) || ''
  },
  onShow: function () {
    this.load()
  },
  load: function () {
    var self = this
    var guest = !guard.loggedIn()
    this.setData({ guest: guest })
    var state = guest ? Promise.resolve(null) : api.member().then(null, function () { return null })
    var packs = api.packages().then(function (body) { return body.member_tiers || [] }, function () { return [] })
    return Promise.all([state, packs]).then(function (got) {
      var st = got[0]
      var list = memberPay.mount(self, st, got[1])
      if (!guest) {
        api.me().then(function (me) {
          self.setData({ frozen: !!(me && me.frozen) })
        }, function () {})
      }
      var pick = self.data.picked || self.want
      var current = self.data.current
      if (!pick) {
        var rank = -1
        list.forEach(function (t, i) { if (current && t.id === current.id) rank = i })
        if (current) pick = (list[rank + 1] || list[rank] || {}).id
        else pick = (list[Math.min(1, list.length - 1)] || {}).id
      }
      memberPay.render(self, pick)
    })
  },
  choose: function (e) {
    memberPay.select(this, e.currentTarget.dataset.id)
  },
  toggleAgree: function () {
    this.setData({ agreed: !this.data.agreed })
  },
  openDoc: function (e) {
    wx.navigateTo({ url: '/pages/legal-doc/index?id=' + e.currentTarget.dataset.id })
  },
  closeSheet: function () {
    this.setData({ sheet: '' })
  },
  noop: function () {},
  pay: function () { memberPay.pay(this) },
  doPay: function () { memberPay.settle(this) },
  service: function () { wx.navigateTo({ url: '/pages/service/index' }) },
  back: function () { nav.back('/pages/shop/index') },
  home: function () { nav.home() }
})
