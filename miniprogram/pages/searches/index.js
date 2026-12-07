var api = require('../../api/v3')
var guard = require('../../utils/guard')
var media = require('../../utils/media')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

function dayLabel(iso) {
  var day = view.monthDay(iso)
  var matched = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''))
  if (!matched) return day || '更早'
  var now = new Date()
  if (Number(matched[1]) === now.getFullYear() && Number(matched[2]) === now.getMonth() + 1 && Number(matched[3]) === now.getDate()) {
    return '今天 · ' + day
  }
  return day || '更早'
}

function rowView(row) {
  var unlocked = !!row.unlocked
  var isNew = !!row.is_new
  var app = row.platform_type === 'APP' || row.group === 'APP'
  var date = String(row.first_seen_on || row.last_seen_on || '').slice(0, 10)
  if (isNew && unlocked && app) {
    return { listing_id: row.listing_id, state: 'new', platform: row.platform_name || '', date: date || '新增', image: '' }
  }
  if (isNew && !unlocked) {
    return { listing_id: row.listing_id, state: 'paywall', platform: row.platform_label || row.platform_type || '', date: '', image: '' }
  }
  return {
    listing_id: row.listing_id,
    state: 'default',
    platform: unlocked ? (row.platform_name || '') : (row.platform_label || row.platform_type || ''),
    date: unlocked ? date : '',
    remote: view.listingShotUrl(row),
    shot: ''
  }
}

Page({
  data: { filter: 'all', days: [], groups: [], loaded: false, unlockedCount: '' },
  onLoad: function (query) {
    if (query && query.unlocked === '1') this.setData({ filter: 'unlocked' })
  },
  onShow: function () {
    nav.syncTab(this, 0)
    var flag = ''
    try { flag = wx.getStorageSync('nadou.searchesFilter') || '' } catch (err) { flag = '' }
    if (flag) {
      try { wx.removeStorageSync('nadou.searchesFilter') } catch (err) {}
      this.setData({ filter: flag === 'unlocked' ? 'unlocked' : 'all' })
    }
    this.paintDot()
    if (!guard.loggedIn()) {
      this.setData({ loaded: true, days: [], groups: [] })
      return
    }
    this.load()
  },
  paintDot: function () {
    var self = this
    if (!guard.loggedIn()) { nav.setDot(self, false); return }
    api.unlockedBadge().then(function (body) {
      nav.setDot(self, body && body.has_new)
    }, function () {})
  },
  onPullDownRefresh: function () {
    var job = guard.loggedIn() ? this.load() : Promise.resolve()
    job.then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  home: function () { nav.home() },
  load: function () {
    if (this.data.filter === 'unlocked') return this.loadUnlocked()
    return this.loadAll()
  },
  loadAll: function () {
    var self = this
    return api.searches(50, 0, 0).then(function (body) {
      var days = []
      ;(body.items || []).forEach(function (item) {
        var label = dayLabel(item.searched_at)
        var bucket = days[days.length - 1]
        if (!bucket || bucket.day !== label) {
          bucket = { day: label, key: label + '-' + days.length, rows: [] }
          days.push(bucket)
        }
        var count = item.query_count || (item.names || []).length
        var title = count > 1 ? ('批量 · ' + count + ' 个节目') : view.book((item.names || [])[0] || '检索')
        var meta = []
        if (item.platform_count) meta.push('命中 ' + item.platform_count + ' 个平台')
        var when = view.dateTime(item.searched_at)
        if (when) meta.push(when)
        bucket.rows.push({ search_id: item.search_id, label: title, meta: meta.join(' · ') })
      })
      self.setData({ loaded: true, days: days })
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  loadUnlocked: function () {
    var self = this
    return api.unlockedPrograms(20, 0, 1).then(function (body) {
      var groups = (body.items || []).map(function (item) {
        var rows = (item.listings || []).map(rowView).filter(function (row) { return row.listing_id })
        var unseen = Number(item.new_unseen) || 0
        var open = unseen > 0
        var day = String(item.unlocked_at || '').slice(0, 10)
        return {
          key: (item.search_id || '') + '|' + item.program_name,
          search_id: item.search_id,
          program_name: view.book(item.program_name),
          rawName: item.program_name,
          hitCount: rows.length,
          summary: '命中 ' + rows.length + ' 个平台',
          when: day ? day + ' 解锁' : '',
          badge: unseen ? ('+' + unseen + ' 新增') : '',
          rows: rows,
          open: open,
          shown: open ? rows : rows.slice(0, 3),
          more: !open && rows.length > 3,
          total: rows.length
        }
      })
      self.setData({
        loaded: true,
        groups: groups,
        unlockedCount: String((body && body.total) || groups.length || '')
      })
      self.fillThumbs(groups)
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  fillThumbs: function (groups) {
    var self = this
    var jobs = []
    groups.forEach(function (group) {
      ;(group.rows || []).forEach(function (row) {
        if (row.remote && !row.shot) jobs.push(row)
      })
    })
    var cursor = 0
    var timer = null
    function flush() {
      if (timer) return
      timer = setTimeout(function () {
        timer = null
        self.setData({ groups: groups })
      }, 120)
    }
    function next() {
      if (cursor >= jobs.length) return
      var row = jobs[cursor++]
      media.download(row.remote).then(function (path) {
        if (path) {
          row.shot = path
          flush()
        }
        next()
      }, next)
    }
    next()
    next()
    next()
  },
  setFilter: function (e) {
    var filter = e.currentTarget.dataset.filter
    if (!filter || filter === this.data.filter) return
    this.setData({ filter: filter, loaded: false })
    this.load()
  },
  toggle: function (e) {
    var key = e.currentTarget.dataset.key
    this.setData({
      groups: this.data.groups.map(function (group) {
        if (group.key !== key) return group
        var open = !group.open
        return Object.assign({}, group, {
          open: open,
          shown: open ? group.rows : group.rows.slice(0, 3),
          more: !open && group.rows.length > 3
        })
      })
    })
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/result/index?id=' + e.currentTarget.dataset.id + '&history=1' })
  },
  openRow: function (e) {
    var id = e.currentTarget.dataset.id
    if (!id) return
    wx.navigateTo({ url: '/pages/listing/index?id=' + id })
  },
  openPay: function (e) {
    var searchId = e.currentTarget.dataset.search
    var name = e.currentTarget.dataset.name || ''
    if (!searchId) return
    try { wx.setStorageSync('nadou.resultUnlock', name) } catch (err) {}
    wx.navigateTo({
      url: '/pages/result/index?id=' + searchId + '&history=1&program=' + encodeURIComponent(name)
    })
  },
  download: function (e) {
    var name = (e && e.currentTarget && e.currentTarget.dataset && e.currentTarget.dataset.name) || ''
    ui.loading(true)
    api.exportClues(name).then(function () {
      ui.loading(false)
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  firstSearchId: function () {
    var days = this.data.days || []
    for (var i = 0; i < days.length; i++) {
      var rows = days[i].rows || []
      if (rows[0] && rows[0].search_id) return rows[0].search_id
    }
    var groups = this.data.groups || []
    if (groups[0] && groups[0].search_id) return groups[0].search_id
    return ''
  },
  firstListingId: function () {
    var groups = this.data.groups || []
    for (var i = 0; i < groups.length; i++) {
      var rows = groups[i].shown || groups[i].rows || []
      if (rows[0] && rows[0].listing_id) return rows[0].listing_id
    }
    return ''
  },
  downloadAll: function () {
    this.download({ currentTarget: { dataset: {} } })
  }
})
