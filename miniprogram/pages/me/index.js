var api = require('../../api/v3')
var state = require('../../api/state')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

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

var GUEST_ROWS = [
  { icon: '/assets/ico-me-search.png', name: '检索记录', desc: '历史结果免费回看', url: '/pages/searches/index' },
  { icon: '/assets/ico-me-clue.png', name: '线索记录', desc: '报告、原图，整单下载', url: '/pages/clues/index' },
  { icon: '/assets/ico-me-evidence.png', name: '订单记录', desc: '解锁、来源、取证、会员、灵石', url: '/pages/orders/index' },
  { icon: '/assets/ico-me-gem.png', name: '我的灵石', desc: '余额、送灵石和明细', url: '/pages/beans/index' },
  { icon: '/assets/ico-me-gift.png', name: '红包记录', desc: '送出和收到的红包', url: '/pages/gifts/index' },
  { icon: '/assets/ico-me-service.png', name: '联系客服', desc: '企业微信 · 大客户线下报价', url: '/pages/service/index', open: true }
]

Page({
  data: { statusBarHeight: 20, safeTop: 88, guest: false, frozen: false, name: '微信用户', uid: '', rows: [], member: memberCard(null) },
  onLoad: function () {
    this.setData(nav.layout())
  },
  onShow: function () {
    this.setData(nav.layout())
    nav.syncTab(this, 2)
    if (!guard.loggedIn()) {
      // 游客：头像右边「登录后查看记录」，会员卡隐藏，菜单右边只留箭头
      this.setData({
        guest: true,
        rows: GUEST_ROWS.map(function (r) { return Object.assign({ extra: '›' }, r) })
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
      api.searches(1, 0).catch(none),
      api.clues(200, 0).catch(none),
      api.orders('all', 100, 0).catch(none),
      api.me().catch(none),
      api.member().catch(none),
      api.gifts('sent', 1, 0).catch(none),
      api.gifts('received', 1, 0).catch(none)
    ]).then(function (all) {
      var me = all[3] || {}
      var st = all[4]
      var low = ''
      if (st && st.tiers && st.tiers.length) low = view.yuanLabel(st.tiers.reduce(function (m, t) { return Math.min(m, t.amount_fen) }, st.tiers[0].amount_fen))
      var gifts = ((all[5] && all[5].total) || 0) + ((all[6] && all[6].total) || 0)
      var card = memberCard(st, low)
      if (me.frozen) {
        card = Object.assign({}, card, { action: '已冻结', frozen: true })
      }
      var extras = [
        countOf(all[0], 1) + ' 次 ›',
        programCount(all[1]) + ' 个节目 ›',
        countOf(all[2], 100) + ' 笔 ›',
        (typeof me.balance === 'number' ? me.balance + ' 灵石' : '--') + ' ›',
        gifts + ' 个 ›',
        '›'
      ]
      self.setData({
        name: me.display_name || self.data.name,
        uid: me.uid || self.data.uid,
        frozen: !!me.frozen,
        member: card,
        rows: GUEST_ROWS.map(function (r, i) { return Object.assign({}, r, { extra: extras[i] }) })
      })
    })
  },
  login: function () {
    wx.navigateTo({ url: '/pages/login/index' })
  },
  copyId: function () {
    if (!this.data.uid) return
    wx.setClipboardData({
      data: this.data.uid,
      success: function () { ui.tell('ID 已复制') }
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
    wx.navigateTo({ url: url })
  },
  doc: function (e) {
    wx.navigateTo({ url: '/pages/legal-doc/index?id=' + e.currentTarget.dataset.id })
  }
})
