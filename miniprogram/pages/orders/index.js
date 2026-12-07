var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var text = require('../../utils/order-text')

var KINDS = [
  { id: 'all', name: '全部' },
  { id: 'evidence', name: '取证' },
  { id: 'source', name: '获取来源' },
  { id: 'member', name: '会员' },
  { id: 'gem', name: '灵石' },
  { id: 'unlock', name: '解锁' }
]

function toneOf(order) {
  var tone = text.tone(order)
  if (tone === 'ok' || tone === 'done' || tone === 'green') return 'success'
  if (tone === 'warn' || tone === 'pink') return 'warning'
  if (tone === 'bad' || tone === 'red') return 'danger'
  return 'mute'
}

Page({
  data: { kind: 'all', kinds: KINDS, items: [], loaded: false },
  onShow: function () {
    nav.syncTab(this, 1)
    var flag = ''
    try { flag = wx.getStorageSync('nadou.ordersKind') || '' } catch (err) { flag = '' }
    if (flag) {
      try { wx.removeStorageSync('nadou.ordersKind') } catch (err) {}
      if (flag === 'recharge') flag = 'gem'
      if (KINDS.some(function (item) { return item.id === flag })) this.setData({ kind: flag })
    }
    this.paintDot()
    if (!guard.loggedIn()) {
      this.setData({ loaded: true, items: [] })
      return
    }
    this.load()
  },
  paintDot: function () {
    var self = this
    if (!guard.loggedIn()) { nav.setDot(self, false); return }
    api.unlockedBadge().then(function (body) {
      nav.setDot(self, body && body.has_new)
    }, function () {})
  },
  onPullDownRefresh: function () {
    var job = guard.loggedIn() ? this.load() : Promise.resolve()
    job.then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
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
            title: text.title(order),
            status_text: text.statusText(order),
            tone: toneOf(order),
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
    var kind = e.currentTarget.dataset.kind
    if (!kind || kind === this.data.kind) return
    this.setData({ kind: kind, items: [], loaded: false })
    this.load()
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/order/index?no=' + e.currentTarget.dataset.no })
  },
  goSearch: function () { wx.switchTab({ url: '/pages/home/index' }) }
})
