var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var text = require('../../utils/order-text')

var KINDS = [
  { id: 'all', name: '全部' },
  { id: 'unlock', name: '解锁' },
  { id: 'source', name: '来源' },
  { id: 'evidence', name: '取证' },
  { id: 'member', name: '会员' },
  { id: 'gem', name: '灵石' }
]

Page({
  data: { statusBarHeight: 20, navHeight: 64, kind: 'all', kinds: KINDS, items: [], loaded: false },
  onLoad: function (query) {
    var box = nav.layout()
    var kind = query && query.kind
    if (kind === 'recharge') kind = 'gem'
    box.kind = KINDS.some(function (k) { return k.id === kind }) ? kind : 'all'
    this.setData(box)
  },
  onShow: function () {
    if (!guard.ensure()) return
    this.load()
  },
  onPullDownRefresh: function () {
    this.load().then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  load: function () {
    var self = this
    var kind = this.data.kind
    return api.orders(kind, 50, 0).then(function (body) {
      if (self.data.kind !== kind) return
      self.setData({
        loaded: true,
        items: (body.items || []).map(function (order) {
          return {
            order_no: order.order_no,
            kindText: text.kindText(order),
            kindTone: '',
            title: text.title(order),
            status_text: text.statusText(order),
            tone: text.tone(order),
            sub: text.price(order),
            when: view.dateTime(order.created_at)
          }
        })
      })
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  setKind: function (e) {
    this.setData({ kind: e.currentTarget.dataset.kind, items: [], loaded: false })
    this.load()
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/order/index?no=' + e.currentTarget.dataset.no })
  },
  back: function () { nav.back('/pages/me/index') }
})
