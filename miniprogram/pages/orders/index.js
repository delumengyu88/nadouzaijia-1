var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

var TITLES = { unlock: '解锁记录', source: '来源记录', evidence: '取证记录' }

function clock(iso) {
  var matched = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/.exec(String(iso || ''))
  return matched ? matched[1] + ' ' + matched[2] : ''
}

function lineTitle(order) {
  var names = (order.items || []).map(function (item) { return item.program_name }).filter(Boolean)
  var unique = []
  names.forEach(function (name) { if (unique.indexOf(name) < 0) unique.push(name) })
  if (!unique.length) return order.order_no
  if (unique.length === 1) return unique[0]
  return unique[0] + ' 等 ' + unique.length + ' 个节目'
}

Page({
  data: { statusBarHeight: 20, navHeight: 64, title: '记录', kind: 'unlock', items: [], loaded: false },
  onLoad: function (query) {
    var box = nav.layout()
    var kind = TITLES[query.kind] ? query.kind : 'unlock'
    box.kind = kind
    box.title = TITLES[kind]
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
    return api.orders(this.data.kind, 50, 0).then(function (body) {
      self.setData({
        loaded: true,
        items: (body.items || []).map(function (order) {
          var sub = ''
          if (order.kind === 'unlock' || order.kind === 'source') sub = (order.beans || 0) + ' 豆'
          if (order.kind === 'evidence') sub = view.yuanLabel(order.amount_fen)
          return {
            order_no: order.order_no,
            title: lineTitle(order),
            status_text: order.status_text || '',
            tone: view.statusTone(order.status),
            sub: sub,
            when: clock(order.created_at)
          }
        })
      })
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/order/index?no=' + e.currentTarget.dataset.no })
  },
  back: function () { nav.back('/pages/me/index') }
})
