var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')

Page({
  data: { statusBarHeight: 20, navHeight: 64, groups: [], loaded: false },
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
    return api.clues(200, 0).then(function (body) {
      var map = {}
      var groups = []
      ;(body.items || []).forEach(function (item) {
        var key = (item.search_id || '') + '|' + item.program_name
        if (!map[key]) {
          map[key] = { key: key, program_name: item.program_name, rows: [] }
          groups.push(map[key])
        }
        map[key].rows.push(item)
      })
      self.setData({ groups: groups, loaded: true })
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/listing/index?id=' + e.currentTarget.dataset.id })
  },
  download: function () {
    api.exportClues().catch(ui.fail)
  },
  back: function () { nav.back('/pages/me/index') }
})
