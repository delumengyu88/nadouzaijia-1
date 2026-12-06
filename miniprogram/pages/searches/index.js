var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

Page({
  data: { statusBarHeight: 20, navHeight: 64, items: [], loaded: false, filter: 'all' },
  onLoad: function (query) {
    var unlocked = query && query.unlocked === '1'
    this.setData(Object.assign(nav.layout(), { filter: unlocked ? 'unlocked' : 'all' }))
  },
  home: function () { wx.switchTab({ url: '/pages/home/index' }) },
  onShow: function () {
    if (!guard.ensure()) return
    this.load()
  },
  onPullDownRefresh: function () {
    this.load().then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  load: function () {
    var self = this
    return api.searches(50, 0, self.data.filter === 'unlocked' ? 1 : 0).then(function (body) {
      self.setData({
        loaded: true,
        items: (body.items || []).map(function (item) {
          var count = item.query_count || (item.names || []).length
          var unlocked = Array.isArray(item.unlocked_programs) ? item.unlocked_programs.length : null
          var unlockedText = ''
          if (unlocked !== null) unlockedText = count > 1 ? ('已解锁 ' + unlocked + ' 个') : (unlocked ? '已解锁' : '')
          return {
            search_id: item.search_id,
            label: count > 1 ? ('批量检索 · ' + count + ' 个节目') : view.book((item.names || [])[0] || '检索'),
            names: count > 1 ? (item.names || []).slice(0, 3).join('、') + (count > 3 ? ' 等' : '') : '',
            when: view.dateTime(item.searched_at) || view.monthDay(item.searched_at),
            platforms: item.platform_count || 0,
            unlockedText: unlockedText,
            newText: item.new_count ? ('+' + item.new_count + ' 新增') : ''
          }
        })
      })
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  setFilter: function (e) {
    var filter = e.currentTarget.dataset.filter
    if (filter === this.data.filter) return
    this.setData({ filter: filter })
    this.load()
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/result/index?id=' + e.currentTarget.dataset.id + '&history=1' })
  },
  back: function () { nav.back('/pages/me/index') }
})
