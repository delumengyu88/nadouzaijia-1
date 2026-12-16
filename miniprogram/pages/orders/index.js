var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var text = require('../../utils/order-text')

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
  setStatus: function (e) {
    var status = e.currentTarget.dataset.status
    if (!status || status === this.data.status) return
    this.setData({ status: status, items: [], loaded: false })
    this.load()
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/order/index?no=' + e.currentTarget.dataset.no })
  },
  goShop: function () { wx.switchTab({ url: '/pages/shop/index' }) },
  back: function () { nav.back('/pages/me/index') },
  home: function () { nav.home() }
})
