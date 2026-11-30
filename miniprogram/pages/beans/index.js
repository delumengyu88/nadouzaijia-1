var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    balanceText: '--',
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
        var kind = row.kind_text || view.kindText(row.kind)
        var program = row.program_name || ''
        var platform = row.platform_name || ''
        var title = kind
        if (program || platform) {
          title = [kind, program ? view.book(program) : '', platform].filter(Boolean).join(' · ')
        }
        return {
          id: row.id,
          kind: row.kind,
          side: view.ledgerSide(row.kind),
          title: title,
          note: row.note || '',
          when: view.dateTime(row.created_at) || view.monthDay(row.created_at),
          plus: row.delta > 0,
          delta: (row.delta > 0 ? '+' : '−') + Math.abs(row.delta) + ' 豆'
        }
      })
      var items = beforeId ? self.data.items.concat(batch) : batch
      self.hasMore = batch.length >= 30
      self.loading = false
      var filter = self.data.filter
      self.setData({
        items: items,
        balanceText: String(body.balance),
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
  refund: function () { api.requestBeanRefund().catch(ui.fail) },
  back: function () { nav.back('/pages/me/index') }
})
