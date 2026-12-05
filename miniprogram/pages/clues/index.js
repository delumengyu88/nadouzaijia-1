var api = require('../../api/v3')
var guard = require('../../utils/guard')
var media = require('../../utils/media')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')

Page({
  data: { statusBarHeight: 20, navHeight: 64, groups: [], loaded: false },
  onLoad: function () { this.setData(nav.layout()) },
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
    return api.clues(200, 0).then(function (body) {
      var map = {}
      var groups = []
      ;(body.items || []).forEach(function (item) {
        var key = (item.search_id || '') + '|' + item.program_name
        if (!map[key]) {
          map[key] = { key: key, program_name: item.program_name, rows: [] }
          groups.push(map[key])
        }
        item.first = String(item.first_seen_on || '').slice(0, 10)
        item.last = String(item.last_seen_on || item.first_seen_on || '').slice(0, 10)
        map[key].rows.push(item)
      })
      return self.markMatches(groups).then(function () {
        self.setData({ groups: groups, loaded: true })
        self.fillThumbs(groups)
      })
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  markMatches: function (groups) {
    var ids = []
    groups.forEach(function (group) {
      var id = group.rows[0] && group.rows[0].search_id
      if (id && ids.indexOf(id) < 0) ids.push(id)
    })
    var pending = ids.map(function (id) {
      return api.searchDetail(id).then(function (body) {
        var map = {}
        ;((body && body.results) || []).forEach(function (result) {
          ;(result.programs || []).forEach(function (program) {
            map[program.program_name] = program.match === 'fuzzy' ? 'fuzzy' : 'exact'
          })
        })
        return map
      }, function () { return {} })
    })
    return Promise.all(pending).then(function (maps) {
      var merged = {}
      maps.forEach(function (map) {
        Object.keys(map).forEach(function (key) { merged[key] = map[key] })
      })
      groups.forEach(function (group) {
        group.rows.forEach(function (row) {
          var match = row.match === 'fuzzy' || row.match === 'exact' ? row.match : merged[group.program_name]
          if (!match) return
          row.match = match
          row.matchText = match === 'fuzzy' ? '模糊匹配' : '精准匹配'
        })
      })
    })
  },
  fillThumbs: function (groups) {
    var jobs = []
    groups.forEach(function (group) {
      group.rows.forEach(function (row) {
        if (row.image_url && !row.shot) jobs.push(row)
      })
    })
    var cursor = 0
    var self = this
    function next() {
      if (cursor >= jobs.length) return
      var row = jobs[cursor++]
      media.download(row.image_url).then(function (path) {
        if (path) {
          row.shot = path
          self.setData({ groups: groups })
        }
        next()
      })
    }
    next()
    next()
  },
  previewShot: function (e) {
    var shot = e.currentTarget.dataset.shot
    if (!shot) return
    wx.previewImage({ urls: [shot], current: shot })
  },
  open: function (e) {
    var id = e.currentTarget.dataset.id
    var match = e.currentTarget.dataset.match || ''
    var url = '/pages/listing/index?id=' + id
    if (match) url += '&match=' + match
    wx.navigateTo({ url: url })
  },
  download: function (e) {
    var name = (e && e.currentTarget && e.currentTarget.dataset.name) || ''
    ui.loading(true)
    api.exportClues(name).then(function () {
      ui.loading(false)
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  back: function () { nav.back('/pages/me/index') }
})
