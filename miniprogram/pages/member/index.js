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
    frozen: false,
    daysLeft: 0,
    payPage: 'member',
    paySheet: { show: false, rows: [] }
  },
  onLoad: function (query) {
    this.setData(nav.layout())
    this.want = (query && query.tier) || ''
  },
  onShow: function () {
    var self = this
    this.load().then(function () { memberPay.resume(self) }, function () {})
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
    memberPay.openMember(this, e.currentTarget.dataset.id)
  },
  openDoc: function (e) {
    var id = (e.detail && e.detail.id) || (e.currentTarget && e.currentTarget.dataset && e.currentTarget.dataset.id)
    if (!id) return
    wx.navigateTo({ url: '/pages/legal-doc/index?id=' + id })
  },
  closeSheet: function () {
    this.setData({ paySheet: { show: false, rows: [] } })
  },
  confirmSheet: function () { memberPay.settle(this) },
  prepareShot: function (which) {
    var tiers = this.data.tiers || []
    var current = this.data.current
    var id = ''
    if (which === 'renew' && current) id = current.id
    if (which === 'upgrade') {
      tiers.forEach(function (row) {
        if (!id && current && row.id !== current.id && row.state !== 'dis') id = row.id
      })
    }
    if (which === 'std' || !id) {
      tiers.forEach(function (row) { if (row.name === '标准') id = row.id })
      if (!id && tiers[1]) id = tiers[1].id
    }
    if (id) memberPay.openMember(this, id)
    return id ? '1' : ''
  },
  service: function () { wx.navigateTo({ url: '/pages/service/index' }) },
  back: function () { nav.back('/pages/shop/index') },
  home: function () { nav.home() }
})
