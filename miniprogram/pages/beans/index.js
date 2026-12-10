var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

function stamp(iso) {
  var matched = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(String(iso || ''))
  if (!matched) return ''
  return Number(matched[2]) + '-' + Number(matched[3]) + ' ' + matched[4]
}

function iconOf(kind) {
  if (kind === 'unlock' || kind === 'source') return 'lock'
  if (kind === 'adjust') return 'gear'
  if (kind === 'recharge') return 'gem'
  return 'gift'
}

function ledgerTitle(row) {
  var note = String(row.note || '')
  var kind = row.kind_text || view.kindText(row.kind)
  var m
  if (row.kind === 'unlock' && (m = /^解锁\s*(.+)$/.exec(note))) {
    var more = /\s*等(\d+)部$/.exec(m[1])
    var names = m[1].replace(/\s*等\d+部$/, '').split('、').map(view.book).join('')
    return '解锁' + names + (more ? ' 等 ' + more[1] + ' 个节目' : '')
  }
  if (row.kind === 'gift_send' && (m = /(SENH\d+)/.exec(note))) return '送出红包 · ' + m[1]
  if (row.kind === 'gift_send') return '送出红包'
  if (row.kind === 'gift' && (m = /^收到\s*(.+?)\s*的红包$/.exec(note))) return '收到红包 · 来自 ' + m[1]
  if (row.kind === 'gift_back') return '红包退回（24 小时没人领）'
  if (row.kind === 'recharge') return '购买'
  return kind
}

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    balanceText: '--',
    splitText: '',
    filter: 'all',
    items: [],
    shown: [],
    loaded: false
  },
  onLoad: function () { this.setData(nav.layout()) },
  onShow: function () {
    if (!guard.ensure()) return
    this.reload()
  },
  onPullDownRefresh: function () {
    this.reload().then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  onReachBottom: function () {
    if (!this.hasMore || this.loading) return
    var last = this.data.items[this.data.items.length - 1]
    if (last) this.fetch(last.id)
  },
  reload: function () {
    this.hasMore = true
    this.setData({ items: [] })
    return this.fetch(0)
  },
  fetch: function (beforeId) {
    var self = this
    self.loading = true
    return api.beans(30, beforeId).then(function (body) {
      var batch = (body.ledger || []).map(function (row) {
        return {
          id: row.id,
          kind: row.kind,
          side: view.ledgerSide(row.kind),
          icon: iconOf(row.kind),
          title: ledgerTitle(row),
          when: stamp(row.created_at) || view.dateTime(row.created_at),
          plus: row.delta > 0,
          delta: (row.delta > 0 ? '+' : '−') + Math.abs(row.delta)
        }
      })
      var items = beforeId ? self.data.items.concat(batch) : batch
      self.hasMore = batch.length >= 30
      self.loading = false
      var filter = self.data.filter
      self.setData({
        items: items,
        balanceText: String(body.balance),
        splitText: '充值 ' + (Number(body.recharge_balance) || 0) + ' · 赠送 ' + (Number(body.gift_balance) || 0),
        loaded: true,
        shown: items.filter(function (row) {
          if (filter === 'in') return row.side === 'in'
          if (filter === 'out') return row.side === 'out'
          return true
        })
      })
    }, function (error) {
      self.loading = false
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  apply: function () {
    var filter = this.data.filter
    this.setData({
      shown: this.data.items.filter(function (row) {
        if (filter === 'in') return row.side === 'in'
        if (filter === 'out') return row.side === 'out'
        return true
      })
    })
  },
  setFilter: function (e) {
    this.setData({ filter: e.currentTarget.dataset.filter })
    this.apply()
  },
  recharge: function () { wx.navigateTo({ url: '/pages/recharge/index' }) },
  give: function () { wx.navigateTo({ url: '/pages/give/index' }) },
  home: function () { nav.home() },
  back: function () { nav.back('/pages/me/index') },
  home: function () { nav.home() }
})
