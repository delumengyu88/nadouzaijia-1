var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var text = require('../../utils/order-text')
var cancelOrder = require('../../utils/cancel-order')

var TABS = [
  { id: 'all', name: '全部' },
  { id: 'unpaid', name: '待付款' },
  { id: 'pending', name: '待接单' },
  { id: 'accepted', name: '已接单' },
  { id: 'done', name: '已成交' },
  { id: 'void', name: '已作废' }
]

function toneOf(order) {
  var s = order.status
  if (s === 'refunded' || s === 'refunding' || s === 'closed') return 'danger'
  var tone = text.tone(order)
  if (tone === 'ok' || tone === 'done' || tone === 'green') return 'success'
  if (tone === 'warn' || tone === 'pink') return 'warning'
  if (tone === 'bad' || tone === 'red') return 'danger'
  return 'mute'
}

Page({
  data: { status: 'all', tabs: TABS, items: [], loaded: false },
  onLoad: function (query) {
    this.setData(nav.layout())
    var status = (query && query.status) || 'all'
    if (TABS.some(function (item) { return item.id === status })) this.setData({ status: status })
  },
  onShow: function () {
    if (!guard.loggedIn()) {
      this.setData({ loaded: true, items: [] })
      return
    }
    this.load()
  },
  onPullDownRefresh: function () {
    var job = guard.loggedIn() ? this.load() : Promise.resolve()
    job.then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  load: function () {
    var self = this
    var status = this.data.status
    return api.orders('errand', 50, 0, status).then(function (body) {
      if (self.data.status !== status) return
      var items = (body.items || []).map(function (order) {
        var s = order.status
        var action = '查看进度'
        var actionClass = 'soft'
        if (s === 'unpaid') { action = '去支付'; actionClass = 'pri' }
        else if (s === 'done') action = '查看交付物'
        else if (s === 'closed' || s === 'refunded') { action = '查看原因'; actionClass = 'ghost' }
        var toneClass = 'acc'
        if (s === 'unpaid') toneClass = 'unpaid'
        else if (s === 'done') toneClass = 'done'
        else if (s === 'closed' || s === 'refunded' || s === 'refunding') toneClass = 'void'
        return {
          order_no: order.order_no,
          kindText: text.kindText(order),
          title: text.title(order),
          status_text: text.statusText(order),
          tone: toneOf(order),
          toneClass: toneClass,
          action: action,
          actionClass: actionClass,
          unpaid: s === 'unpaid',
          sub: text.price(order),
          when: view.dateTime(order.created_at)
        }
      })
      self.setData({ loaded: true, items: items })
      api.orderSummary().then(function (sum) {
        var tabs = TABS.map(function (tab) {
          var badge = 0
          if (tab.id === 'unpaid') badge = Number(sum.unpaid_count || sum.unpaid) || 0
          if (tab.id === 'pending') badge = Number(sum.pending) || 0
          return { id: tab.id, name: tab.name, badge: badge || '' }
        })
        self.setData({ tabs: tabs })
      }, function () {})
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  setStatus: function (e) {
    var status = e.currentTarget.dataset.status
    if (!status || status === this.data.status) return
    this.setData({ status: status, items: [], loaded: false })
    this.load()
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/order/index?no=' + e.currentTarget.dataset.no })
  },
  cancel: function (e) {
    var self = this
    var no = e.currentTarget.dataset.no
    cancelOrder.confirmCancel(no).then(function (changed) {
      if (changed) self.load()
    })
  },
  goShop: function () { wx.switchTab({ url: '/pages/searches/index' }) },
  back: function () { nav.back('/pages/me/index') },
  home: function () { nav.home() }
})
