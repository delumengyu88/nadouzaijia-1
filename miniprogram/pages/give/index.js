var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var cover = require('../../utils/gift-cover')

function stamp(iso) {
  var m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(String(iso || ''))
  return m ? Number(m[2]) + '月' + Number(m[3]) + '日 ' + m[4] : ''
}

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    balance: 0,
    recharge: 0,
    frozen: false,
    amount: '',
    amountErr: '',
    busy: false,
    made: null
  },
  onLoad: function (query) {
    this.setData(nav.layout())
  },
  onShow: function () {
    if (!guard.ensure()) return
    var self = this
    api.me().then(function (me) {
      self.myName = me.display_name || ''
      var recharge = me.recharge_balance != null ? me.recharge_balance : (me.balance || 0)
      self.setData({ balance: recharge, recharge: recharge, frozen: !!me.frozen })
    }, function () {})
  },
  onAmount: function (e) {
    this.setData({ amount: String(e.detail.value || '').replace(/\D/g, ''), amountErr: '' })
  },
  step: function (e) {
    var dir = Number(e.currentTarget.dataset.dir) || 0
    var n = Math.max(1, (Number(this.data.amount) || 0) + dir)
    this.setData({ amount: String(n), amountErr: '' })
  },
  service: function () { wx.navigateTo({ url: '/pages/service/index' }) },
  make: function () {
    var self = this
    if (self.data.busy || self.data.made) return
    if (self.data.frozen) {
      ui.tell('账户因退款冻结，请联系客服')
      return
    }
    var n = Number(self.data.amount)
    if (!n || n < 1) {
      self.setData({ amountErr: '请选择要送的灵石数量' })
      return
    }
    if (n > self.data.balance) {
      self.setData({ amountErr: '余额不够，当前 ' + self.data.balance + ' 灵石' })
      return
    }
    self.setData({ busy: true })
    wx.showModal({
      title: '确认生成红包',
      content: '生成 ' + n + ' 灵石的红包，转发到微信后先领先得，你自己不能领。24 小时没人领会自动退回。',
      confirmText: '确认',
      success: function (res) {
        if (!res.confirm || self.data.made) {
          self.setData({ busy: false })
          return
        }
        if (!self.giftRequest) self.giftRequest = api.requestId()
        api.sendGift(n, self.giftRequest).then(function (body) {
          var gift = body.gift || {}
          gift.expiresText = stamp(gift.expires_at)
          self.gift = gift
          self.coverPath = ''
          self.setData({ busy: false, made: gift, balance: body.balance || 0 })
          cover.draw(gift.beans).then(function (path) { self.coverPath = path })
        }, function (error) {
          self.setData({ busy: false })
          ui.fail(error)
        })
      },
      fail: function () { self.setData({ busy: false }) }
    })
  },
  records: function () {
    wx.redirectTo({ url: '/pages/gifts/index' })
  },
  onShareAppMessage: function () {
    var gift = this.gift
    if (!gift) return { title: '飞刀帮', path: '/pages/home/index' }
    var share = {
      title: (this.myName || gift.from_name || '朋友') + '送你 ' + gift.beans + ' 灵石',
      path: gift.path || ('/pages/claim/index?id=' + gift.id)
    }
    if (this.coverPath) share.imageUrl = this.coverPath
    return share
  },
  back: function () { nav.back('/pages/beans/index') },
  home: function () { nav.home() }
})
