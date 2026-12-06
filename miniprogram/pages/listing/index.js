var api = require('../../api/v3')
var guard = require('../../utils/guard')
var media = require('../../utils/media')
var nav = require('../../utils/nav')
var pay = require('../../utils/pay')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var contact = require('../../utils/contact')

// 3.9：获取来源第 1 条 ¥199，第 2 条起每条 ¥99.5；委托取证四档；都只能微信支付。
var DEFAULT_TIERS = [
  { id: 'w1', title: '一周内交付', hours: 168, amount_fen: 49900, default: false },
  { id: 'h48', title: '48 小时内交付', hours: 48, amount_fen: 99900, default: true },
  { id: 'h24', title: '24 小时内交付', hours: 24, amount_fen: 149900, default: false },
  { id: 'h12', title: '12 小时内交付', hours: 12, amount_fen: 199900, default: false }
]

function tierRows(list, pick) {
  var on = pick
  if (!on) list.forEach(function (t) { if (t.default) on = t.id })
  if (!on && list[0]) on = list[0].id
  return list.map(function (t) {
    return { id: t.id, name: t.title, price: view.yuanLabel(t.amount_fen), fen: t.amount_fen, on: t.id === on }
  })
}

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    ready: false,
    error: '',
    program: '',
    platform: '',
    firstSeen: '',
    lastSeen: '',
    fuzzy: false,
    shot: '',
    shotLoading: false,
    shotHint: '截图原图 · 点开可放大',
    sourceLabel: '¥199 获取',
    evidenceLabel: '¥499 起',
    unitPrice: '¥199',
    bulkPrice: '¥99.5',
    bulkMin: 2,
    failFee: '¥200',
    tiers: [],
    siblings: [],
    lineCount: 1,
    sheet: '',
    agreed: false,
    evidencePrice: '',
    totalText: '',
    busy: false,
    needContact: false,
    phone: '',
    wechat: '',
    phoneErr: '',
    wechatErr: '',
    noteErr: ''
  },
  onLoad: function (query) {
    this.setData(nav.layout())
    this.id = query.id || ''
    this.searchId = query.search_id || ''
    this.tierList = DEFAULT_TIERS
    if (query.match === 'fuzzy') this.setData({ fuzzy: true })
    if (!guard.ensure()) return
    var self = this
    api.pricing().then(function (body) {
      if (body.evidence_tiers && body.evidence_tiers.length) self.tierList = body.evidence_tiers
      var low = self.tierList.reduce(function (m, t) { return Math.min(m, t.amount_fen) }, self.tierList[0].amount_fen)
      var patch = { evidenceLabel: view.yuanLabel(low) + ' 起' }
      if (body.source_unit_fen) patch.unitPrice = view.yuanLabel(body.source_unit_fen)
      if (body.source_bulk_fen) patch.bulkPrice = view.yuanLabel(body.source_bulk_fen)
      if (body.source_bulk_min) patch.bulkMin = body.source_bulk_min
      if (body.evidence_fail_fee_fen !== undefined) patch.failFee = view.yuanLabel(body.evidence_fail_fee_fen)
      self.setData(patch)
      self.labels()
    }, function () {})
    this.load()
  },
  onShow: function () {
    var hint = ''
    try { hint = wx.getStorageSync('nadou.payHint') || '' } catch (err) { hint = '' }
    if (hint) {
      try { wx.removeStorageSync('nadou.payHint') } catch (err) {}
      ui.tell(hint)
    }
  },
  labels: function () {
    var row = this.row
    if (!row) return
    this.setData({
      sourceLabel: row.source_order ? '查看订单' : this.data.unitPrice + ' 获取',
      evidenceLabel: row.evidence_order ? '查看进度' : (this.data.evidenceLabel.indexOf('起') > 0 ? this.data.evidenceLabel : '¥499 起')
    })
  },
  load: function () {
    var self = this
    api.listing(this.id).then(function (row) {
      var pending = row.frame_status === 'frame_pending' || !row.image_url
      self.row = row
      self.setData({
        ready: true,
        error: '',
        program: view.showTitle(row.program_title || row.program_name || ''),
        platform: row.platform_name || '',
        firstSeen: (row.first_seen_on || '').slice(0, 10),
        lastSeen: (row.last_seen_on || '').slice(0, 10),
        shotLoading: !!row.image_url,
        shotHint: pending ? '截图补充中' : '截图原图 · 点开可放大'
      })
      self.labels()
      if (row.image_url) {
        media.download(row.image_url).then(function (path) {
          self.setData({ shot: path || '', shotLoading: false })
        }, function () { self.setData({ shotLoading: false }) })
      }
    }, function (error) {
      self.setData({ ready: false, error: view.messageOf(error) })
    })
  },
  preview: function () {
    if (!this.data.shot) return
    wx.previewImage({ urls: [this.data.shot] })
  },
  // 同一次检索里、同一平台、已解锁的其他节目，可以一起买来源（第 2 条起每条 ¥99.5）
  findSiblings: function () {
    var self = this
    if (!this.searchId || !this.row) return Promise.resolve([])
    var platform = this.row.platform_name
    return api.searchDetail(this.searchId).then(function (body) {
      var out = []
      ;(body.results || []).forEach(function (result) {
        ;(result.programs || []).forEach(function (program) {
          if (program.match === 'fuzzy') return
          ;(program.listings || []).forEach(function (row) {
            if (!row.unlocked || row.listing_id === self.id || row.platform_name !== platform) return
            if (out.some(function (x) { return x.listing_id === row.listing_id })) return
            out.push({ listing_id: row.listing_id, title: view.showTitle(program.program_title || program.program_name), on: false })
          })
        })
      })
      return out
    }, function () { return [] })
  },
  quote: function () {
    var self = this
    var ids = [this.id].concat(this.data.siblings.filter(function (x) { return x.on }).map(function (x) { return x.listing_id }))
    return api.sourceQuote(ids).then(function (quote) {
      var lines = (quote.items || []).filter(function (it) { return !it.already_purchased })
      self.pendingIds = lines.map(function (it) { return it.listing_id })
      self.expected = quote.total
      self.quoteRequest = api.requestId()
      self.setData({ totalText: view.yuanLabel(quote.total), lineCount: lines.length })
      return quote
    })
  },
  onSource: function () {
    var order = this.row && this.row.source_order
    if (order) {
      wx.navigateTo({ url: '/pages/order/index?no=' + order.order_no })
      return
    }
    var self = this
    ui.loading(true)
    this.findSiblings().then(function (siblings) {
      self.setData({ siblings: siblings })
      return self.quote()
    }).then(function (quote) {
      ui.loading(false)
      if (contact.quoteBoughtAll(quote)) {
        ui.tell('这个平台已有来源订单')
        return
      }
      self.setData({ sheet: 'source', needContact: true, phoneErr: '', wechatErr: '', noteErr: '' })
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  pickSibling: function (e) {
    var id = e.currentTarget.dataset.id
    var self = this
    var list = this.data.siblings.map(function (x) {
      return Object.assign({}, x, { on: x.listing_id === id ? !x.on : x.on })
    })
    this.setData({ siblings: list })
    this.quote().then(function () {}, function (error) { ui.fail(error); self.setData({ siblings: self.data.siblings }) })
  },
  onEvidence: function () {
    var order = this.row && this.row.evidence_order
    if (order) {
      wx.navigateTo({ url: '/pages/order/index?no=' + order.order_no })
      return
    }
    this.quoteRequest = api.requestId()
    var tiers = tierRows(this.tierList)
    var on = tiers.filter(function (t) { return t.on })[0] || {}
    this.setData({
      sheet: 'evidence',
      tiers: tiers,
      evidencePrice: on.price || '',
      needContact: true,
      phoneErr: '',
      wechatErr: '',
      noteErr: ''
    })
  },
  pickTier: function (e) {
    var tiers = tierRows(this.tierList, e.currentTarget.dataset.id)
    var on = tiers.filter(function (t) { return t.on })[0] || {}
    this.quoteRequest = api.requestId()
    this.setData({ tiers: tiers, evidencePrice: on.price || '' })
  },
  closeSheet: function () { this.setData({ sheet: '' }) },
  noop: function () {},
  onContact: function (e) {
    var key = e.currentTarget.dataset.key
    var patch = {}
    patch[key] = e.detail.value
    patch[key + 'Err'] = ''
    this.setData(patch)
  },
  toggleAgree: function () {
    this.setData({ agreed: !this.data.agreed })
  },
  openDoc: function (e) {
    wx.navigateTo({ url: '/pages/legal-doc/index?id=' + e.currentTarget.dataset.id })
  },
  confirm: function () {
    var self = this
    if (self.data.busy) return
    if (!self.data.agreed) {
      ui.tell('请先阅读并同意协议')
      return
    }
    var kind = self.data.sheet
    var checked = contact.validate({ phone: self.data.phone, wechat: self.data.wechat, note: '' })
    if (!checked.ok) {
      self.setData({ phoneErr: checked.phoneErr, wechatErr: checked.wechatErr })
      return
    }
    var fields = contact.payload(checked)
    var rid = self.quoteRequest || api.requestId()
    self.setData({ busy: true })
    var job
    if (kind === 'evidence') {
      var tier = self.data.tiers.filter(function (t) { return t.on })[0] || {}
      job = api.evidenceOrder(self.id, tier.id, rid, '', pay.clientOs(), fields)
    } else {
      job = api.sourceOrder(self.pendingIds || [self.id], rid, self.expected, '', fields)
    }
    job.then(function (created) {
      if (contact.orderBoughtAll(created)) return created
      contact.keepSupport(created && created.support)
      return pay.checkout(created)
    }).then(function (result) {
      self.setData({ busy: false, sheet: '' })
      if (contact.orderBoughtAll(result)) {
        ui.tell('这个平台已有来源订单')
        return
      }
      var order = (result && result.order) || {}
      wx.navigateTo({ url: '/pages/done/index?no=' + (order.order_no || '') + '&kind=' + (kind === 'evidence' ? 'evidence' : 'source') })
    }, function (error) {
      self.setData({ busy: false })
      var inline = contact.fieldErrors(error && error.code)
      if (inline) {
        self.setData(inline)
        return
      }
      ui.fail(error)
    })
  },
  back: function () { nav.back() }
})
