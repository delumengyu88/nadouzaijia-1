var api = require('../../api/v3')
var guard = require('../../utils/guard')
var media = require('../../utils/media')
var filename = require('../../utils/filename')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var shots = require('../../utils/shot-cache')
var buy = require('../../utils/buy')

var POLL_MS = 1500

function sameValue(a, b) {
  return JSON.stringify(a) === JSON.stringify(b)
}

function plainProgram(value) {
  return String(value || '').replace(/[《》\s]/g, '')
}

function newLockedCount(program) {
  var marked = 0
  var locked = 0
  ;((program && program.listings) || []).forEach(function (row) {
    if (!row || row.unlocked || row.delisted) return
    locked += 1
    if (row.is_new) marked += 1
  })
  return marked || locked
}

// 这个节目以前解锁过，这次检索里又有后端标了「新增」且仍打码的平台。单搜、批量、历史都用它。
function hasTopup(program) {
  var found = false
  ;((program && program.listings) || []).forEach(function (row) {
    if (row && row.is_new && !row.unlocked && !row.delisted) found = true
  })
  return found
}

function topupCopy(program) {
  var n = newLockedCount(program) || 1
  return view.book(program.program_title || program.program_name) + '新增 ' + n + ' 个平台，再解锁需 1 灵石'
}

function statusLabel(status) {
  if (status === 'done') return '已完成'
  if (status === 'running') return '检索中'
  if (status === 'miss') return '未命中'
  return '排队'
}

function jobRows(job) {
  var items = (job && job.items) || []
  if (!items.length) {
    items = ((job && job.names) || []).map(function (name) {
      return { query: name, status: 'queued', hit: false, platform_count: 0 }
    })
  }
  return items.map(function (item, index) {
    var status = item.status || 'queued'
    var sub = ''
    if (status === 'done') sub = '命中 ' + (Number(item.platform_count) || 0) + ' 个平台'
    else if (status === 'running') sub = '正在检索这一条'
    else if (status === 'queued') sub = '等待检索'
    return {
      key: index + '-' + (item.query || ''),
      query: item.query || '',
      title: view.book(item.query || ''),
      status: status,
      label: statusLabel(status),
      sub: sub
    }
  })
}

function markFresh(model, body) {
  var src = {}
  ;((body && body.results) || []).forEach(function (result) {
    ;(result.programs || []).forEach(function (program) {
      ;(program.listings || []).forEach(function (row) {
        if (row && row.listing_id) src[row.listing_id] = row
      })
    })
  })
  ;(model.programs || []).forEach(function (program) {
    program.fresh = []
    ;(program.listings || []).forEach(function (row) {
      var raw = src[row.listing_id] || {}
      row.is_new = !!raw.is_new
      if (raw.platform_type) row.platform_type = raw.platform_type
      if (raw.platform_label) row.platform_label = raw.platform_label
      if (raw.platform_name) row.platform_name = raw.platform_name
      if (!row.is_new || row.delisted) return
      var app = row.app || row.platform_type === 'APP'
      if (row.unlocked && app) {
        program.fresh.push({
          listing_id: row.listing_id,
          state: 'new',
          platform: row.platform_name || row.name,
          date: row.listed || row.first || '新增',
          shot: row.shot || '',
          program_name: program.program_name
        })
      } else if (!row.unlocked) {
        program.fresh.push({
          listing_id: row.listing_id,
          state: 'paywall',
          platform: row.visible || row.platform_label || row.rest || row.platform_type || '',
          cover: !!row.cover,
          blocks: row.blocks || [],
          date: '',
          shot: row.shot || '',
          program_name: program.program_name
        })
      }
    })
  })
}

