var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

var TONE = { pending: 'ice', claiming: 'ice', claimed: 'line', partial_refunded: 'pink', refunded: 'pink' }

// 送出的红包：单份显示是谁领的；多份显示份数，领取名单打码后跟在下面。
function sentTitle(g) {
  if ((g.total_shares || 1) > 1) {
    return '共 ' + g.total_shares + ' 份 · 每份 ' + (g.per_share_beans || g.beans) + ' 灵石'
  }
  if (g.to_name) return g.to_name + ' 领取了'
  if (g.open === false && g.to_uid) return '送给 ' + g.to_uid + ' ' + (g.to_masked_name || '')
  if (g.status === 'refunded') return '没人领，已退回'
  return '转发出去的红包 · 还没人领'
}

function claimsLine(g) {
  if ((g.total_shares || 1) <= 1) return ''
  return (g.claims || []).map(function (row) { return row.name }).filter(Boolean).join('、')
}

Page({
  data: { statusBarHeight: 20, navHeight: 64, box: 'sent', items: [], loaded: false },
  onLoad: function (query) {
    this.setData(nav.layout())
    if (query && query.box === 'received') this.setData({ box: 'received' })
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
    var box = this.data.box
    return api.gifts(box, 50, 0).then(function (body) {
      if (self.data.box !== box) return
      self.setData({
        loaded: true,
        items: (body.items || []).map(function (g) {
          return {
            id: g.id,
            beans: box === 'received' ? (g.per_share_beans || g.beans) : g.beans,
            status_text: g.status_text,
            tone: TONE[g.status] || 'ice',
            title: box === 'sent' ? sentTitle(g) : '来自 ' + (g.from_name || '微信用户'),
            claimsLine: claimsLine(g),
            kind: (g.total_shares || 1) > 1 ? '多人等额' : '单人红包',
            progress: (g.total_shares || 1) > 1 ? (Math.round(((g.claimed_shares || 0) / g.total_shares) * 100) + '%') : '',
            when: view.dateTime(g.created_at)
          }
        })
      })
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  setBox: function (e) {
    this.setData({ box: e.currentTarget.dataset.box, items: [], loaded: false })
    this.load()
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/claim/index?id=' + e.currentTarget.dataset.id })
  },
  give: function () { wx.navigateTo({ url: '/pages/give/index' }) },
  home: function () { nav.home() },
  back: function () { nav.back('/pages/me/index') },
  home: function () { nav.home() }
})
