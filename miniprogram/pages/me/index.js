var api = require('../../api/v3')
var sessionState = require('../../api/state')
var state = sessionState
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var dev = require('../../utils/dev-only')

function countOf(body, limit) {
  if (!body) return '0'
  if (typeof body.total === 'number') return String(body.total)
  var n = (body.items || []).length
  if (n >= limit) return n + '+'
  return String(n)
}

function programCount(body) {
  if (!body) return '0'
  var seen = {}
  ;(body.items || []).forEach(function (item) {
    if (item.program_name) seen[item.program_name] = true
  })
  return String(Object.keys(seen).length)
}

function memberCard(st, fromPrice) {
  if (st && st.active) {
    return {
      title: view.tierName(st.tier_title) + '会员',
      sub: '剩余查看 ' + st.views_left + ' · 下载 ' + st.downloads_left + ' · ' + view.dateTime(st.expires_at).slice(0, 10) + ' 到期',
      remind: !!st.remind,
      action: '续费'
    }
  }
  if (st && st.expired) return { title: '会员已过期', sub: '续费后马上恢复按次查看和下载', remind: true, action: '续费' }
  return { title: '未开通会员', sub: '30 天按次查看和下载' + (fromPrice ? '，' + fromPrice + ' 起' : ''), remind: false, action: '开通' }
}

var ROWS = [
  { name: '我的灵石', icon: 'gem', url: '/pages/beans/index' },
  { name: '红包记录', icon: 'gift', url: '/pages/gifts/index' },
  { name: '邀请好友得灵石', icon: 'user', url: '/pages/invite/index' },
  { name: '联系客服', icon: 'headset', url: '/pages/service/index', open: true }
]

Page({
  data: { statusBarHeight: 20, safeTop: 88, guest: false, frozen: false, develop: false, name: '微信用户', uid: '', rows: [], member: memberCard(null) },
  onLoad: function () {
    this.setData(nav.layout())
  },
  onShow: function () {
    this.setData(nav.layout())
    nav.syncTab(this, 4)
    this.setData({ develop: dev.isDevelop() })
    this.paintDot()
    if (!guard.loggedIn()) {
      this.setData({
        guest: true,
        rows: ROWS.map(function (row) { return Object.assign({ value: '', unit: '' }, row) })
      })
      return
    }
    var user = state.user() || {}
    this.setData({ guest: false, name: user.display_name || '微信用户', uid: user.uid || this.data.uid })
    this.load()
  },
  onPullDownRefresh: function () {
    var job = this.data.guest ? Promise.resolve() : this.load()
    job.then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  load: function () {
    var self = this
    var none = function () { return null }
    return Promise.all([
      api.me().catch(none),
      api.member().catch(none),
      api.gifts('sent', 1, 0).catch(none),
      api.gifts('received', 1, 0).catch(none)
    ]).then(function (all) {
      var me = all[0] || {}
      var st = all[1]
      var low = ''
      if (st && st.tiers && st.tiers.length) low = view.yuanLabel(st.tiers.reduce(function (m, t) { return Math.min(m, t.amount_fen) }, st.tiers[0].amount_fen))
      var gifts = ((all[2] && all[2].total) || 0) + ((all[3] && all[3].total) || 0)
      var card = memberCard(st, low)
      if (me.frozen) {
        card = Object.assign({}, card, { action: '已冻结', frozen: true })
      }
      var extras = [
        { value: typeof me.balance === 'number' ? String(me.balance) : '0', unit: '灵石' },
        { value: String(gifts), unit: '个' },
        { value: '', unit: '' },
        { value: '', unit: '' }
      ]
      self.setData({
        name: me.display_name || self.data.name,
        uid: me.uid || self.data.uid,
        frozen: !!me.frozen,
        initial: (me.display_name || self.data.name || '微').slice(0, 1),
        member: Object.assign({}, card, {
          metric: st && st.active ? String(st.views_left || '') : '',
          unit: st && st.active ? '次查看' : '',
          active: !!(st && st.active),
          views: st && st.active ? st.views_left : '',
          downs: st && st.active ? st.downloads_left : '',
          expire: st && st.active ? view.dateTime(st.expires_at).slice(0, 10) : ''
        }),
        rows: ROWS.map(function (row, i) { return Object.assign({}, row, extras[i]) })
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
      fail: function (err) {
        var code = err && (err.errno || err.errCode)
        var msg = String((err && err.errMsg) || '')
        if (code === 112 || msg.indexOf('scope is not declared') !== -1) ui.tell('复制失败，请长按手动复制')
        else ui.tell('复制失败')
      }
    })
  },
  openMember: function () {
    if (this.data.frozen) {
      ui.tell('账户因退款冻结，请联系客服')
      return
    }
    wx.navigateTo({ url: '/pages/member/index' })
  },
  service: function () {
    wx.navigateTo({ url: '/pages/service/index' })
  },
  open: function (e) {
    var url = e.currentTarget.dataset.url
    if (this.data.guest && url !== '/pages/service/index') {
      wx.navigateTo({ url: '/pages/login/index' })
      return
    }
    if (url === '/pages/searches/index' || url === '/pages/orders/index' || url === '/pages/home/index' || url === '/pages/shop/index') {
      wx.switchTab({ url: url })
      return
    }
    wx.navigateTo({ url: url })
  },
  logout: function () {
    this.clearTestSession()
  },
  clearTestSession: function () {
    if (!dev.isDevelop()) return
    sessionState.clearSession()
    wx.switchTab({ url: '/pages/home/index' })
  },
  doc: function (e) {
    wx.navigateTo({ url: '/pages/legal-doc/index?id=' + e.currentTarget.dataset.id })
  }
})
