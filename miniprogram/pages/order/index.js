var api = require('../../api/v3')
var guard = require('../../utils/guard')
var media = require('../../utils/media')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    title: '订单',
    loaded: false,
    headline: '',
    statusText: '',
    tone: 'gray',
    orderNo: '',
    steps: [],
    note: '',
    lines: [],
    deliverable: null
  },
  onLoad: function (query) {
    this.setData(nav.layout())
    this.no = query.no || ''
    if (!guard.ensure()) return
    this.load()
  },
  load: function () {
    var self = this
    api.order(this.no).then(function (order) {
      var progress = view.evidenceSteps(order.status)
      var note = ''
      if (order.kind === 'source') note = '未查到来源不退豆。进度以状态为准。'
      if (order.kind === 'evidence' && !progress.refund) note = '未在约 1 个月内交付，费用原路退回。这里只显示进度，不显示日期。'
      if (order.kind === 'evidence' && order.status === 'refunding') note = '退款处理中，费用按原路退回。'
      if (order.kind === 'evidence' && order.status === 'refunded') note = '已退款，费用已按原路退回。'
      var lines = (order.items || []).map(function (item, index) {
        var extra = item.platform_name || item.platform_type || ''
        if (order.kind === 'unlock') extra = (item.beans || 1) + ' 豆'
        if (order.kind === 'source') extra = (item.price || 0) + ' 豆'
        return {
          key: index + '-' + (item.program_name || '') + extra,
          name: item.program_name || order.order_no,
          extra: extra
        }
      })
      self.setData({
        loaded: true,
        title: order.kind === 'evidence' ? '取证详情' : order.kind === 'source' ? '来源详情' : '解锁详情',
        headline: lines.length ? lines[0].name : order.order_no,
        statusText: progress.refund ? progress.label : (order.status_text || ''),
        tone: view.statusTone(order.status),
        orderNo: order.order_no,
        steps: progress.refund ? [] : (progress.steps || []),
        note: note,
        lines: lines,
        deliverable: order.deliverable && order.deliverable.link ? order.deliverable : null
      })
    }, function (error) {
      ui.fail(error)
    })
  },
  copy: function (e) {
    wx.setClipboardData({ data: String(e.currentTarget.dataset.text || '') })
  },
  pdf: function () {
    var file = this.data.deliverable
    if (!file || !file.pdf_url) return
    ui.loading(true)
    media.openDoc(file.pdf_url, 'pdf').then(function () {
      ui.loading(false)
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  back: function () { nav.back('/pages/me/index') }
})
