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
  var items = order.items || []
  var names = []
  var platforms = []
  items.forEach(function (item) {
    if (item.program_name && names.indexOf(item.program_name) < 0) names.push(item.program_name)
    var platform = item.platform_name || ''
    if (platform && platforms.indexOf(platform) < 0) platforms.push(platform)
  })
  if (!names.length) return order.order_no
  if (order.kind === 'unlock') {
    if (names.length === 1) return '《' + names[0] + '》'
    return '批量解锁 · ' + names.length + ' 个节目'
  }
  var title = '《' + names[0] + '》'
  if (names.length > 1) title += ' 等 ' + names.length + ' 个节目'
  if (platforms.length === 1) title += ' · ' + platforms[0]
  else if (platforms.length > 1) title += ' · ' + platforms[0] + ' 等'
  return title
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
          var statusText = order.status_text || ''
          if (order.kind === 'evidence' && order.status === 'refunding') statusText = '未取回 · 退款中'
          return {
            order_no: order.order_no,
            title: lineTitle(order),
            status_text: statusText,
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
