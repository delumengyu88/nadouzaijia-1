var api = require('../../api/v3')
var state = require('../../api/state')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')

function countOf(body, limit) {
  if (!body) return ''
  if (typeof body.total === 'number') return String(body.total)
  var n = (body.items || []).length
  if (!n) return '0'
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

Page({
  data: { statusBarHeight: 20, safeTop: 88, name: '微信用户', rows: [] },
  onLoad: function () {
    this.setData(nav.layout())
  },
  onShow: function () {
    this.setData(nav.layout())
    nav.syncTab(this, 2)
    if (!guard.ensure()) return
    var user = state.user() || {}
    this.setData({ name: user.display_name || '微信用户' })
    this.load()
  },
  onPullDownRefresh: function () {
    this.load().then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  load: function () {
    var self = this
    return Promise.all([
      api.searches(20, 0).catch(function () { return null }),
      api.clues(200, 0).catch(function () { return null }),
      api.orders('unlock', 20, 0).catch(function () { return null }),
      api.orders('source', 20, 0).catch(function () { return null }),
      api.orders('evidence', 20, 0).catch(function () { return null }),
      api.beans(1).catch(function () { return null })
    ]).then(function (all) {
      var beans = all[5] && typeof all[5].balance === 'number' ? all[5].balance + ' 豆' : ''
      self.setData({
        rows: [
          { icon: '/assets/ico-me-search.png', name: '检索记录', desc: '历史结果免费回看', extra: countOf(all[0], 20) + ' 次 ›', url: '/pages/searches/index' },
          { icon: '/assets/ico-me-clue.png', name: '线索记录', desc: '报告、原图，整单下载', extra: programCount(all[1]) + ' 个节目 ›', url: '/pages/clues/index' },
          { icon: '/assets/ico-me-lock.png', name: '解锁记录', desc: '每次解锁的付款明细', extra: countOf(all[2], 20) + ' 笔 ›', url: '/pages/orders/index?kind=unlock' },
          { icon: '/assets/ico-me-globe.png', name: '来源记录', desc: '买过的提供方来源', extra: countOf(all[3], 20) + ' 笔 ›', url: '/pages/orders/index?kind=source' },
          { icon: '/assets/ico-me-evidence.png', name: '取证记录', desc: '委托进度、交付物、退款状态', extra: countOf(all[4], 20) + ' 笔 ›', url: '/pages/orders/index?kind=evidence' },
          { icon: '/assets/ico-me-bean.png', name: '我的豆', desc: '余额、充值与消费明细', extra: (beans || '--') + ' ›', url: '/pages/beans/index' },
          { icon: '/assets/ico-me-service.png', name: '联系客服', desc: '企业微信 · 大客户线下报价', extra: '›', url: '/pages/service/index' }
        ]
      })
    })
  },
  open: function (e) {
    wx.navigateTo({ url: e.currentTarget.dataset.url })
  },
  doc: function (e) {
    wx.navigateTo({ url: '/pages/legal-doc/index?id=' + e.currentTarget.dataset.id })
  }
})
