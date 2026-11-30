var api = require('../../api/v3')
var guard = require('../../utils/guard')
var media = require('../../utils/media')
var pay = require('../../utils/pay')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var contact = require('../../utils/contact')

function stamp(iso) {
  var matched = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/.exec(String(iso || ''))
  return matched ? matched[1] + ' ' + matched[2] : ''
}

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    title: '搜索结果',
    phase: 'loading',
    mode: 'single',
    historical: false,
    filter: 'all',
    visible: [],
    visiblePrograms: [],
    misses: [],
    missText: '',
    listingTotal: 0,
    exactListings: 0,
    fuzzyListings: 0,
    lockedCount: 0,
    queryLabel: '',
    searchedText: '',
    updatedText: '',
    emptyTitle: '',
    programTotal: 0,
    hitPrograms: 0,
    unlockedSingle: false,
    showFilters: false,
    sheetTitle: '',
    totalBeans: 0,
    bar: '',
    barSub: '',
    showDiscount: false,
    sourceCount: 0,
    sheet: '',
    sheetHint: '',
    quoteItems: [],
    quoteNote: '',
    totalText: '',
    balance: 0,
    after: 0,
    shortfall: 0,
    unit: 'beans',
    busy: false,
    error: '',
    needContact: false,
    phone: '',
    wechat: '',
    note: '',
    phoneErr: '',
    wechatErr: '',
    noteErr: ''
  },
  onLoad: function (query) {
    this.setData(nav.layout())
    this.discountMin = 2
    this.names = []
    this.searchId = query.id || ''
    this.historical = query.history === '1'
    this.quoteRequest = ''
    if (!guard.ensure()) return
    var self = this
    api.pricing().then(function (body) {
      self.discountMin = body.source_discount_min_programs || 2
      self.sourceChannel = body.source_channel || 'jsapi'
    }, function () {})
    api.home().then(function (body) {
      var day = view.monthDay(body.data_updated_to)
      if (day) self.setData({ updatedText: '数据更新至 ' + day })
    }, function () {})
    if (this.searchId && this.historical) this.loadHistory()
    else this.loadPending()
  },
  onShow: function () {
    if (!guard.ensure()) return
    var hint = ''
    try { hint = wx.getStorageSync('nadou.payHint') || '' } catch (err) { hint = '' }
    if (hint) {
      try { wx.removeStorageSync('nadou.payHint') } catch (err) {}
      ui.tell(hint)
    }
  },
  loadPending: function () {
    var names = []
    try { names = wx.getStorageSync('nadou.pendingNames') || [] } catch (err) { names = [] }
    try { wx.removeStorageSync('nadou.pendingNames') } catch (err) {}
    if (!names.length) {
      this.setData({ phase: 'error', error: '没有要检索的节目' })
      return
    }
    this.names = names
    this.run(names)
  },
  run: function (names) {
    var self = this
    this.names = names
    this.setData({
      phase: 'loading',
      title: '搜索结果',
      queryLabel: names.length === 1 ? names[0] : (names.length + ' 个节目'),
      loadingTitle: names.length === 1 ? view.book(names[0]) : (names.length + ' 个节目')
    })
    api.search(names).then(function (body) {
      self.searchId = body.search_id || ''
      self.historical = false
      self.show(body, false)
    }, function (error) {
      self.setData({ phase: 'error', error: view.messageOf(error) })
    })
  },
  loadHistory: function () {
    var self = this
    this.setData({ phase: 'loading', title: '历史结果' })
    api.searchDetail(this.searchId).then(function (body) {
      self.searchId = body.search_id || self.searchId
      self.names = []
      ;((body.results) || []).forEach(function (result) {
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
    api.searchDetail(this.searchId).then(function (body) {
      self.show(body, self.historical)
    }, ui.fail)
  },
  show: function (body, historical) {
    this.model = view.presentSearch(body, { historical: historical, searchId: this.searchId })
    this.model.searchId = this.searchId
    this.setData({
      phase: this.model.empty ? 'empty' : 'ready',
      mode: this.model.single ? 'single' : 'batch',
      historical: historical,
      searchedText: stamp(body.searched_at),
      title: historical ? '历史结果' : '搜索结果',
      misses: this.model.misses,
      missText: this.model.misses.join('、'),
      programTotal: this.model.programs.length + this.model.misses.length,
      hitPrograms: this.model.programs.length,
      unlockedSingle: !!(this.model.single && this.model.programs[0] && this.model.programs[0].unlocked),
      showFilters: !!(this.model.single && !historical && this.model.programs[0] && !this.model.programs[0].unlocked),
      updatedText: view.monthDay(body.data_updated_to) ? ('数据更新至 ' + view.monthDay(body.data_updated_to)) : this.data.updatedText,
      listingTotal: this.model.listingTotal,
      exactListings: this.model.exactListings,
      fuzzyListings: this.model.fuzzyListings,
      lockedCount: this.model.lockedCount,
      queryLabel: (this.names || []).length === 1 ? this.names[0] : ((this.names || []).slice(0, 2).join('、') || '检索结果'),
      emptyTitle: (this.names || []).length === 1 ? view.book(this.names[0]) : ((this.names || []).join('、') || ''),
      loadingTitle: (this.names || []).length === 1 ? view.book(this.names[0]) : (((this.names || []).length || 0) + ' 个节目')
    })
    this.publish()
    this.fillThumbs()
  },
  publish: function () {
    if (!this.model) return
    var programs = this.model.programs
    if (this.data.historical) {
      this.setData({
        visiblePrograms: programs,
        bar: 'download',
        lockedCount: view.lockedPrograms(programs).length
      })
      return
    }
    var filter = this.data.filter
    var batch = !this.model.single
    var visiblePrograms = batch ? programs : view.applyFilter({ programs: programs }, filter)
    var visible = []
    visiblePrograms.forEach(function (program) {
      program.listings.forEach(function (row) { visible.push(row) })
    })
    var lockedSelected = view.selectedLocked(programs)
    var sources = view.selectedSources(programs)
    var bar = ''
    var barSub = ''
    if (sources.length) {
      bar = 'source'
    } else if (this.model.single && programs[0] && !programs[0].unlocked) {
      bar = 'unlock'
      barSub = '解锁后可看全部 ' + programs[0].platform_count + ' 个平台详情'
    } else if (lockedSelected.length) {
      bar = 'unlock'
      barSub = '已选 ' + lockedSelected.length + ' 个节目'
    }
    this.setData({
      visible: visible,
      visiblePrograms: visiblePrograms,
      bar: bar,
      barSub: barSub,
      sourceCount: sources.length,
      showDiscount: view.samePlatformDiscount(sources, this.discountMin),
      lockedCount: view.lockedPrograms(programs).length
    })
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
    function next() {
      if (cursor >= jobs.length) return
      var row = jobs[cursor++]
      media.download(view.shotSource(row)).then(function (path) {
        if (path) {
          row.shot = path
          self.publish()
        }
        next()
      })
    }
    next()
    next()
    next()
  },
  setFilter: function (e) {
    this.setData({ filter: e.currentTarget.dataset.filter })
    this.publish()
  },
  toggleProgram: function (e) {
    var name = e.currentTarget.dataset.name
    this.model.programs.forEach(function (program) {
      program.listings.forEach(function (row) { row.selected = false })
      if (program.program_name === name && !program.unlocked) program.selected = !program.selected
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
  toggleSource: function (e) {
    var id = e.currentTarget.dataset.id
    this.model.programs.forEach(function (program) {
      program.selected = false
      program.listings.forEach(function (row) {
        if (row.listing_id === id) row.selected = !row.selected
      })
    })
    this.publish()
  },
  unlockProgram: function (e) {
    var name = e.currentTarget.dataset.name
    if (!name || !this.model || this.data.historical) return
    this.model.programs.forEach(function (program) {
      program.listings.forEach(function (row) { row.selected = false })
      program.selected = program.program_name === name && !program.unlocked
    })
    this.publish()
    this.openUnlock()
  },
  unlockAll: function () {
    this.model.programs.forEach(function (program) {
      program.listings.forEach(function (row) { row.selected = false })
      if (!program.unlocked) program.selected = true
    })
    this.publish()
    this.openUnlock()
  },
  previewShot: function (e) {
    var shot = e.currentTarget.dataset.shot
    if (!shot) return
    wx.previewImage({ urls: [shot], current: shot })
  },
  openRow: function (e) {
    if (!e.currentTarget.dataset.open && e.currentTarget.dataset.open !== true && this.data.mode === 'single') {
      var row = null
      this.data.visible.forEach(function (item) {
        if (item.listing_id === e.currentTarget.dataset.id) row = item
      })
      if (!row || !row.unlocked) return
    }
    if (String(e.currentTarget.dataset.open) === 'false') return
    var id = e.currentTarget.dataset.id
    if (!id) return
    var unlocked = false
    this.model.programs.forEach(function (program) {
      program.listings.forEach(function (row) {
        if (row.listing_id === id) unlocked = row.unlocked
      })
    })
    if (!unlocked) return
    var match = e.currentTarget.dataset.match || ''
    wx.navigateTo({ url: '/pages/listing/index?id=' + id + '&search_id=' + this.searchId + (match ? '&match=' + match : '') })
  },
  targetNames: function () {
    if (this.model.single && this.model.programs[0] && !this.model.programs[0].unlocked && this.data.bar === 'unlock') {
      var picked = view.selectedLocked(this.model.programs)
      if (!picked.length) return [this.model.programs[0].program_name]
    }
    return view.selectedLocked(this.model.programs).map(function (program) { return program.program_name })
  },
  openUnlock: function () {
    var self = this
    var names = this.targetNames()
    if (!names.length) {
      ui.tell('请选择节目')
      return
    }
    if (!this.searchId) {
      ui.tell('请从本次检索结果里解锁')
      return
    }
    this.quoteRequest = api.requestId()
    this.pendingNames = names
    ui.loading(true)
    api.unlockQuote(names, this.searchId).then(function (quote) {
      ui.loading(false)
      self.renderQuote('unlock', quote, names)
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  openSource: function () {
    var self = this
    var rows = view.selectedSources(this.model.programs)
    var ids = rows.map(function (row) { return row.listing_id })
    if (!ids.length) return
    // TODO(api): 已完成的来源单后端仍可能再次扣豆。这里先用详情里的 source_order 跳过。
    ui.loading(true)
    Promise.all(ids.map(function (id) {
      return api.listing(id).then(function (row) {
        return row && row.source_order ? '' : id
      }, function () { return id })
    })).then(function (list) {
      var kept = list.filter(Boolean)
      var skipped = ids.length - kept.length
      if (!kept.length) {
        ui.loading(false)
        ui.tell('这些平台已有来源订单')
        return null
      }
      self.pendingIds = kept
      self.quoteRequest = api.requestId()
      self.skippedSource = skipped
      return api.sourceQuote(kept)
    }).then(function (quote) {
      if (!quote) return
      if (contact.quoteBoughtAll(quote)) {
        ui.loading(false)
        ui.tell('这些平台已有来源订单')
        return
      }
      ui.loading(false)
      self.renderQuote('source', quote, self.pendingIds)
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  renderQuote: function (kind, quote, keys) {
    var beans = (quote.unit || 'beans') === 'beans' || quote.balance !== undefined
    var counts = {}
    ;(this.model.programs || []).forEach(function (program) {
      counts[program.program_name] = program.platform_count
    })
    var platforms = {}
    ;(quote.items || []).forEach(function (item) {
      if (item.platform_name) platforms[item.platform_name] = true
    })
    var titles = {}
    ;(this.model && this.model.programs || []).forEach(function (program) {
      ;(program.listings || []).forEach(function (row) {
        if (row.listing_id) titles[row.listing_id] = program.program_title || program.program_name || ''
      })
    })
    var items = (quote.items || []).map(function (item, index) {
      var amount = beans ? (item.beans || item.price) : item.price
      var sub = item.platform_name || ''
      if (!sub && counts[item.program_name]) sub = '命中 ' + counts[item.program_name] + ' 个平台'
      return {
        key: item.listing_id || item.program_name || String(index),
        name: view.showTitle(titles[item.listing_id] || item.program_title || item.program_name),
        sub: sub,
        tag: item.discounted ? '五折' : '',
        listText: item.discounted && item.list_price ? (item.list_price + ' 豆') : '',
        priceText: beans ? (amount + ' 豆') : view.yuanLabel(amount)
      }
    })
    var note = ''
    var hint = ''
    var title = kind === 'unlock' ? '确认解锁' : '获取视频提供方来源'
    if (kind === 'unlock') {
      hint = keys.length === 1
        ? '解锁整个节目，看它全部命中平台的详情'
        : ('解锁 ' + keys.length + ' 个节目，按节目累加，没有折扣')
      note = '仅对本次检索有效。再次检索会重新报价，有新的平台数据时需要再次解锁。'
      if ((quote.already_unlocked || []).length) note += ' 本次已解锁、不再扣豆：' + quote.already_unlocked.join('、')
    } else if (quote.discount_applied) {
      hint = '同一平台 2 个节目起五折'
      note = '未查到来源不退豆。'
    } else if (Object.keys(platforms).length >= 2) {
      hint = '本单含 2 个及以上平台，全部按原价计'
      note = '未查到来源不退豆。'
    } else {
      hint = '按“节目 × 平台”计费'
      note = '未查到来源不退豆。'
    }
    if (this.skippedSource) note += ' 已有来源订单的 ' + this.skippedSource + ' 条已跳过。'
    this.expected = quote.total
    this.setData({
      sheet: kind,
      sheetTitle: title,
      sheetHint: hint,
      quoteItems: items,
      quoteNote: note,
      totalBeans: quote.total,
      totalText: beans ? (quote.total + ' 豆') : view.yuanLabel(quote.total),
      balance: quote.balance || 0,
      after: quote.after || 0,
      shortfall: quote.shortfall || 0,
      unit: beans ? 'beans' : 'rmb',
      needContact: kind === 'source' && !quote.shortfall,
      phoneErr: '',
      wechatErr: '',
      noteErr: ''
    })
  },
  closeSheet: function () {
    this.setData({ sheet: '' })
    this.quoteRequest = ''
  },
  noop: function () {},
  recharge: function () {
    wx.navigateTo({ url: '/pages/recharge/index' })
  },
  onContact: function (e) {
    var key = e.currentTarget.dataset.key
    var patch = {}
    patch[key] = e.detail.value
    patch[key + 'Err'] = ''
    this.setData(patch)
  },
  confirm: function () {
    var self = this
    if (self.data.busy) return
    var fields = null
    if (self.data.needContact) {
      var checked = contact.validate(self.data)
      if (!checked.ok) {
        self.setData({ phoneErr: checked.phoneErr, wechatErr: checked.wechatErr, noteErr: checked.noteErr })
        return
      }
      fields = contact.payload(checked)
    }
    if (!self.quoteRequest) self.quoteRequest = api.requestId()
    var kind = self.data.sheet
    var rid = self.quoteRequest
    self.setData({ busy: true })
    var job = kind === 'source'
      ? pay.codeFor(self.data.unit === 'beans' ? '' : (self.sourceChannel || 'jsapi')).then(function (code) {
        return api.sourceOrder(self.pendingIds, rid, self.expected, code, fields)
      }).then(function (created) {
        if (contact.orderBoughtAll(created)) return created
        contact.keepSupport(created && created.support)
        return pay.checkout(created)
      })
      : api.unlock(self.pendingNames, self.searchId, rid, self.expected)
    job.then(function (result) {
      self.setData({ busy: false, sheet: '' })
      if (kind === 'source') {
        if (contact.orderBoughtAll(result)) {
          ui.tell('这些平台已有来源订单')
          return
        }
        var order = (result && result.order) || {}
        wx.navigateTo({ url: '/pages/done/index?no=' + (order.order_no || '') + '&kind=source' })
        return
      }
      ui.tell('已扣 ' + (result.beans || 0) + ' 豆，余额 ' + (result.balance || 0))
      self.model.programs.forEach(function (program) { program.selected = false })
      self.reload()
    }, function (error) {
      self.setData({ busy: false })
      var inline = contact.fieldErrors(error && error.code)
      if (inline) {
        self.setData(inline)
        return
      }
      if (error.code === 'quote_changed') self.quoteRequest = ''
      ui.fail(error)
    })
  },
  download: function () {
    if (!this.searchId) return
    ui.loading(true)
    media.openDoc('/api/v3/searches/' + this.searchId + '/export', 'xlsx').then(function () {
      ui.loading(false)
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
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
  back: function () { nav.back() }
})
