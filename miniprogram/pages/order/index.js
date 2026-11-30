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
    deliverable: null,
    infos: [],
    kindLabel: '',
    kindTone: '',
    stepTone: '',
    disclaimer: false,
    showService: false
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
      var progress = order.kind === 'evidence' ? view.evidenceSteps(order.status) : { steps: [], refund: false }
      if (order.kind === 'source') {
        var orderSteps = ['pending', 'accepted', 'done']
        var labels = ['待处理', '已接单', '已完成']
        var index = orderSteps.indexOf(order.status)
        if (index < 0) index = 0
        progress = {
          refund: false,
          steps: labels.map(function (label, i) {
            return { label: label, done: i < index, current: i === index }
          })
        }
      }
      var names = []
      var platforms = []
      ;(order.items || []).forEach(function (item) {
        if (item.program_name && names.indexOf(item.program_name) < 0) names.push(item.program_name)
        var platform = item.platform_name || ''
        if (platform && platforms.indexOf(platform) < 0) platforms.push(platform)
      })
      var books = names.map(function (name) { return view.book(name) }).join('')
      var note = ''
      if (order.kind === 'source' && order.status === 'pending') note = '已提交，等客服接单，会通过企业微信联系你。完成后交付物会放在这里。'
      if (order.kind === 'source' && order.status === 'accepted') note = '客服已接单，会通过企业微信联系你。完成后交付物会放在这里。'
      if (order.kind === 'evidence' && order.status === 'pending') note = '已支付，等客服接单，会通过企业微信联系你。完成后交付物会放在这里。'
      if (order.kind === 'evidence' && order.status === 'accepted') note = '客服已接单，会通过企业微信联系你。完成后交付物会放在这里。'
      if (order.kind === 'evidence' && order.status === 'refunding') note = '没有取回，订单已按全额退款处理，原路退回微信，到账后状态变为“已退款”。'
      if (order.kind === 'evidence' && order.status === 'refunded') note = '未取回，已全额原路退回微信。'
      var infos = []
      if (books) infos.push({ k: '节目', v: books })
      if (platforms.length) infos.push({ k: '平台', v: platforms.join('、') })
      if (order.kind === 'unlock' || order.kind === 'source') {
        var cost = (order.beans || 0) + ' 豆'
        var same = platforms.length === 1 && names.length >= 2
        if (order.kind === 'source' && same) cost += '（同平台多节目五折）'
        infos.push({ k: order.kind === 'source' ? '消耗' : '消耗', v: cost })
      }
      if (order.kind === 'evidence') infos.push({ k: '金额', v: view.yuanLabel(order.amount_fen) })
      infos.push({ k: '订单号', v: order.order_no })
      if (order.kind === 'evidence' && order.status === 'refunded' && order.refunded_at) {
        infos.push({ k: '退款时间', v: view.dateTime(order.refunded_at) })
      }
      if (order.created_at) infos.push({ k: '下单时间', v: view.dateTime(order.created_at) })
      if (order.kind === 'source' || order.kind === 'evidence') {
        var phone = String(order.contact_phone || '').trim()
        var wechat = String(order.contact_wechat || '').trim()
        var noteText = String(order.contact_note || '').trim()
        if (phone || wechat || noteText || order.contact_phone != null || order.contact_wechat != null || order.contact_note != null) {
          infos.push({ k: '联系手机', v: phone || '未填' })
          infos.push({ k: '微信号', v: wechat || '未填' })
          infos.push({ k: '备注', v: noteText || '未填' })
        }
      }
      var file = order.deliverable && (order.deliverable.link || order.deliverable.pdf_url) ? order.deliverable : null
      if (file) {
        var meta = []
        var size = view.fileSize(file.pdf_size)
        if (size) meta.push(size)
        if (order.completed_at) meta.push(view.dateTime(order.completed_at))
        file = {
          link: file.link || '',
          code: file.code || '',
          pdf_url: file.pdf_url || '',
          pdf_name: file.pdf_name || '',
          meta: meta.join(' · ')
        }
      }
      var headline = progress.label || order.status_text || ''
      if (order.kind === 'unlock') headline = order.status_text || '已支付'
      self.setData({
        loaded: true,
        title: order.kind === 'evidence' ? '取证详情' : order.kind === 'source' ? '来源详情' : '解锁详情',
        headline: headline,
        kindLabel: order.kind === 'evidence' ? '委托取证' : order.kind === 'source' ? '获取来源' : '解锁',
        kindTone: progress.refund ? 'pink' : order.kind === 'source' ? 'ice' : order.kind === 'evidence' ? 'dark' : '',
        stepTone: progress.refund ? 'refund' : '',
        statusText: headline,
        tone: view.statusTone(order.status),
        orderNo: order.order_no,
        steps: progress.steps || [],
        note: note,
        infos: infos,
        disclaimer: order.kind === 'source' && order.status === 'done',
        showService: order.kind !== 'unlock' && order.status !== 'done',
        deliverable: file
      })
    }, function (error) {
      ui.fail(error)
    })
  },
  service: function () {
    wx.navigateTo({ url: '/pages/service/index' })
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
