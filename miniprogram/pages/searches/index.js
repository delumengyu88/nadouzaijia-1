var api = require('../../api/v3')
var guard = require('../../utils/guard')
var media = require('../../utils/media')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

function todayLabel() {
  var now = new Date()
  var month = now.getMonth() + 1
  var day = now.getDate()
  var iso = now.getFullYear() + '-' + (month < 10 ? '0' : '') + month + '-' + (day < 10 ? '0' : '') + day
  return dayLabel(iso)
}

function clockOf(iso) {
  var matched = /T(\d{2}:\d{2})/.exec(String(iso || ''))
  return matched ? matched[1] : ''
}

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
  var date = String(row.first_seen_on || row.last_seen_on || '').slice(0, 10)
  // 已解锁的新增行都标「新增」，不限 APP。IPTV、有线等付费平台补解锁后同样要能看见。
  if (isNew && unlocked) {
    return { listing_id: row.listing_id, state: 'new', platform: row.platform_name || row.platform_label || '', date: date || '新增', image: '' }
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
    this._filterChosen = !!(query && query.unlocked === '1')
    if (query && query.unlocked === '1') this.setData({ filter: 'unlocked' })
  },
  onShow: function () {
    nav.syncTab(this, 0)
    var flag = ''
    try { flag = wx.getStorageSync('nadou.searchesFilter') || '' } catch (err) { flag = '' }
    if (flag) {
      try { wx.removeStorageSync('nadou.searchesFilter') } catch (err) {}
      this._filterChosen = true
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
    var self = this
    if (self._filterChosen) {
      return self.data.filter === 'unlocked' ? self.loadUnlocked() : self.loadAll()
    }
    // 红点亮着、又没指定筛选时，直接落到「已解锁」，新增节目排在最前。
    return api.unlockedBadge().then(function (body) {
      nav.setDot(self, body && body.has_new)
      var filter = self.data.filter
      if (!self._filterChosen && body && body.has_new) filter = 'unlocked'
      self._filterChosen = true
      if (filter !== self.data.filter) self.setData({ filter: filter })
      return filter === 'unlocked' ? self.loadUnlocked() : self.loadAll()
    }, function () {
      self._filterChosen = true
      return self.loadAll()
    })
  },
  loadAll: function () {
    var self = this
    return Promise.all([api.searches(50, 0, 0), api.listSearchJobs(0, 20).catch(function () { return { items: [] } })]).then(function (pair) {
      var body = pair[0] || {}
      var jobs = (pair[1] && pair[1].items) || []
      var days = []
      function bucketFor(label) {
        var bucket = days[days.length - 1]
        if (!bucket || bucket.day !== label) {
          bucket = { day: label, key: label + '-' + days.length, rows: [] }
          days.push(bucket)
        }
        return bucket
      }
      var today = todayLabel()
      jobs.forEach(function (job) {
        if (job.status !== 'queued' && job.status !== 'running') return
        var when = clockOf(job.created_at)
        var meta = []
        if (when) meta.push(when)
        if (job.name_count) meta.push((Number(job.done_count) || 0) + '/' + job.name_count)
        bucketFor(today).rows.push({
          key: 'job-' + job.job_id,
          job_id: job.job_id,
          search_id: '',
          label: '批量 · ' + (job.name_count || 0) + ' 个节目',
          meta: meta.join('  '),
          tag: '检索中',
          tagTone: 'brand'
        })
      })
      ;(body.items || []).forEach(function (item) {
        var label = dayLabel(item.searched_at)
        var bucket = bucketFor(label)
        var count = item.query_count || (item.names || []).length || 1
        var hits = Number(item.hit_programs) || 0
        var title = count > 1 ? ('批量 · ' + count + ' 个节目') : view.book((item.names || [])[0] || '检索')
        var tag = '未命中'
        var tagTone = 'mute'
        if (count > 1 && hits) {
          tag = '命中 ' + hits + ' 个'
          tagTone = 'brand'
        } else if (count <= 1 && hits) {
          tag = '已命中'
          tagTone = 'success'
        }
        var meta = []
        var when = clockOf(item.searched_at)
        if (when) meta.push(when)
        if (item.platform_count) meta.push((count > 1 ? '共 ' : '') + item.platform_count + ' 个平台')
        var unseen = Number(item.new_unseen) || 0
        var fresh = (item.new_programs || []).map(function (prog) {
          var name = prog && prog.program_name ? prog.program_name : String(prog || '')
          var n = Number(prog && prog.new_unseen) || (item.new_programs.length === 1 ? unseen : 0)
          if (!name || !n) return null
          return { name: name, text: view.book(name) + '新增 ' + n + ' 个平台' }
        }).filter(function (row) { return row })
        bucket.rows.push({
          key: item.search_id,
          search_id: item.search_id,
          job_id: '',
          label: title,
          meta: meta.join('  '),
          tag: tag,
          tagTone: tagTone,
          newUnseen: unseen,
          badge: unseen ? ('+' + unseen + ' 新增') : '',
          fresh: fresh
        })
      })
      days.forEach(function (bucket) {
        bucket.rows = bucket.rows.map(function (row, index) {
          row._i = index
          return row
        }).sort(function (a, b) {
          function rank(row) {
            if (row.job_id) return 0
            if (row.newUnseen > 0) return 1
            return 2
          }
          return (rank(a) - rank(b)) || (a._i - b._i)
        }).map(function (row) {
          delete row._i
          return row
        })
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
      var groups = (body.items || []).map(function (item, index) {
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
          unseen: unseen,
          _i: index,
          rows: rows,
          open: open,
          shown: open ? rows : rows.slice(0, 3),
          more: !open && rows.length > 3,
          total: rows.length
        }
      })
      groups.sort(function (a, b) { return (b.unseen - a.unseen) || (a._i - b._i) })
      groups.forEach(function (group) { delete group._i })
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
    this._filterChosen = true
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
    var job = e.currentTarget.dataset.job
    if (job) {
      wx.navigateTo({ url: '/pages/result/index?job=' + job })
      return
    }
    wx.navigateTo({ url: '/pages/result/index?id=' + e.currentTarget.dataset.id + '&history=1' })
  },
  openRow: function (e) {
    var id = e.currentTarget.dataset.id
    if (!id) return
    var searchId = e.currentTarget.dataset.search || ''
    var url = '/pages/listing/index?id=' + id
    if (searchId) url += '&search_id=' + searchId
    wx.navigateTo({ url: url })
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
