var api = require('../../api/v3')
var guard = require('../../utils/guard')
var media = require('../../utils/media')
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
      self.fillThumbs(groups)
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  fillThumbs: function (groups) {
    var jobs = []
    groups.forEach(function (group) {
      group.rows.forEach(function (row) {
        if (row.thumb_url && !row.thumb) jobs.push(row)
      })
    })
    var cursor = 0
    var self = this
    function next() {
      if (cursor >= jobs.length) return
      var row = jobs[cursor++]
      media.download(row.thumb_url).then(function (path) {
        if (path) {
          row.thumb = path
          self.setData({ groups: groups })
        }
        next()
      })
    }
    next()
    next()
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/listing/index?id=' + e.currentTarget.dataset.id })
  },
  download: function () {
    api.exportClues().catch(ui.fail)
  },
  back: function () { nav.back('/pages/me/index') }
})