function stamp(iso) {
  var m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(String(iso || ''))
  return m ? Number(m[2]) + '月' + Number(m[3]) + '日 ' + m[4] : ''
}

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    title: '检索结果',
    channelFilter: 'all',
    phase: 'loading',
    mode: 'single',
    historical: false,
    visiblePrograms: [],
    rows: [],
    shownCounts: [],
    misses: [],
    missCards: [],
    listingTotal: 0,
    lockedCount: 0,
    stillLocked: 0,
    unlockedCount: 0,
    searchedText: '',
    guest: false,
    agreed: false,
    frozen: false,
    downloadCharge: false,
    downloadsLeft: 0,
    downloadsAfter: 0,
    emptyTitle: '',
    loadingTitle: '',
    programTotal: 0,
    hitPrograms: 0,
    headMode: '',
    headLabel: '',
    priceLine: '',
    showUnlockAll: false,
    bar: '',
    barSub: '',
    barMain: '',
    sheet: '',
    payWith: 'member',
    sheetTitle: '',
    sheetHint: '',
    sheetTopup: false,
    quoteItems: [],
    quoteNote: '',
    total: 0,
    totalText: '',
    balance: 0,
    after: 0,
    shortfall: 0,
    minQty: 1,
    shortPrice: '¥99',
    need: 1,
    memberOk: false,
    memberActive: false,
    memberLeft: 0,
    memberAfter: 0,
    memberFrom: '¥299',
    quota: { member: '', what: '' },
    busy: false,
    error: '',
    jobItems: [],
    doneCount: 0,
    nameCount: 0,
    progressWidth: '0%',
    currentName: ''
  },
  onLoad: function (query) {
    this.setData(nav.layout())
    this.names = []
    this.jobNames = []
    this.searchId = query.id || ''
    this.jobId = query.job || ''
    this.historical = query.history === '1'
    this.focusProgram = query.program ? decodeURIComponent(query.program) : ''
    this.gemFen = 2900
    this.guestMode = query.guest === '1'
    this._pollGen = 0
    this._settled = false
    if (!guard.loggedIn()) {
      if (this.jobId || this.searchId) {
        this.setData({ phase: 'error', title: this.jobId ? '批量检索' : '检索结果', error: '登录后查看这份检索' })
        return
      }
      this.guestMode = true
      this.loadPending()
      return
    }
    this.loadPricing()
    if (this.jobId) return
    if (this.guestMode) {
      this.loadPending()
      return
    }
    if (this.searchId && this.historical) this.loadHistory()
    else this.loadPending()
  },
  onShow: function () {
    var hint = ''
    try { hint = wx.getStorageSync('nadou.payHint') || '' } catch (err) { hint = '' }
    if (hint) {
      try { wx.removeStorageSync('nadou.payHint') } catch (err) {}
      ui.tell(hint)
      if (this.searchId && this.model) this.reload()
    }
    if (guard.loggedIn()) {
      var selfBal = this
      api.me().then(function (me) {
        if (typeof me.balance === 'number') selfBal.setData({ balance: me.balance })
      }, function () {})
    }
    if (this.model) this.consumeUnlock()
    if (this.jobId && !this._settled && (this.data.phase === 'loading' || this.data.phase === 'progress')) {
      this.pollJob()
    }
  },
  onHide: function () { this.stopPoll() },
  onUnload: function () { this.stopPoll() },
  loadPricing: function () {
    var self = this
    api.pricing().then(function (body) {
      if (body.gem_fen) self.gemFen = body.gem_fen
      var tiers = body.member_tiers || []
      if (tiers.length) {
        var low = tiers.reduce(function (m, t) { return Math.min(m, t.amount_fen) }, tiers[0].amount_fen)
        self.setData({ memberFrom: view.yuanLabel(low) })
      }
    }, function () {})
  },
  stopPoll: function () {
    this._pollGen = (this._pollGen || 0) + 1
    if (this._pollTimer) {
      clearTimeout(this._pollTimer)
      this._pollTimer = 0
    }
  },
  pollJob: function () {
    var self = this
    if (!self.jobId) return
    if (self._pollTimer) {
      clearTimeout(self._pollTimer)
      self._pollTimer = 0
    }
    var gen = (self._pollGen = (self._pollGen || 0) + 1)
    api.getSearchJob(self.jobId).then(function (job) {
      if (gen !== self._pollGen) return
      self.jobNames = job.names || self.jobNames || []
      if (job.status === 'done' && job.search_id) {
        self.finishJob(job.search_id)
        return
      }
      if (job.status === 'failed') {
        self._jobFailed = true
        self.stopPoll()
        self.setData({
          phase: 'error',
          title: '批量检索',
          error: (job.error && job.error.message) || '批量检索没有完成，请重试'
        })
        return
      }
      self.renderProgress(job)
      self._pollTimer = setTimeout(function () {
        if (gen !== self._pollGen) return
        self.pollJob()
      }, POLL_MS)
    }, function (error) {
      if (gen !== self._pollGen) return
      self.setData({ phase: 'error', title: '批量检索', error: view.messageOf(error) })
    })
  },
  renderProgress: function (job) {
    var items = jobRows(job)
    var done = Number(job.done_count) || 0
    var total = Number(job.name_count) || items.length || 0
    var current = ''
    items.forEach(function (item) {
      if (!current && item.status === 'running') current = item.title
    })
    if (!current) {
      items.forEach(function (item) {
        if (!current && item.status === 'queued') current = item.title
      })
    }
    var width = total ? Math.max(0, Math.min(100, Math.round(done / total * 100))) : 0
    this.setData({
      phase: 'progress',
      title: '批量检索',
      jobItems: items,
      doneCount: done,
      nameCount: total,
      currentName: current,
      progressWidth: width + '%'
    })
  },
  finishJob: function (searchId) {
    var self = this
    self._settled = true
    self.stopPoll()
    self.searchId = searchId
    self.historical = false
    api.searchDetail(searchId).then(function (body) {
      self.jobId = ''
      self.names = []
      ;(body.results || []).forEach(function (result) {
        if (result.query) self.names.push(result.query)
      })
      self.show(body, false)
    }, function (error) {
      self._settled = false
      self.setData({ phase: 'error', title: '检索结果', error: view.messageOf(error) })
    })
  },
  resubmit: function () {
    var self = this
    var names = self.jobNames || []
    if (!names.length) {
      self.setData({ phase: 'error', error: '没有要检索的节目' })
      return
    }
    self.setData({ phase: 'loading', title: '批量检索', error: '' })
    api.createSearchJob(names, api.requestId()).then(function (body) {
      self.jobId = body.job_id
      self._settled = false
      self.pollJob()
    }, function (error) {
      self.setData({ phase: 'error', title: '批量检索', error: view.messageOf(error) })
    })
  },
  loadPending: function () {
    var names = []
    try { names = wx.getStorageSync('nadou.pendingNames') || [] } catch (err) { names = [] }
    try { wx.removeStorageSync('nadou.pendingNames') } catch (err) {}
    if (!names.length) {
      this.setData({ phase: 'error', error: '没有要检索的节目' })
      return
    }
    this.run(names)
  },
  run: function (names) {
    var self = this
    this.names = names
    this.setData({
      phase: 'loading',
      title: '检索结果',
      loadingTitle: names.length === 1 ? view.book(names[0]) : (names.length + ' 个节目')
    })
    var job = self.guestMode ? api.guestSearch(names).then(function (body) {
      var programs = (body.programs || []).map(function (p) {
        return {
          program_name: p.program_name,
          program_title: p.program_name,
          match: 'exact',
          unlocked: false,
          platform_count: p.platform_count,
          group_counts: p.group_counts || {},
          listings: [],
          locked_count: p.platform_count
        }
      })
      return {
        guest: true,
        platform_count: body.platform_count,
        results: [{ query: names[0] || '', hit: programs.length > 0, programs: programs }]
      }
    }) : api.search(names)
    job.then(function (body) {
      self.searchId = body.search_id || ''
      self.historical = false
      self.show(body, false)
    }, function (error) {
      self.setData({ phase: 'error', error: view.messageOf(error) })
    })
  },
  loadHistory: function () {
    var self = this
    this.setData({ phase: 'loading', title: '检索结果', loadingTitle: '' })
    api.searchDetail(this.searchId).then(function (body) {
      self.searchId = body.search_id || self.searchId
      self.names = []
      ;(body.results || []).forEach(function (result) {
        if (result.query) self.names.push(result.query)
      })
      self.show(body, true)
    }, function (error) {
      self.setData({ phase: 'error', error: view.messageOf(error) })
    })
  },
  reload: function () {
    var self = this
    if (!this.searchId) return
    var open = {}
    ;((this.model && this.model.programs) || []).forEach(function (p) { if (p.open) open[p.program_name] = true })
    api.searchDetail(this.searchId).then(function (body) {
      self.show(body, self.historical, open)
    }, ui.fail)
  },
  show: function (body, historical, open) {
    var model = view.presentSearch(body, { historical: historical, searchId: this.searchId })
    model.programs.forEach(function (p) {
      p.settled = !!(p.paid || p.unlocked)
      p.chips = view.shownCounts([p.group_counts])
      p.liveCount = p.platform_count || (p.listings || []).length
      if (open && open[p.program_name]) p.open = true
    })
    if (this.focusProgram) {
      var focus = plainProgram(this.focusProgram)
      model.programs.forEach(function (p) {
        p.open = plainProgram(p.program_name) === focus || plainProgram(p.program_title) === focus
      })
    }
    markFresh(model, body)
    model.programs.forEach(function (p) {
      p.topup = hasTopup(p)
      view.listRows(p)
      var kept = []
      var seenName = {}
      var locked = []
      ;(p.rows || []).forEach(function (row) {
        if (!row.unlocked && !row.delisted) {
          locked.push(row)
          return
        }
        var key = row.name || row.listing_id
        var prev = seenName[key]
        if (!prev) {
          seenName[key] = row
          kept.push(row)
          return
        }
        if (row.is_new && !prev.is_new) {
          kept[kept.indexOf(prev)] = row
          seenName[key] = row
        }
      })
      p.rows = kept.concat(locked)
    })
    this.model = model
    this.restoreShots()
    var names = this.names || []
    this.setData({
      phase: model.empty ? 'empty' : 'ready',
      mode: model.single ? 'single' : 'batch',
      historical: historical,
      searchedText: stamp(body.searched_at),
      guest: !!body.guest,
      downloadCharge: !!body.download_charge,
      downloadsLeft: Number(body.downloads_left) || 0,
      title: '检索结果',
      channelFilter: 'all',
      misses: model.misses,
      programTotal: model.programs.length + model.misses.length,
      hitPrograms: model.programs.length,
      listingTotal: body.guest ? (Number(body.platform_count) || model.listingTotal) : model.listingTotal,
      shownCounts: view.shownCounts(model.programs.map(function (p) { return p.group_counts })),
      emptyTitle: names.length === 1 ? view.book(names[0]) : (names.length ? '这 ' + names.length + ' 个节目' : '结果')
    })
    this.publish()
    this.fillThumbs()
    this.consumeUnlock()
  },
  onPageScroll: function () {
    if (this.model) this.markSeen(this.model)
  },
  prepareShot: function (mode) {
    if (mode !== 'unlock' || !this.model) {
      if (mode === 'unlock') this.openUnlock()
      return
    }
    var programs = this.model.programs || []
    var target = null
    programs.forEach(function (p) { if (!target && view.canUnlock(p)) target = p })
    if (!target && programs.length) target = programs[0]
    programs.forEach(function (p) { p.selected = p === target })
    this.publish()
    this.openUnlock()
  },
  markSeen: function (model) {
    if (this._seenPosted || !this.searchId) return
    var opened = (model.programs || []).some(function (program) { return program.unlocked || program.paid })
    if (!opened) return
    this._seenPosted = true
    api.markSearchSeen(this.searchId).then(function () {}, function () {})
  },
  consumeUnlock: function () {
    var name = ''
    try { name = wx.getStorageSync('nadou.resultUnlock') || '' } catch (err) { name = '' }
    if (!name || !this.model) return
    try { wx.removeStorageSync('nadou.resultUnlock') } catch (err) {}
    this.unlockProgram({ currentTarget: { dataset: { name: name } } })
  },
  // 勾选、展开/收起只改选中、展开和底栏；列表行（含截图）不重发。
  publishChrome: function () {
    if (!this.model) return
    var patch = this.publishPatch()
    var programs = this.model.programs
    delete patch.visiblePrograms
    delete patch.rows
    delete patch.missCards
    var data = this.data
    // this.data 里的节目对象可能和 model 是同一个引用，改完 model 后比对不出变化，所以这两个字段总是写。
    programs.forEach(function (p, i) {
      if (!(data.visiblePrograms && data.visiblePrograms[i])) return
      patch['visiblePrograms[' + i + '].selected'] = !!p.selected
      patch['visiblePrograms[' + i + '].open'] = !!p.open
    })
    Object.keys(patch).forEach(function (key) {
      if (sameValue(data[key], patch[key])) delete patch[key]
    })
    if (Object.keys(patch).length) this.setData(patch)
  },
  publish: function () {
    if (!this.model) return
    this.setData(this.publishPatch())
  },
  publishPatch: function () {
    if (!this.model) return {}
    var programs = this.model.programs
    var single = this.model.single
    var first = programs[0] || null
    var unsettled = programs.filter(function (p) { return !p.settled })
    var picked = programs.filter(function (p) { return p.selected && view.canUnlock(p) && !p.settled })
    var unlockedCount = programs.filter(function (p) { return p.settled }).length
    var patch = {
      visiblePrograms: programs,
      lockedCount: unsettled.length,
      stillLocked: unsettled.length,
      unlockedCount: unlockedCount,
      showUnlockAll: !single && unsettled.length > 0,
      priceLine: '',
      headMode: '',
      headLabel: '',
      bar: '',
      barSub: '',
      barMain: '',
      rows: single && first ? (first.rows || []) : [],
      missCards: (this.model.misses || []).map(function (name, i) {
        return { key: 'm' + i, title: view.book(name) }
      })
    }
    if (single && first && !(this.guestMode || this.data.guest)) {
      if (first.topup || ((first.paid || first.unlocked) && newLockedCount(first))) {
        patch.headMode = 'topup'
        patch.priceLine = '1 灵石'
      } else if (!first.unlocked && !first.paid) {
        patch.headMode = 'unlock'
        patch.priceLine = '1 灵石'
      } else if (first.unlocked || first.paid) {
        patch.headMode = 'download'
      }
    }
    if (!single && unsettled.length) {
      patch.priceLine = unsettled.length + ' 灵石'
    }
    if (this.guestMode || this.data.guest) {
      return patch
    }
    if (!single && picked.length) {
      patch.bar = 'unlock'
      patch.barSub = '已选 ' + picked.length + ' 个节目'
      patch.barMain = picked.length + ' 灵石'
    } else if (!single && unlockedCount && !unsettled.length) {
      patch.bar = 'download'
    }
    return patch
  },
  shotCache: function () {
    if (!this._shots) this._shots = {}
    return this._shots
  },
  // 重新生成的行 shot 为空：从本页缓存里拿回已经显示过的那张图。
  restoreShots: function () {
    var cache = this.shotCache()
    if (!this.model) return
    this.model.programs.forEach(function (program) {
      ;(program.listings || []).forEach(function (row) {
        var key = shots.shotKey(row)
        if (key && !row.shot && cache[key]) row.shot = cache[key]
      })
      ;(program.fresh || []).forEach(function (item) {
        if (item.shot) return
        ;(program.listings || []).forEach(function (row) {
          if (row.listing_id === item.listing_id && row.shot) item.shot = row.shot
        })
      })
    })
  },
  // 只更新这一行截图所在的数据路径，不整表重发。
  shotPatch: function (row, patch) {
    var programs = (this.model && this.model.programs) || []
    var data = this.data
    var first = programs[0] || null
    programs.forEach(function (program, pi) {
      ;(program.rows || []).forEach(function (item, ri) {
        if (item !== row) return
        var path = 'visiblePrograms[' + pi + '].rows[' + ri + '].shot'
        if (data.visiblePrograms && data.visiblePrograms[pi]) patch[path] = row.shot
      })
      ;(program.fresh || []).forEach(function (item, fi) {
        if (item.listing_id !== row.listing_id) return
        item.shot = row.shot
        var path = 'visiblePrograms[' + pi + '].fresh[' + fi + '].shot'
        if (data.visiblePrograms && data.visiblePrograms[pi] && data.visiblePrograms[pi].fresh) patch[path] = row.shot
      })
    })
    if (this.model && this.model.single && first) {
      ;(first.rows || []).forEach(function (item, ri) {
        if (item === row) patch['rows[' + ri + '].shot'] = row.shot
      })
    }
  },
  onThumbError: function (e) {
    var id = e.currentTarget.dataset.id
    if (!id || !this.model) return
    var self = this
    this.model.programs.forEach(function (program) {
      ;(program.listings || []).forEach(function (row) {
        if (row.listing_id === id) {
          row.shot = ''
          self.shotPatch(row, {})
        }
      })
    })
    this.setData({ rows: this.data.rows, visiblePrograms: this.data.visiblePrograms })
  },
  fillThumbs: function () {
    var self = this
    var cache = this.shotCache()
    var jobs = []
    this.model.programs.forEach(function (program) {
      program.listings.forEach(function (row) {
        if (view.shotSource(row) && !row.shot) jobs.push(row)
      })
    })
    if (!jobs.length) return
    var cursor = 0
    var pending = {}
    var dirty = false
    var timer = null
    function flush() {
      if (timer) return
      timer = setTimeout(function () {
        timer = null
        var patch = pending
        pending = {}
        if (dirty) {
          dirty = false
          self.setData(patch)
        }
      }, 120)
    }
    function next() {
      if (cursor >= jobs.length) return
      var row = jobs[cursor++]
      var key = shots.shotKey(row)
      media.download(view.shotSource(row)).then(function (path) {
        if (path) {
          if (key && cache[key]) path = cache[key]
          else if (key) cache[key] = path
          row.shot = path
          self.shotPatch(row, pending)
          dirty = true
          flush()
        }
        next()
      }, next)
    }
    next()
    next()
    next()
  },
  toggleProgram: function (e) {
    var name = e.currentTarget.dataset.name
    this.model.programs.forEach(function (program) {
      if (program.program_name === name && !program.settled && view.canUnlock(program)) {
        program.selected = !program.selected
      }
    })
    this.publishChrome()
  },
  toggleOpen: function (e) {
    var name = e.currentTarget.dataset.name
    this.model.programs.forEach(function (program) {
      if (program.program_name === name) program.open = !program.open
    })
    this.publishChrome()
  },
  unlockProgram: function (e) {
    var name = e.currentTarget.dataset.name
    if (!name || !this.model) return
    this.model.programs.forEach(function (program) {
      program.selected = program.program_name === name && view.canUnlock(program) && !program.settled
    })
    this.publish()
    this.openUnlock()
  },
  unlockAll: function () {
    var any = false
    this.model.programs.forEach(function (program) {
      var pick = !program.settled && view.canUnlock(program)
      program.selected = !!pick
      if (pick) any = true
    })
    this.publish()
    if (any) this.openUnlock()
    else ui.tell('没有要解锁的节目')
  },
  lineIsNew: function (id) {
    var found = false
    ;((this.model && this.model.programs) || []).forEach(function (program) {
      ;(program.listings || []).forEach(function (row) {
        if (row.listing_id === id && row.is_new) found = true
      })
    })
    return found
  },
  openLine: function (e) {
    var id = e.currentTarget.dataset.id
    if (this.lineIsNew(id)) this.markSeen(this.model)
    if (Number(e.currentTarget.dataset.open)) this.openRow(e)
    else this.openLockRow(e)
  },
  openLockRow: function (e) {
    var id = e.currentTarget.dataset.id
    var name = ''
    var delisted = false
    ;(this.model.programs || []).forEach(function (program) {
      ;(program.listings || []).forEach(function (row) {
        if (row.listing_id !== id) return
        if (row.delisted) delisted = true
        name = program.program_name
      })
    })
    if (delisted || !name) return
    this.model.programs.forEach(function (program) {
      program.selected = program.program_name === name && view.canUnlock(program)
    })
    this.publishChrome()
    this.openUnlock()
  },
  openRow: function (e) {
    var id = e.currentTarget.dataset.id
    if (!id || !this.model) return
    var unlocked = false
    this.model.programs.forEach(function (program) {
      program.listings.forEach(function (row) {
        if (row.listing_id === id) unlocked = row.unlocked
      })
    })
    if (!unlocked) return
    wx.navigateTo({ url: '/pages/listing/index?id=' + id + '&search_id=' + this.searchId })
  },
  targetNames: function () {
    var programs = this.model.programs
    if (this.model.single && programs[0] && view.canUnlock(programs[0])) return [programs[0].program_name]
    return programs.filter(function (program) {
      return program.selected && view.canUnlock(program)
    }).map(function (program) { return program.program_name })
  },
  setChannel: function (e) {
    var key = e.currentTarget.dataset.key || 'all'
    this.setData({ channelFilter: key })
  },
  openUnlock: function () {
    if (!guard.ensure()) return
    var self = this
    var names = this.targetNames()
    if (!names.length) {
      ui.tell('请选择节目')
      return
    }
    if (!this.searchId) {
      ui.tell('请从检索结果里解锁')
      return
    }
    this.quoteRequest = api.requestId()
    this.pendingNames = names
    ui.loading(true)
    api.unlockQuote(names, this.searchId).then(function (quote) {
      ui.loading(false)
      self.renderQuote(quote, names)
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  renderQuote: function (quote, names) {
    var self = this
    var counts = {}
    ;(this.model.programs || []).forEach(function (p) { counts[p.program_name] = p })
    var need = Number(quote.member_views_need) || (quote.items || []).length || 1
    var left = Number(quote.member_views_left) || 0
    var active = !!quote.member_active
    var memberOk = active && left >= need
    var items = (quote.items || []).map(function (item, i) {
      var p = counts[item.program_name] || {}
      return {
        key: item.program_name || String(i),
        name: view.showTitle(p.program_title || item.program_name),
        sub: p.platform_count ? (p.platform_count + ' 个平台') : '',
        priceText: memberOk ? '1 次查看' : (item.beans || 1) + ' 灵石'
      }
    })
    if (!items.length) {
      ui.tell('这些节目已经解锁')
      this.reload()
      return
    }
    var note = ''
    if ((quote.already_unlocked || []).length) {
      note = '已解锁、不再扣：' + quote.already_unlocked.map(view.book).join('、')
    }
    var total = Number(quote.total) || 0
    var shortfall = Number(quote.shortfall) || 0
    this.expected = quote.total
    var first = this.model.programs[0] || {}
    var tops = names.filter(function (name) {
      var program = counts[name]
      return program && (program.topup || (program.settled && newLockedCount(program)))
    })
    var sheetTopup = tops.length > 0 && tops.length === names.length
    var hint = names.length === 1
      ? '解锁后看全部 ' + ((counts[names[0]] || {}).platform_count || '') + ' 个平台的截图、链接、上架时间和报告下载'
      : '解锁 ' + names.length + ' 个节目，每个 1 灵石'
    if (sheetTopup && names.length === 1) hint = topupCopy(counts[names[0]])
    else if (sheetTopup) hint = '新增平台再解锁需 ' + names.length + ' 灵石'
    var startQty = Math.max(1, shortfall || 1)
    var patch = {
      sheet: 'unlock',
      sheetHint: hint,
      sheetTopup: sheetTopup,
      quoteItems: items,
      quoteNote: note,
      total: total,
      totalText: String(total),
      balance: quote.balance || 0,
      after: quote.after || 0,
      shortfall: shortfall,
      minQty: startQty,
      offerId: 'gem',
      sheetQty: startQty,
      gemPrice: view.yuanLabel(this.gemFen),
      sheetTotal: view.yuanLabel(startQty * this.gemFen),
      payTotal: view.yuanLabel(startQty * this.gemFen),
      need: need
    }
    this.setData(patch)
    this.loadOffers()
    api.me().then(function (me) {
      self.setData({ frozen: !!(me && me.frozen) })
    }, function () {})
  },
  loadOffers: function () {
    var self = this
    api.packages().then(function (body) {
      if (body && body.gem_fen) self.gemFen = body.gem_fen
      var need = Number(self.data.shortfall) || 1
      var rows = (body.packages || []).filter(function (row) { return row.id && row.id !== 'gem' }).map(function (row) {
        var beans = Number(row.beans) || 0
        var amount = Number(row.amount_fen) || 0
        return {
          id: row.id,
          title: row.title || row.id,
          beans: beans,
          amount: amount,
          price: view.yuanLabel(amount),
          disabled: beans < need
        }
      })
      self.offers = rows
      self.setData({ offers: rows, gemPrice: view.yuanLabel(self.gemFen) })
      self.syncPayTotal()
    }, function () {})
  },
  syncPayTotal: function () {
    var offerId = this.data.offerId
    var amount = this.data.sheetQty * this.gemFen
    var rows = this.offers || this.data.offers || []
    var i
    if (offerId && offerId !== 'gem') {
      for (i = 0; i < rows.length; i++) {
        if (rows[i].id === offerId) { amount = rows[i].amount; break }
      }
    }
    this.setData({
      sheetTotal: view.yuanLabel(this.data.sheetQty * this.gemFen),
      payTotal: view.yuanLabel(amount)
    })
  },
  pickOffer: function (e) {
    var id = e.currentTarget.dataset.id || 'gem'
    if (e.currentTarget.dataset.off === true || e.currentTarget.dataset.off === 'true') return
    var rows = this.data.offers || []
    var i
    for (i = 0; i < rows.length; i++) {
      if (rows[i].id === id && rows[i].disabled) return
    }
    this.setData({ offerId: id })
    this.syncPayTotal()
  },
  stepQty: function (e) {
    var dir = Number(e.currentTarget.dataset.dir) || 0
    var next = this.data.sheetQty + dir
    var min = Number(this.data.minQty) || 1
    if (next < min) return
    if (next > 99) return
    this.setData({ sheetQty: next, offerId: 'gem' })
    this.syncPayTotal()
  },
  closeSheet: function () {
    this.setData({ sheet: '' })
    this.quoteRequest = ''
  },
  noop: function () {},
  service: function () {
    wx.navigateTo({ url: '/pages/service/index' })
  },
  platformRequest: function () {
    var url = '/pages/platform-request/index?openForm=1'
    if (!guard.loggedIn()) {
      wx.navigateTo({ url: '/pages/login/index?next=' + encodeURIComponent(url) })
      return
    }
    wx.navigateTo({ url: url })
  },
  payUnlock: function () {
    var self = this
    if (self.data.busy) return
    if (self.data.frozen) {
      ui.tell('账户因退款冻结，请联系客服')
      return
    }
    if (!self.data.agreed) {
      ui.tell('请先阅读并同意协议')
      return
    }
    var packageId = self.data.offerId && self.data.offerId !== 'gem' ? self.data.offerId : 'gem'
    var qty = packageId === 'gem' ? self.data.sheetQty : 1
    self.setData({ busy: true })
    buy.rechargeOffer(packageId, qty, {
      search_id: self.searchId,
      programs: self.pendingNames || []
    }).then(function (done) {
      self.setData({ busy: false, sheet: '' })
      if (!done.arrived) {
        ui.tell('支付结果确认中，请稍后再试')
        return
      }
      var paid = (done.result && done.result.order) || {}
      var unlock = paid.pay_unlock || {}
      if (unlock.skipped) {
        ui.tell('已到账 ' + (unlock.credited || qty) + ' 颗，还差 ' + (unlock.shortfall || 0) + ' 颗')
        self.reload()
        return
      }
      ui.tell('已支付并解锁')
      self.reload()
    }, function (error) {
      self.setData({ busy: false })
      ui.fail(error)
    })
  },
  choosePay: function (e) {
    var withWhat = (e && e.currentTarget && e.currentTarget.dataset.with) || 'member'
    this.setData({ payWith: withWhat })
  },
  confirm: function (e) {
    this.confirmWith((e && e.currentTarget.dataset.with) || this.data.payWith || 'auto')
  },
  confirmWith: function (payWith) {
    var self = this
    if (self.data.busy) return
    if (self.data.frozen) {
      ui.tell('账户因退款冻结，请联系客服')
      return
    }
    if (!self.quoteRequest) self.quoteRequest = api.requestId()
    var rid = self.quoteRequest
    self.setData({ busy: true })
    var expected = payWith === 'member' ? null : self.expected
    api.unlock(self.pendingNames, self.searchId, rid, expected, payWith).then(function (result) {
      self.quoteRequest = ''
      self.setData({ busy: false, sheet: '' })
      if (result.paid_with === 'member') ui.tell('已用 ' + (result.member_views || 1) + ' 次会员查看')
      else ui.tell('已扣 ' + (result.beans || 0) + ' 灵石，余额 ' + (result.balance || 0))
      self.model.programs.forEach(function (program) { program.selected = false })
      self.reload()
    }, function (error) {
      self.setData({ busy: false })
      if (error.code === 'quote_changed') self.quoteRequest = ''
      if (error.code === 'member_views_used_up' || error.code === 'insufficient_beans') {
        self.quoteRequest = ''
        self.openUnlock()
      }
      ui.fail(error)
    })
  },
  download: function () {
    if (!guard.ensure()) return
    if (!this.searchId) return
    if (this.data.downloadCharge) {
      var left = Number(this.data.downloadsLeft) || 0
      this.setData({ sheet: 'download', downloadsAfter: Math.max(0, left - 1) })
      return
    }
    this.saveReport()
  },
  saveReport: function () {
    var self = this
    if (!this.searchId) return
    self.setData({ sheet: '' })
    ui.loading(true)
    media.openDoc('/api/v3/searches/' + this.searchId + '/export', 'xlsx', filename.downloadName('检索结果表', 'xlsx')).then(function () {
      ui.loading(false)
      if (self.data.downloadCharge && self.searchId) self.reload()
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  toggleAgree: function () {
    this.setData({ agreed: !this.data.agreed })
  },
  openDoc: function (e) {
    wx.navigateTo({ url: '/pages/legal-doc/index?id=' + e.currentTarget.dataset.id })
  },
  login: function () {
    try { wx.setStorageSync('nadou.pendingNames', this.names || []) } catch (err) {}
    wx.navigateTo({ url: '/pages/login/index?next=search' })
  },
  again: function () {
    try { wx.setStorageSync('nadou.homeDraft', (this.names || []).join('\n')) } catch (err) {}
    wx.switchTab({ url: '/pages/home/index' })
  },
  retry: function () {
    if (this._jobFailed && this.jobNames && this.jobNames.length) {
      this._jobFailed = false
      this.resubmit()
      return
    }
    if (this.jobId && !this._settled) {
      this.pollJob()
      return
    }
    if (this.historical && this.searchId) this.loadHistory()
    else if (this.names && this.names.length) this.run(this.names)
    else this.loadPending()
  },
  back: function () { nav.back() },
  home: function () { nav.home() }
})
