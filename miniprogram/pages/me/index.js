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

Page({
  data: { statusBarHeight: 20, name: '微信用户', rows: [] },
  onLoad: function () {
    this.setData(nav.layout())
  },
  onShow: function () {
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
      api.clues(50, 0).catch(function () { return null }),
      api.orders('unlock', 20, 0).catch(function () { return null }),
      api.orders('source', 20, 0).catch(function () { return null }),
      api.orders('evidence', 20, 0).catch(function () { return null }),
      api.beans(1).catch(function () { return null })
    ]).then(function (all) {
      var beans = all[5] && typeof all[5].balance === 'number' ? all[5].balance + ' 豆' : ''
      self.setData({
        rows: [
          { mark: '搜', name: '检索记录', desc: '历史结果免费回看', extra: countOf(all[0], 20) + ' 次 ›', url: '/pages/searches/index' },
          { mark: '索', name: '线索记录', desc: '已解锁节目的平台明细', extra: countOf(all[1], 50) + ' 条 ›', url: '/pages/clues/index' },
          { mark: '解', name: '解锁记录', desc: '每次解锁的付款明细', extra: countOf(all[2], 20) + ' 笔 ›', url: '/pages/orders/index?kind=unlock' },
          { mark: '源', name: '来源记录', desc: '买过的提供方来源', extra: countOf(all[3], 20) + ' 笔 ›', url: '/pages/orders/index?kind=source' },
          { mark: '证', name: '取证记录', desc: '委托进度、交付物、退款状态', extra: countOf(all[4], 20) + ' 笔 ›', url: '/pages/orders/index?kind=evidence' },
          { mark: '豆', name: '我的豆', desc: '余额、充值与消费明细', extra: (beans || '--') + ' ›', url: '/pages/beans/index' },
          { mark: '客', name: '联系客服', desc: '企业微信 · 大客户线下报价', extra: '›', url: '/pages/service/index' }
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
