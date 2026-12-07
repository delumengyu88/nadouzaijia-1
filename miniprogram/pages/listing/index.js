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
    shotState: 'empty',
    shotHint: '截图补充中',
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
    noteErr: '',
    phoneState: 'default',
    phoneTouched: false,
    intent: 'evidence',
    sourceRule: '同一平台 2 个起，第 2 条起每条',
    sourceOrder: false,
    evidenceOrder: false
  },
  shotMissing: function () {
    if (this.data.ready) return ''
    if (this.data.error) return 'missing'
    return 'wait'
  },
  onLoad: function (query) {
    this.setData(nav.layout())
    this.id = query.id || ''
    this.searchId = query.search_id || ''
    this.tierList = DEFAULT_TIERS
    var seeded = tierRows(this.tierList)
    var picked = seeded.filter(function (row) { return row.on })[0] || {}
    this.setData({ tiers: seeded, evidencePrice: picked.price || '¥999', intent: 'evidence' })
    if (query.match === 'fuzzy') this.setData({ fuzzy: true })
    if (!guard.loggedIn()) {
      this.setData({ ready: false, error: '登录后查看完整线索' })
      return
    }
    var self = this
    api.pricing().then(function (body) {
      if (body.evidence_tiers && body.evidence_tiers.length) self.tierList = body.evidence_tiers
      var low = self.tierList.reduce(function (m, t) { return Math.min(m, t.amount_fen) }, self.tierList[0].amount_fen)
      var patch = { evidenceLabel: view.yuanLabel(low) + ' 起' }
      if (body.source_unit_fen) patch.unitPrice = view.yuanLabel(body.source_unit_fen)
      if (body.source_bulk_fen) patch.bulkPrice = view.yuanLabel(body.source_bulk_fen)
      if (body.source_bulk_min) patch.bulkMin = body.source_bulk_min
      if (body.evidence_fail_fee_fen !== undefined) patch.failFee = view.yuanLabel(body.evidence_fail_fee_fen)
      var pickedId = (self.data.tiers.filter(function (row) { return row.on })[0] || {}).id
      var tiers = tierRows(self.tierList, pickedId)
      var on = tiers.filter(function (row) { return row.on })[0] || {}
      patch.tiers = tiers
      patch.evidencePrice = on.price || self.data.evidencePrice
      patch.sourceRule = '同一平台 2 个起，第 2 条起每条 ' + (patch.bulkPrice || self.data.bulkPrice)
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
    this.loadPhone()
  },
  loadPhone: function () {
    var self = this
    if (self.data.phoneTouched || !guard.loggedIn()) return
    api.me().then(function (me) {
      var masked = me && me.contact_phone_masked
      if (!masked || self.data.phoneTouched) return
      self.setData({ phone: masked, phoneState: 'maskedPrefill' })
    }, function () {})
  },
  onPhoneEdit: function () {
    this.setData({ phone: '', phoneState: 'editing', phoneTouched: true, phoneErr: '' })
  },
  onPhone: function (e) {
    this.setData({ phone: (e.detail && e.detail.value) || '', phoneState: 'editing', phoneTouched: true, phoneErr: '' })
  },
  onWechat: function (e) {
    this.setData({ wechat: e.detail.value, wechatErr: '' })
  },
  labels: function () {
    var row = this.row
    if (!row) return
    this.setData({
      sourceOrder: !!(row.source_order),
      evidenceOrder: !!(row.evidence_order),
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
        programPlain: row.program_title || row.program_name || '',
        platform: row.platform_name || '',
        kind: row.platform_type || row.group || '',
        online: !row.delisted,
        firstSeen: (row.first_seen_on || '').slice(0, 10),
        lastSeen: (row.last_seen_on || '').slice(0, 10),
        shot: '',
        shotState: row.image_url ? 'loading' : 'empty',
        shotHint: row.image_url ? '截图原图 · 点开可放大' : (pending ? '截图补充中' : '截图原图 · 点开可放大')
      })
      self.labels()
      self.prepareBuy()
      if (row.image_url) {
        media.download(row.image_url).then(function (path) {
          if (!path) self.setData({ shot: '', shotState: 'empty', shotHint: '截图补充中' })
          else self.setData({ shot: path, shotState: 'ready' })
        }, function () {
          self.setData({ shot: '', shotState: 'empty', shotHint: '截图补充中' })
        })
      }
    }, function (error) {
      self.setData({ ready: false, error: view.messageOf(error) })
    })
  },
  preview: function () {
    if (this.data.shotState !== 'ready' || !this.data.shot) return
    wx.previewImage({ urls: [this.data.shot] })
  },
  onShotError: function () {
    this.setData({ shot: '', shotState: 'empty', shotHint: '截图补充中' })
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
  prepareBuy: function () {
    var self = this
    this.findSiblings().then(function (siblings) {
      self.setData({ siblings: siblings })
      return self.quote()
    }).then(function () {}, function () {})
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
      self.setData({ intent: 'source', needContact: true, phoneErr: '', wechatErr: '', noteErr: '' })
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
      intent: 'evidence',
      tiers: tiers,
      evidencePrice: on.price || '¥999',
      needContact: true,
      phoneErr: '',
      wechatErr: '',
      noteErr: ''
    })
  },
  paySource: function () {
    var order = this.row && this.row.source_order
    if (order) {
      wx.navigateTo({ url: '/pages/order/index?no=' + order.order_no })
      return
    }
    this.setData({ intent: 'source' })
    this.confirm('source')
  },
  payEvidence: function () {
    var order = this.row && this.row.evidence_order
    if (order) {
      wx.navigateTo({ url: '/pages/order/index?no=' + order.order_no })
      return
    }
    this.setData({ intent: 'evidence' })
    this.confirm('evidence')
  },
  payCurrent: function () {
    if (this.data.intent === 'source') this.paySource()
    else this.payEvidence()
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
  confirm: function (kindArg) {
    var self = this
    if (!guard.ensure()) return
    if (self.data.busy) return
    if (!self.data.agreed) {
      ui.tell('请先阅读并同意协议')
      return
    }
    var kind = typeof kindArg === 'string' ? kindArg : (self.data.intent || 'evidence')
    var phone = self.data.phone || ''
    var masked = self.data.phoneState === 'maskedPrefill' && phone.indexOf('*') !== -1
    var fields
    if (masked) {
      if (String(self.data.wechat || '').trim().length > 64) {
        self.setData({ wechatErr: '微信号不能超过 64 字' })
        return
      }
      fields = { contact_phone: phone }
      if (String(self.data.wechat || '').trim()) fields.contact_wechat = String(self.data.wechat).trim()
    } else {
      var checked = contact.validate({ phone: phone, wechat: self.data.wechat, note: '' })
      if (!checked.ok) {
        self.setData({
          phoneErr: checked.phoneErr,
          wechatErr: checked.wechatErr,
          phoneState: checked.phoneErr ? 'error' : self.data.phoneState
        })
        return
      }
      fields = contact.payload(checked)
    }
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
  back: function () { nav.back() },
  home: function () { nav.home() }
})
