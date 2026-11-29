var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

Page({
  data: { statusBarHeight: 20, navHeight: 64, items: [], loaded: false },
  onLoad: function () { this.setData(nav.layout()) },
  onShow: function () {
    if (!guard.ensure()) return
    this.load()
  },
  onPullDownRefresh: function () {
    this.load().then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  load: function () {
    var self = this
    return api.searches(50, 0).then(function (body) {
      self.setData({
        loaded: true,
        items: (body.items || []).map(function (item) {
          return {
            search_id: item.search_id,
            label: (item.names || []).join('、') || '检索',
            when: view.monthDay(item.searched_at),
            query_count: item.query_count || (item.names || []).length,
            hit_programs: item.hit_programs || 0
          }
        })
      })
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/result/index?id=' + e.currentTarget.dataset.id + '&history=1' })
  },
  back: function () { nav.back('/pages/me/index') }
})
