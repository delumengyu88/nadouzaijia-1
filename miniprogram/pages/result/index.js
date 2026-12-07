var api = require('../../api/v3')
var guard = require('../../utils/guard')
var media = require('../../utils/media')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var buy = require('../../utils/buy')

function plainProgram(value) {
  return String(value || '').replace(/[《》\s]/g, '')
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
          date: row.first || '新增',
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

function programFresh(page, listingId) {
  var found = []
  ;(((page.model && page.model.programs) || [])).forEach(function (program) {
    ;(program.fresh || []).forEach(function (item) {
      if (item.listing_id === listingId) found.push(item)
    })
  })
  return found
}

function stamp(iso) {
  var m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(String(iso || ''))
  return m ? Number(m[2]) + '月' + Number(m[3]) + '日 ' + m[4] : ''
}

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    title: '搜索结果',
    phase: 'loading',
    mode: 'single',
    historical: false,
    visiblePrograms: [],
    freeRows: [],
    lockRows: [],
    groups: [],
    shownCounts: [],
    misses: [],
    listingTotal: 0,
    lockedCount: 0,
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
    unlockedSingle: false,
    bar: '',
    barSub: '',
    barMain: '',
    sheet: '',
    payWith: 'member',
    sheetTitle: '',
    sheetHint: '',
    quoteItems: [],
    quoteNote: '',
    total: 0,
    totalText: '',
    balance: 0,
    after: 0,
    shortfall: 0,
    shortPrice: '¥99',
    need: 1,
    memberOk: false,
    memberActive: false,
    memberLeft: 0,
    memberAfter: 0,
    memberFrom: '¥299',
    quota: { member: '', what: '' },
    busy: false,
    error: ''
  },
  onLoad: function (query) {
    this.setData(nav.layout())
    this.names = []
    this.searchId = query.id || ''
    this.historical = query.history === '1'
    this.focusProgram = query.program ? decodeURIComponent(query.program) : ''
    this.gemFen = 9900
    this.guestMode = query.guest === '1'
    if (!guard.loggedIn()) {
      if (this.searchId) {
        this.setData({ phase: 'error', error: '登录后查看这份检索' })
        return
      }
      this.guestMode = true
      this.loadPending()
      return
    }
    if (this.guestMode) {
      this.loadPending()
      return
    }
    var self = this
    api.pricing().then(function (body) {
      if (body.gem_fen) self.gemFen = body.gem_fen
      var tiers = body.member_tiers || []
      if (tiers.length) {
        var low = tiers.reduce(function (m, t) { return Math.min(m, t.amount_fen) }, tiers[0].amount_fen)
        self.setData({ memberFrom: view.yuanLabel(low) })
      }
    }, function () {})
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
    if (this.model) this.consumeUnlock()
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
      title: '搜索结果',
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
    this.setData({ phase: 'loading', title: '历史结果', loadingTitle: '' })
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
      view.splitRows(p)
      var kept = []
      var seenName = {}
      ;(p.freeRows || []).forEach(function (row) {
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
      p.freeRows = kept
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
    if (historical && model.programs.length && !model.programs.some(function (p) { return p.open })) {
      model.programs[0].open = true
    }
    markFresh(model, body)
    this.model = model
    var names = this.names || []
    this.setData({
      phase: model.empty ? 'empty' : 'ready',
      mode: model.single ? 'single' : 'batch',
      historical: historical,
      searchedText: stamp(body.searched_at),
      guest: !!body.guest,
      downloadCharge: !!body.download_charge,
      downloadsLeft: Number(body.downloads_left) || 0,
      title: '搜索结果',
      misses: model.misses,
      programTotal: model.programs.length + model.misses.length,
      hitPrograms: model.programs.length,
      listingTotal: body.guest ? (Number(body.platform_count) || model.listingTotal) : model.listingTotal,
      shownCounts: view.shownCounts(model.programs.map(function (p) { return p.group_counts })),
      emptyTitle: names.length === 1 ? view.book(names[0]) : (names.length ? '这 ' + names.length + ' 个节目' : '结果')
    })
    this.publish()
    this.fillThumbs()
    this.markSeen(model)
    this.consumeUnlock()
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
    var opened = (model.programs || []).some(function (program) { return program.unlocked })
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
  publish: function () {
    if (!this.model) return
    var programs = this.model.programs
    var single = this.model.single
    var first = programs[0] || null
    var locked = view.lockedPrograms(programs)
    var picked = view.selectedLocked(programs)
    var unlockedCount = programs.filter(function (p) { return p.unlocked }).length
    var patch = {
      visiblePrograms: programs,
      lockedCount: locked.length,
      unlockedCount: unlockedCount,
      unlockedSingle: !!(single && first && first.unlocked),
      bar: '',
      barSub: '',
      barMain: ''
    }
    if (single && first) {
      patch.freeRows = first.freeRows
      patch.lockRows = first.lockRows
      patch.freshRows = first.fresh || []
      if (first.unlocked) {
        patch.groups = [
          { t: '免费平台', n: first.freeRows.length, rows: first.freeRows },
          { t: '其他平台', n: first.lockRows.length, rows: first.lockRows }
        ].filter(function (g) { return g.n })
      }
    }
    if (this.guestMode || this.data.guest) {
      this.setData(patch)
      return
    }
    if (!this.data.historical || single) {
      if (single && first && !first.unlocked) {
        patch.bar = 'unlock'
        patch.barSub = '解锁看截图、链接、上架时间和报告'
        patch.barMain = '1 次会员查看 或 1 灵石'
      } else if (!single && picked.length) {
        patch.bar = 'unlock'
        patch.barSub = '已选 ' + picked.length + ' 个节目'
        patch.barMain = picked.length + ' 次会员查看 或 ' + picked.length + ' 灵石'
      } else if (!single && unlockedCount && !locked.length) {
        patch.bar = 'download'
      } else if (single && first && first.unlocked) {
        patch.bar = 'download'
      }
    }
    this.setData(patch)
  },
  fillThumbs: function () {
    var self = this
    var jobs = []
    this.model.programs.forEach(function (program) {
      program.listings.forEach(function (row) {
        if (view.shotSource(row) && !row.shot) jobs.push(row)
      })
    })
    var cursor = 0
    var timer = null
    function flush() {
      if (timer) return
      timer = setTimeout(function () { timer = null; self.publish() }, 120)
    }
    function next() {
      if (cursor >= jobs.length) return
      var row = jobs[cursor++]
      media.download(view.shotSource(row)).then(function (path) {
        if (path) {
          row.shot = path
          ;(programFresh(self, row.listing_id) || []).forEach(function (item) { item.shot = path })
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
      if (program.program_name === name && view.canUnlock(program)) program.selected = !program.selected
    })
    this.publish()
  },
  toggleOpen: function (e) {
    var name = e.currentTarget.dataset.name
    this.model.programs.forEach(function (program) {
      if (program.program_name === name) program.open = !program.open
    })
    this.publish()
  },
  unlockProgram: function (e) {
    var name = e.currentTarget.dataset.name
    if (!name || !this.model) return
    this.model.programs.forEach(function (program) {
      program.selected = program.program_name === name && view.canUnlock(program)
    })
    this.publish()
    this.openUnlock()
  },
  unlockAll: function () {
    this.model.programs.forEach(function (program) {
      if (!program.unlocked) program.selected = true
    })
    this.publish()
    this.openUnlock()
  },
  openTile: function (e) {
    if (Number(e.currentTarget.dataset.open)) this.openRow(e)
    else this.openLockRow(e)
  },
  openLockRow: function (e) {
    var id = e.currentTarget.dataset.id
    var delisted = false
    ;(this.model.programs || []).forEach(function (program) {
      program.listings.forEach(function (row) {
        if (row.listing_id === id && row.delisted) delisted = true
      })
    })
    if (delisted) return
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
    if (this.model.single && view.canUnlock(programs[0])) return [programs[0].program_name]
    return programs.filter(function (program) {
      return program.selected && view.canUnlock(program)
    }).map(function (program) { return program.program_name })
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
    var hint = names.length === 1
      ? '解锁后看全部 ' + ((counts[names[0]] || {}).platform_count || '') + ' 个平台的截图、链接、上架时间和报告下载'
      : '解锁 ' + names.length + ' 个节目，每个节目 1 次查看或 1 灵石'
    var patch = {
      sheet: 'unlock',
      sheetTitle: '确认解锁',
      sheetHint: hint,
      quoteItems: items,
      quoteNote: note,
      total: total,
      totalText: String(total),
      balance: quote.balance || 0,
      after: quote.after || 0,
      shortfall: shortfall,
      shortPrice: view.yuanLabel(shortfall * this.gemFen),
      need: need,
      memberOk: memberOk,
      memberActive: active,
      memberLeft: left,
      memberAfter: left - need
    }
    // 会员在期但次数不够：弹「次数用完」
    if (active && !memberOk) {
      patch.sheet = 'quota'
      patch.quota = {
        member: this.memberLine || '本期会员',
        what: names.length === 1 ? view.showTitle(first.program_title || names[0]) : names.length + ' 个节目'
      }
      this.loadMemberLine()
    }
    this.setData(patch)
    api.me().then(function (me) {
      self.setData({ frozen: !!(me && me.frozen) })
    }, function () {})
  },
  loadMemberLine: function () {
    var self = this
    api.member().then(function (state) {
      if (!state || !state.active) return
      var line = view.tierName(state.tier_title) + '会员 · ' + view.dateTime(state.expires_at).slice(0, 10) + ' 到期'
      self.memberLine = line
      self.setData({ 'quota.member': line })
    }, function () {})
  },
  closeSheet: function () {
    this.setData({ sheet: '' })
    this.quoteRequest = ''
  },
  noop: function () {},
  service: function () {
    wx.navigateTo({ url: '/pages/service/index' })
  },
  openMember: function () {
    this.setData({ sheet: '' })
    wx.navigateTo({ url: '/pages/member/index' })
  },
  buyGem: function () {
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
    var qty = self.data.shortfall || 1
    self.setData({ busy: true })
    buy.gems(qty).then(function (done) {
      self.setData({ busy: false })
      if (!done.arrived) {
        ui.tell('支付结果确认中，请稍后再试')
        return
      }
      self.confirmWith('beans')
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
    media.openDoc('/api/v3/searches/' + this.searchId + '/export', 'xlsx').then(function () {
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
    if (this.historical && this.searchId) this.loadHistory()
    else if (this.names && this.names.length) this.run(this.names)
    else this.loadPending()
  },
  back: function () { nav.back() },
  home: function () { nav.home() }
})
