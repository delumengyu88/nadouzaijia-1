var api = require('../../api/v3')
var guard = require('../../utils/guard')
var media = require('../../utils/media')
var nav = require('../../utils/nav')
var pay = require('../../utils/pay')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var contact = require('../../utils/contact')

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
    matchText: '',
    shot: '',
    shotHint: '截图原图 · 点开可放大',
    sourceLabel: '获取',
    evidenceLabel: '取证',
    sheet: '',
    sheetNote: '',
    evidencePrice: '',
    total: 0,
    balance: 0,
    shortfall: 0,
    busy: false,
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
    this.id = query.id || ''
    if (query.match === 'fuzzy') this.setData({ matchText: '模糊匹配' })
    if (query.match === 'exact') this.setData({ matchText: '精准匹配' })
    this.evidenceChannel = 'jsapi'
    this.refundDays = 30
    this.evidenceFen = 50000
    if (!guard.ensure()) return
    var self = this
    api.pricing().then(function (body) {
      self.channels = body
      self.evidenceChannel = pay.channelFor(body, 'evidence')
      self.sourceChannel = body.source_channel || 'jsapi'
      self.refundDays = body.evidence_refund_days || 30
      self.evidenceFen = body.evidence_fen || 50000
      self.setData({ evidencePrice: view.yuanLabel(self.evidenceFen) })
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
  load: function () {
    var self = this
    api.listing(this.id).then(function (row) {
      var pending = row.frame_status === 'frame_pending' || !row.image_url
      self.row = row
      self.setData({
        ready: true,
        error: '',
        program: row.program_name || '',
        platform: row.platform_name || '',
        firstSeen: (row.first_seen_on || '').slice(0, 10),
        lastSeen: (row.last_seen_on || '').slice(0, 10),
        shotHint: pending ? '暂无截图' : '截图原图 · 点开可放大',
        sourceLabel: row.source_order ? '查看订单' : '获取',
        evidenceLabel: row.evidence_order ? '查看进度' : '取证'
      })
      if (row.image_url) {
        media.download(row.image_url).then(function (path) {
          if (path) self.setData({ shot: path })
        })
      }
    }, function (error) {
      self.setData({ ready: false, error: view.messageOf(error) })
    })
  },
  preview: function () {
    if (!this.data.shot) return
    wx.previewImage({ urls: [this.data.shot] })
  },
  onSource: function () {
    var order = this.row && this.row.source_order
    if (order) {
      wx.navigateTo({ url: '/pages/order/index?no=' + order.order_no })
      return
    }
    var self = this
    ui.loading(true)
    api.sourceQuote([this.id]).then(function (quote) {
      ui.loading(false)
      if (contact.quoteBoughtAll(quote)) {
        ui.tell('这些平台已有来源订单')
        return
      }
      self.expected = quote.total
      self.quoteUnit = quote.unit || 'beans'
      self.quoteRequest = api.requestId()
      self.setData({
        sheet: 'source',
        total: quote.total,
        balance: quote.balance || 0,
        shortfall: quote.shortfall || 0,
        sheetNote: '本条 ' + (quote.items && quote.items[0] ? quote.items[0].price : quote.total) + ' 豆。未查到来源不退豆。',
        needContact: !quote.shortfall,
        phoneErr: '',
        wechatErr: '',
        noteErr: ''
      })
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  onEvidence: function () {
    var order = this.row && this.row.evidence_order
    if (order) {
      wx.navigateTo({ url: '/pages/order/index?no=' + order.order_no })
      return
    }
    this.quoteRequest = api.requestId()
    this.setData({
      sheet: 'evidence',
      evidencePrice: view.yuanLabel(this.evidenceFen),
      sheetNote: '使用微信支付，不扣豆。未在约 ' + this.refundDays + ' 天内交付，费用原路退回。',
      needContact: true,
      phoneErr: '',
      wechatErr: '',
      noteErr: ''
    })
  },
  closeSheet: function () { this.setData({ sheet: '' }) },
  noop: function () {},
  recharge: function () { wx.navigateTo({ url: '/pages/recharge/index' }) },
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
    var kind = self.data.sheet
    var fields = null
    if (self.data.needContact) {
      var checked = contact.validate(self.data)
      if (!checked.ok) {
        self.setData({ phoneErr: checked.phoneErr, wechatErr: checked.wechatErr, noteErr: checked.noteErr })
        return
      }
      fields = contact.payload(checked)
    }
    var rid = self.quoteRequest || api.requestId()
    self.setData({ busy: true })
    var job
    if (kind === 'evidence') {
      job = pay.codeFor(pay.channelFor(self.channels, 'evidence')).then(function (code) {
        return api.evidenceOrder(self.id, rid, code, pay.clientOs(), fields)
      }).then(function (created) {
        if (contact.orderBoughtAll(created)) return created
        contact.keepSupport(created && created.support)
        return pay.checkout(created)
      })
    } else {
      job = pay.codeFor(self.quoteUnit === 'beans' ? '' : (self.sourceChannel || 'jsapi')).then(function (code) {
        return api.sourceOrder([self.id], rid, self.expected, code, fields)
      }).then(function (created) {
        if (contact.orderBoughtAll(created)) return created
        contact.keepSupport(created && created.support)
        return pay.checkout(created)
      })
    }
    job.then(function (result) {
      self.setData({ busy: false, sheet: '' })
      if (contact.orderBoughtAll(result)) {
        ui.tell('这些平台已有来源订单')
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
