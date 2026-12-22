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

var FILTER_PREF = 'nadou.searchesFilterPref'

function readFilterPref() {
  var value = ''
  try { value = wx.getStorageSync(FILTER_PREF) || '' } catch (err) { value = '' }
  return value === 'unlocked' || value === 'all' ? value : ''
}

function writeFilterPref(filter) {
  if (filter !== 'unlocked' && filter !== 'all') return
  try { wx.setStorageSync(FILTER_PREF, filter) } catch (err) {}
}

function countText(total, fallback) {
  var n = Number(total)
  if (!isFinite(n)) n = Number(fallback)
  if (!isFinite(n) || n < 0) return ''
  return String(Math.floor(n))
}

function copyShots(prevGroup, group) {
  var shots = {}
  ;((prevGroup && prevGroup.rows) || []).forEach(function (row) {
    if (row && row.listing_id && row.shot) shots[row.listing_id] = row
  })
  ;(group.rows || []).forEach(function (row) {
    var prev = shots[row.listing_id]
    if (prev && (prev.remote || '') === (row.remote || '')) row.shot = prev.shot
  })
}

function withOpen(group, open) {
  var rows = group.rows || []
  group.open = !!open
  group.shown = group.open ? rows : rows.slice(0, 3)
  group.more = !group.open && rows.length > 3
  return group
}

// 已有卡片保持原顺序和展开。新出现的 key 接在后面，并按当次的新增状态展开。
function mergeGroups(prevGroups, nextGroups) {
  var nextByKey = {}
  ;(nextGroups || []).forEach(function (group) {
    if (group && group.key != null) nextByKey[group.key] = group
  })
  var seen = {}
  var groups = []
  ;(prevGroups || []).forEach(function (prev) {
    if (!prev) return
    var fresh = nextByKey[prev.key]
    if (!fresh) return
    seen[prev.key] = true
    copyShots(prev, fresh)
    groups.push(withOpen(fresh, prev.open))
  })
  ;(nextGroups || []).forEach(function (group) {
    if (!group || seen[group.key]) return
    seen[group.key] = true
    groups.push(group)
  })
  return groups
}

// 下拉刷新可以重排，但已经在列表里的卡片不因为新增标记清掉而重新收起。
function keepOpens(nextGroups, prevGroups) {
  var prevByKey = {}
  ;(prevGroups || []).forEach(function (group) {
    if (group && group.key != null) prevByKey[group.key] = group
  })
  return (nextGroups || []).map(function (group) {
    var prev = prevByKey[group.key]
    if (!prev) return group
    copyShots(prev, group)
    return withOpen(group, prev.open)
  })
}

function mergeDays(prevDays, nextDays) {
  var nextByKey = {}
  ;(nextDays || []).forEach(function (bucket) {
    ;(bucket.rows || []).forEach(function (row) {
      if (row && row.key != null) nextByKey[row.key] = row
    })
  })
  var seen = {}
  var days = []
  ;(prevDays || []).forEach(function (bucket) {
    var rows = []
    ;(bucket.rows || []).forEach(function (row) {
      var fresh = row && nextByKey[row.key]
      if (!fresh) return
      seen[row.key] = true
      rows.push(fresh)
    })
    if (rows.length) days.push({ day: bucket.day, key: bucket.key, rows: rows })
  })
  ;(nextDays || []).forEach(function (bucket) {
    var extras = []
    ;(bucket.rows || []).forEach(function (row) {
      if (!row || row.key == null || seen[row.key]) return
      seen[row.key] = true
      extras.push(row)
    })
    if (!extras.length) return
    var dest = null
    for (var i = 0; i < days.length; i++) {
      if (days[i].day === bucket.day) { dest = days[i]; break }
    }
    if (!dest) {
      dest = { day: bucket.day, key: bucket.key, rows: [] }
      days.push(dest)
    }
    extras.forEach(function (row) { dest.rows.push(row) })
  })
  return days
}

