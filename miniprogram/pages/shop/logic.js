var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var buy = require('../../utils/buy')

function yuan(fen) {
  return view.yuanLabel(fen)
}

var SOURCE_NEXT = '同平台第 2 条起半价'

function sourcePriceLine(fen) {
  return '单条 ' + yuan(fen)
}

function evidencePriceLines(tiers) {
  var week = null
  var rush = null
  var list = tiers || []
  var i
  for (i = 0; i < list.length; i++) {
    var row = list[i] || {}
    var id = row.id || ''
    var title = row.title || ''
    if (!week && (id === 'w1' || title.indexOf('一周') !== -1)) week = row
    else if (!rush && (id === 'h48' || title.indexOf('48') !== -1)) rush = row
  }
  if (!week && list.length) week = list[0]
  if (!rush && list.length > 1 && list[1] !== week) rush = list[1]
  var lines = []
  if (week && week.amount_fen !== undefined && week.amount_fen !== null) lines.push('一周内交付 ' + yuan(week.amount_fen))
  if (rush && rush.amount_fen !== undefined && rush.amount_fen !== null) lines.push('48 小时加急 ' + yuan(rush.amount_fen))
  return lines
}

function evidenceRefundLine(fen) {
  return '因平台下架无法取证扣 ' + yuan(fen) + ' 退余款，超时按档退差价'
}

function packView(row) {
  return {
    id: row.id,
    title: row.title || row.id,
    beans: Number(row.beans) || 0,
    price: yuan(Number(row.amount_fen) || 0)
  }
}

function create(tab) {
  return {
    data: {
      statusBarHeight: 20,
      navHeight: 64,
      tab: !!tab,
      guest: false,
      frozen: false,
      paying: false,
      qty: 1,
      maxQty: 99,
      gemPrice: '¥29',
      totalText: '¥29',
      hint: '',
      packages: [],
      progress: '',
      sourceFirst: sourcePriceLine(19900),
      sourceNext: SOURCE_NEXT,
      evidenceLines: evidencePriceLines([
        { id: 'w1', amount_fen: 49900 },
        { id: 'h48', amount_fen: 99900 }
      ]),
      evidenceRefund: evidenceRefundLine(20000)
    },
    onLoad: function () {
      this.gemFen = 2900
      this.setData(nav.layout())
    },
    onShow: function () {
      if (tab) {
        nav.syncTab(this, 2)
        this.paintDot()
      }
      this.load()
    },
    onPullDownRefresh: function () {
      this.load().then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
    },
    paintDot: function () {
      var self = this
      if (!guard.loggedIn()) { nav.setDot(self, false); return }
      api.unlockedBadge().then(function (body) {
        nav.setDot(self, body && body.has_new)
      }, function () {})
    },
    load: function () {
      var self = this
      var guest = !guard.loggedIn()
      this.setData({ guest: guest })
      var packs = api.packages().then(function (body) {
        if (body.gem_fen) self.gemFen = body.gem_fen
        var rows = (body.packages || []).filter(function (row) { return row.id && row.id !== 'gem' })
        self.setData({
          gemPrice: yuan(self.gemFen),
          maxQty: body.gem_max_qty || 99,
          packages: rows.map(packView)
        })
        self.price()
      }, ui.fail)
      var summary = guest ? Promise.resolve() : api.orderSummary().then(function (sum) {
        var pending = Number(sum && sum.pending) || 0
        var accepted = Number(sum && sum.accepted) || 0
        var open = pending + accepted
        self.setData({
          progress: open ? ('进行中 ' + open + ' 单：待接单 ' + pending + ' · 已接单 ' + accepted) : ''
        })
      }, function () {})
      var pricing = api.pricing().then(function (p) {
        if (!p) return
        var patch = { sourceNext: SOURCE_NEXT }
        if (p.source_unit_fen) patch.sourceFirst = sourcePriceLine(p.source_unit_fen)
        if (p.evidence_tiers && p.evidence_tiers.length) patch.evidenceLines = evidencePriceLines(p.evidence_tiers)
        if (p.evidence_fail_fee_fen !== undefined && p.evidence_fail_fee_fen !== null) {
          patch.evidenceRefund = evidenceRefundLine(p.evidence_fail_fee_fen)
        }
        self.setData(patch)
      }, function () {})
      if (guest) return Promise.all([packs, pricing])
      var balance = api.me().then(function (me) {
        self.setData({ frozen: !!(me && me.frozen) })
      }, function () {})
      return Promise.all([packs, summary, pricing, balance])
    },
    price: function () {
      var qty = this.data.qty
      this.setData({
        totalText: yuan(qty * this.gemFen),
        hint: qty >= 7 ? '买 10 颗选基础套餐更划算' : ''
      })
    },
    minus: function () {
      if (this.data.qty <= 1) return
      this.setData({ qty: this.data.qty - 1 })
      this.price()
    },
    plus: function () {
      if (this.data.qty >= this.data.maxQty) {
        ui.tell('一次最多买 ' + this.data.maxQty + ' 颗')
        return
      }
      this.setData({ qty: this.data.qty + 1 })
      this.price()
    },
    needLogin: function () {
      if (guard.loggedIn()) return false
      wx.navigateTo({ url: '/pages/login/index' })
      return true
    },
    orders: function () {
      if (this.needLogin()) return
      wx.navigateTo({ url: '/pages/orders/index' })
    },
    clues: function () {
      wx.switchTab({ url: '/pages/searches/index' })
    },
    buyGem: function () {
      this.pay('gem', this.data.qty)
    },
    buyPack: function (e) {
      var id = e.currentTarget.dataset.id
      if (!id) return
      this.pay(id, 1)
    },
    pay: function (packageId, qty) {
      var self = this
      if (self.data.paying) return
      if (self.needLogin()) return
      if (self.data.frozen) {
        ui.tell('账户因退款冻结，请联系客服')
        return
      }
      self.setData({ paying: true })
      buy.rechargeOffer(packageId, qty).then(function (done) {
        self.setData({ paying: false })
        if (!done.arrived) {
          ui.tell('支付结果确认中，请到灵石明细查看')
          return
        }
        ui.tell('支付成功')
        self.load()
      }, function (error) {
        self.setData({ paying: false })
        ui.fail(error)
      })
    }
  }
}

module.exports = {
  create: create,
  SOURCE_NEXT: SOURCE_NEXT,
  sourcePriceLine: sourcePriceLine,
  evidencePriceLines: evidencePriceLines,
  evidenceRefundLine: evidenceRefundLine
}
