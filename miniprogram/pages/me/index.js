var api = require('../../api/v3')
var sessionState = require('../../api/state')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var dev = require('../../utils/dev-only')

var ROWS = [
  { name: '邀请好友', url: '/pages/invite/index', icon: '/assets/design/icon-line-invite.png' },
  { name: '灵石红包', url: '/pages/gifts/index', icon: '/assets/design/icon-line-gift.png' },
  { name: '平台监测需求', url: '/pages/platform-request/index', iconName: 'radar' },
  { name: '联系客服', url: '/pages/service/index', icon: '/assets/design/icon-line-service.png' },
  { name: '协议与规则', url: '/pages/legal/index', icon: '/assets/design/icon-line-doc.png' }
]

var STATS = [
  { id: 'unpaid', name: '待付款' },
  { id: 'pending', name: '待接单' },
  { id: 'accepted', name: '已接单' },
  { id: 'done', name: '已成交' },
  { id: 'void', name: '已作废' }
]

Page({
  data: {
    statusBarHeight: 20,
    safeTop: 88,
    guest: true,
    develop: false,
    name: '',
    uid: '',
    balance: '0',
    rows: ROWS,
    stats: STATS.map(function (item) { return { id: item.id, name: item.name, count: 0 } }),
    dueText: '',
    dueAmount: ''
  },
  onLoad: function () {
    this.setData(nav.layout())
  },
  onShow: function () {
    this.setData(nav.layout())
    nav.syncTab(this, 2)
    this.setData({ develop: dev.isDevelop() })
    this.paintDot()
    if (!guard.loggedIn()) {
      this.setData({ guest: true, name: '', uid: '', dueText: '' })
      return
    }
    this.setData({ guest: false })
    this.load()
  },
  onPullDownRefresh: function () {
    var job = this.data.guest ? Promise.resolve() : this.load()
    job.then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  load: function () {
    var self = this
    return Promise.all([
      api.me().catch(function () { return null }),
      api.orderSummary().catch(function () { return null })
    ]).then(function (all) {
      var me = all[0] || {}
      var sum = all[1] || {}
      var uid = me.uid || ''
      var name = me.display_name || (uid ? ('用户 ' + uid) : '用户')
      var unpaid = Number(sum.unpaid_count || sum.unpaid) || 0
      var amount = Number(sum.unpaid_amount_fen) || 0
      self.setData({
        name: name,
        uid: uid,
        balance: typeof me.balance === 'number' ? String(me.balance) : '0',
        stats: STATS.map(function (item) {
          return { id: item.id, name: item.name, count: Number(sum[item.id]) || 0 }
        }),
        dueText: unpaid ? ('你有 ' + unpaid + ' 笔订单待付款 ' + view.yuanLabel(amount)) : '',
        dueAmount: unpaid ? view.yuanLabel(amount) : ''
      })
    })
  },
  paintDot: function () {
    var self = this
    if (!guard.loggedIn()) { nav.setDot(self, false); return }
    api.unlockedBadge().then(function (body) {
      nav.setDot(self, body && body.has_new)
    }, function () {})
  },
  login: function () {
    wx.navigateTo({ url: '/pages/login/index' })
  },
  copyId: function () {
    var uid = this.data.uid
    if (!uid) {
      ui.tell('还没有用户 ID')
      return
    }
    wx.setClipboardData({
      data: uid,
      success: function () { ui.tell('已复制') },
      fail: function () { ui.tell('复制失败') }
    })
  },
  ledger: function () {
    if (!guard.loggedIn()) { this.login(); return }
    wx.navigateTo({ url: '/pages/beans/index' })
  },
  recharge: function () {
    wx.navigateTo({ url: '/pages/recharge/index' })
  },
  orders: function (e) {
    if (!guard.loggedIn()) { this.login(); return }
    var status = (e.currentTarget && e.currentTarget.dataset.status) || 'all'
    wx.navigateTo({ url: '/pages/orders/index?status=' + status })
  },
  open: function (e) {
    var url = e.currentTarget.dataset.url
    if (!guard.loggedIn() && url !== '/pages/service/index' && url !== '/pages/legal/index') {
      this.login()
      return
    }
    wx.navigateTo({ url: url })
  },
  logout: function () {
    if (!dev.isDevelop()) return
    sessionState.clearSession()
    wx.switchTab({ url: '/pages/home/index' })
  },
  doc: function (e) {
    wx.navigateTo({ url: '/pages/legal-doc/index?id=' + e.currentTarget.dataset.id })
  }
})
