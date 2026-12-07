var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

var TONE = { pending: 'ice', claimed: 'line', refunded: 'pink' }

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
            beans: g.beans,
            status_text: g.status_text,
            tone: TONE[g.status] || '',
            title: box === 'sent' ? '送给 ' + g.to_uid + ' ' + (g.to_masked_name || '') : '来自 ' + (g.from_name || '微信用户'),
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