function rowView(row) {
  var unlocked = !!row.unlocked
  var isNew = !!row.is_new
  var date = view.listedDay(row.last_seen_on || row.first_seen_on)
  var app = String(row.platform_type || '').trim() === 'APP'
  // 已解锁的新增行都标「新增」，不限 APP。IPTV、有线等付费平台补解锁后同样要能看见。
  // 截图地址跟普通行一样走 listingShotUrl：已解锁用清晰图，未解锁只用模糊图，清晰原图不会进未付费行。
  // 未解锁的非 APP 始终走付费墙。新增标记只决定角标，不决定版式。APP 的前 3 个明文和第 4 个起打码保持原样。
  var remote = view.listingShotUrl(row)
  if (!unlocked && (!app || isNew)) {
    return {
      listing_id: row.listing_id,
      state: 'paywall',
      fresh: isNew,
      platform: row.platform_label || row.platform_type || '',
      date: '',
      image: '',
      remote: remote,
      shot: ''
    }
  }
  if (isNew && unlocked) {
    return { listing_id: row.listing_id, state: 'new', platform: row.platform_name || row.platform_label || '', date: date || '新增', image: '', remote: remote, shot: '' }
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
  data: {
    filter: 'all',
    listFilter: '',
    days: [],
    groups: [],
    loaded: false,
    readyAll: false,
    readyUnlocked: false,
    allCount: '',
    unlockedCount: '',
    balance: '--'
  },
  onLoad: function (query) {
    // 带 unlocked=1 进来是这一次的指定。否则页面重建时用上次手动选的筛选，不用新增红点改选。
    if (query && query.unlocked === '1') {
      this._filterChosen = true
      this.setData({ filter: 'unlocked' })
      return
    }
    var pref = readFilterPref()
    if (pref) {
      this._filterChosen = true
      this.setData({ filter: pref })
    }
  },
  onShow: function () {
    nav.syncTab(this, 0)
    // nadou.searchesFilter 是别的页跳过来时的一次性指令，用完即删，不覆盖手动记住的筛选。
    var flag = ''
    try { flag = wx.getStorageSync('nadou.searchesFilter') || '' } catch (err) { flag = '' }
    if (flag) {
      try { wx.removeStorageSync('nadou.searchesFilter') } catch (err) {}
      this._filterChosen = true
      this.setData({ filter: flag === 'unlocked' ? 'unlocked' : 'all' })
    }
    this.paintDot()
    if (guard.loggedIn()) {
      var selfBal = this
      api.me().then(function (me) {
        selfBal.setData({ balance: typeof me.balance === 'number' ? String(me.balance) : '0' })
      }, function () {})
    }
    if (!guard.loggedIn()) {
      var guest = { loaded: true, days: [], groups: [], listFilter: this.data.filter || 'all' }
      if (guest.listFilter === 'unlocked') guest.readyUnlocked = true
      else guest.readyAll = true
      this.setData(guest)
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
    var self = this
    self._reorder = true
    var job = guard.loggedIn() ? self.load() : Promise.resolve()
    function stop() {
      self._reorder = false
      wx.stopPullDownRefresh()
    }
    job.then(stop, stop)
  },
  home: function () { nav.home() },
  beginLoad: function (filter) {
    var seq = (this._loadSeq || 0) + 1
    this._loadSeq = seq
    var chosen = filter || this.data.filter || 'all'
    if (chosen !== 'unlocked' && chosen !== 'all') chosen = 'all'
    return { seq: seq, filter: chosen, reorder: !!this._reorder }
  },
  // 只有这次点击/刷新仍然是当前筛选时，才允许写列表。计数请求不走这里。
  acceptList: function (ticket) {
    return !!(ticket && ticket.seq === this._loadSeq && ticket.filter === this.data.filter)
  },
  applyCount: function (ticket, key, total, fallback) {
    if (!ticket || ticket.seq !== this._loadSeq) return
    if (key !== 'allCount' && key !== 'unlockedCount') return
    var patch = {}
    patch[key] = countText(total, fallback)
    this.setData(patch)
  },
  load: function () {
    var self = this
    if (!self._filterChosen) {
      var pref = readFilterPref()
      if (pref) {
        self._filterChosen = true
        if (pref !== self.data.filter) self.setData({ filter: pref })
      }
    }
    var ticket = self.beginLoad()
    if (self._filterChosen) {
      return self.data.filter === 'unlocked' ? self.loadUnlocked(ticket) : self.loadAll(ticket)
    }
    // 只有从没选过筛选时，才因为有新增落到「已解锁」。选过的记在本地，页面重建后仍然优先。
    return api.unlockedBadge().then(function (body) {
      if (ticket.seq !== self._loadSeq) return
      nav.setDot(self, body && body.has_new)
      var filter = self.data.filter
      if (!self._filterChosen && body && body.has_new) filter = 'unlocked'
      self._filterChosen = true
      if (filter !== self.data.filter) self.setData({ filter: filter })
      ticket.filter = filter
      return filter === 'unlocked' ? self.loadUnlocked(ticket) : self.loadAll(ticket)
    }, function () {
      if (ticket.seq !== self._loadSeq) return
      self._filterChosen = true
      return self.loadAll(ticket)
    })
  },
  loadAll: function (ticket) {
    var self = this
    if (!ticket) ticket = self.beginLoad()
    api.unlockedPrograms(1, 0, 0).then(function (body) {
      self.applyCount(ticket, 'unlockedCount', body && body.total, body && (body.items || []).length)
    }, function () {})
    return Promise.all([
      api.searches(50, 0, 0),
      api.listSearchJobs(0, 20).catch(function () { return { items: [] } })
    ]).then(function (pair) {
      if (!self.acceptList(ticket)) return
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
          tone: 'batch',
          tagTone: 'brand'
        })
      })
      ;(body.items || []).forEach(function (item) {
        var label = dayLabel(item.searched_at)
        var bucket = bucketFor(label)
        var count = item.query_count || (item.names || []).length || 1
        var hits = Number(item.hit_programs) || 0
        var title = count > 1 ? ('批量 · ' + count + ' 个节目') : view.book((item.names || [])[0] || '检索')
        var unlockedNames = item.unlocked_programs || []
        var fullyUnlocked = hits > 0 && unlockedNames.length >= hits
        var tag = '未命中'
        var tone = 'miss'
        var summary = ''
        var hint = ''
        var action = ''
        var actionClass = 'pri'
        var when = clockOf(item.searched_at)
        if (count > 1 && hits) {
          tag = '命中 ' + hits + ' 个'
          tone = 'batch'
          summary = '命中 ' + hits + ' 个节目' + (item.platform_count ? ' · 共 ' + item.platform_count + ' 个平台' : '')
          hint = ((item.names || []).slice(0, 2).map(function (name) { return view.book(name) }).join(' ') + (count > 2 ? ' 等' : ''))
          action = '查看明细 ›'
          actionClass = 'sec'
        } else if (count <= 1 && hits) {
          tag = fullyUnlocked ? '已解锁' : '待解锁'
          tone = fullyUnlocked ? 'ok' : 'wait'
          summary = '发现 ' + (item.platform_count || 0) + ' 个在架平台'
          hint = fullyUnlocked ? '点击平台看原图、查来源或取证' : '含全平台截图与上架时间'
          action = fullyUnlocked ? '' : '去解锁'
        } else {
          summary = (when ? when + ' · ' : '') + '暂未发现侵权在架平台'
          when = ''
        }
        var unseen = Number(item.new_unseen) || 0
        bucket.rows.push({
          key: item.search_id,
          search_id: item.search_id,
          job_id: '',
          label: count > 1 ? ('批量检索 · ' + count + ' 个节目') : title,
          meta: '',
          summary: summary,
          when: when,
          hint: hint,
          action: action,
          actionClass: actionClass,
          tag: tag,
          tone: tone,
          tagTone: tone,
          newUnseen: unseen,
          badge: unseen ? ('+' + unseen + ' 新增') : ''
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
      var prevDays = self.data.days || []
      var hasRows = prevDays.some(function (bucket) { return bucket && bucket.rows && bucket.rows.length })
      // 返回刷新时新增标记已清，按新状态重排会让刚看过的行跳走。下拉刷新仍按新状态排。
      if (hasRows && !ticket.reorder) days = mergeDays(prevDays, days)
      self.setData({
        loaded: true,
        readyAll: true,
        listFilter: 'all',
        days: days,
        allCount: countText(body.total, (body.items || []).length)
      })
    }, function (error) {
      if (!self.acceptList(ticket)) return
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  loadUnlocked: function (ticket) {
    var self = this
    if (!ticket) ticket = self.beginLoad()
    api.searches(1, 0, 0).then(function (body) {
      self.applyCount(ticket, 'allCount', body && body.total, body && (body.items || []).length)
    }, function () {})
    return api.unlockedPrograms(20, 0, 1).then(function (body) {
      if (!self.acceptList(ticket)) return
      body = body || {}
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
      var prev = self.data.groups || []
      if (prev.length && ticket.reorder) groups = keepOpens(groups, prev)
      else if (prev.length) groups = mergeGroups(prev, groups)
      self.setData({
        loaded: true,
        readyUnlocked: true,
        listFilter: 'unlocked',
        groups: groups,
        unlockedCount: countText(body && body.total, groups.length)
      })
      self.fillThumbs(groups)
    }, function (error) {
      if (!self.acceptList(ticket)) return
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  fillThumbs: function (groups) {
    var self = this
    var gen = (self._thumbGen || 0) + 1
    self._thumbGen = gen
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
        if (gen !== self._thumbGen || self.data.filter !== 'unlocked') return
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
    writeFilterPref(filter)
    // 标签马上换成新筛选。这份筛选还没返回过时，先留着上一份列表，避免空状态或空白。
    // 已经有结果的筛选直接显示缓存。之后的响应不许再改 filter。
    var patch = { filter: filter }
    if (filter === 'all' && this.data.readyAll) patch.listFilter = 'all'
    if (filter === 'unlocked' && this.data.readyUnlocked) patch.listFilter = 'unlocked'
    this.setData(patch)
    var ticket = this.beginLoad(filter)
    if (filter === 'unlocked') this.loadUnlocked(ticket)
    else this.loadAll(ticket)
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
  },
  beans: function () {
    if (!guard.loggedIn()) {
      wx.navigateTo({ url: '/pages/login/index' })
      return
    }
    wx.navigateTo({ url: '/pages/beans/index' })
  },
  onThumbError: function (e) {
    var id = e.currentTarget.dataset.id
    var groups = (this.data.groups || []).map(function (group) {
      var rows = (group.rows || []).map(function (row) {
        if (row.listing_id === id) return Object.assign({}, row, { shot: '' })
        return row
      })
      return Object.assign({}, group, { rows: rows, shown: (group.shown || []).map(function (row) {
        if (row.listing_id === id) return Object.assign({}, row, { shot: '' })
        return row
      }) })
    })
    this.setData({ groups: groups })
  }
})
