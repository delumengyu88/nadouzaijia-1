var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var buy = require('../../utils/buy')
var memberPay = require('../../utils/member-pay')

// 灵石铺：灵石按个买。会员档在本页直接付款，规则与会员页同一套。
function create(tab) {
  return {
    data: {
      statusBarHeight: 20,
      navHeight: 64,
      tab: tab,
      guest: false,
      balanceText: '--',
      gemPrice: '¥99',
      qty: 1,
      maxQty: 99,
      qtyPrice: '¥99',
      selectedTitle: '1 灵石 · ¥99',
      tiers: [],
      paying: false,
      agreed: false,
      frozen: false,
      splitText: '',
      current: null,
      picked: '',
      sheet: '',
      upName: '',
      upPrice: '',
      upDays: 30,
      daysLeft: 0
    },
    onLoad: function (query) {
      var box = nav.layout()
      box.tab = tab
      if (query && Number(query.qty) > 0) box.qty = Number(query.qty)
      this.gemFen = 9900
      this.setData(box)
    },
    onShow: function () {
      if (tab) {
        nav.syncTab(this, 3)
        this.paintDot()
      }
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
        if (body.gem_fen) self.gemFen = body.gem_fen
        self.packTiers = body.member_tiers || []
        self.setData({
          gemPrice: view.yuanLabel(self.gemFen),
          maxQty: body.gem_max_qty || 99
        })
        self.price()
        return body
      }, ui.fail)
      var member = guest ? Promise.resolve(null) : api.member().then(null, function () { return null })
      var ready = Promise.all([packs, member]).then(function (got) {
        memberPay.mount(self, got[1], (got[0] && got[0].member_tiers) || self.packTiers || [])
        memberPay.render(self, self.data.picked)
      })
      if (guest) return ready
      var balance = api.beans(1).then(function (body) {
        var recharge = Number(body.recharge_balance)
        var gift = Number(body.gift_balance)
        self.setData({
          balanceText: String(body.balance),
          frozen: !!body.frozen,
          splitText: isFinite(recharge) && isFinite(gift) ? ('充值 ' + recharge + ' · 赠送 ' + gift) : ''
        })
      }, function () {})
      return Promise.all([ready, balance])
    },
    price: function () {
      var qty = this.data.qty
      var amount = view.yuanLabel(qty * this.gemFen)
      this.setData({ qtyPrice: amount, selectedTitle: qty + ' 灵石 · ' + amount })
    },
    minus: function () {
      if (this.data.qty <= 1) return
      this.setData({ qty: this.data.qty - 1 })
      this.price()
    },
    plus: function () {
      if (this.data.qty >= this.data.maxQty) {
        ui.tell('一次最多买 ' + this.data.maxQty + ' 个')
        return
      }
      this.setData({ qty: this.data.qty + 1 })
      this.price()
    },
    login: function () {
      wx.navigateTo({ url: '/pages/login/index' })
    },
    openLedger: function () {
      wx.navigateTo({ url: '/pages/beans/index' })
    },
    openGive: function () {
      if (!guard.ensure()) return
      wx.navigateTo({ url: '/pages/give/index' })
    },
    openMember: function (e) {
      var id = e && e.currentTarget && e.currentTarget.dataset.id
      if (!guard.ensure()) return
      if (!memberPay.select(this, id)) return
      memberPay.pay(this)
    },
    closeSheet: function () { this.setData({ sheet: '' }) },
    doPay: function () { memberPay.settle(this) },
    noop: function () {},
    paintDot: function () {
      var self = this
      if (!guard.loggedIn()) { nav.setDot(self, false); return }
      api.unlockedBadge().then(function (body) {
        nav.setDot(self, body && body.has_new)
      }, function () {})
    },
    back: function () { nav.back('/pages/shop/index') },
    home: function () { nav.home() },
    toggleAgree: function () {
      this.setData({ agreed: !this.data.agreed })
    },
    openDoc: function (e) {
      wx.navigateTo({ url: '/pages/legal-doc/index?id=' + e.currentTarget.dataset.id })
    },
    service: function () {
      wx.navigateTo({ url: '/pages/service/index' })
    },
    pay: function () {
      var self = this
      if (self.data.paying) return
      if (self.data.frozen) {
        ui.tell('账户因退款冻结，请联系客服')
        return
      }
      if (!self.data.agreed) {
        ui.tell('请先阅读并同意协议')
        return
      }
      if (!guard.ensure()) return
      var qty = self.data.qty
      self.setData({ paying: true })
      buy.gems(qty).then(function (done) {
        self.setData({ paying: false })
        ui.tell(done.arrived ? '已到账 ' + qty + ' 灵石' : '支付结果确认中，请稍后查看')
        self.load()
        if (done.arrived && !tab) {
          try { wx.setStorageSync('nadou.payHint', '已到账 ' + qty + ' 灵石') } catch (err) {}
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
