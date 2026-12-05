var api = require('../../api/v3')
var guard = require('../../utils/guard')
var media = require('../../utils/media')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var text = require('../../utils/order-text')

function stepList(labels, cur) {
  return labels.map(function (label, i) { return { label: label, done: i <= cur, current: i === cur } })
}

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
    api.order(this.no).then(function (order) { self.render(order) }, ui.fail)
  },
  render: function (order) {
    var n = text.names(order)
    var books = n.programs.map(function (name) { return view.book(name) }).join('')
    var paid = view.yuanLabel(order.amount_fen)
    var s = order.status
    var steps = []
    var note = ''
    var stepTone = ''
    var headline = text.statusText(order)
    var kindLabel = ''
    var title = '订单详情'
    var infos = []
    if (books) infos.push({ k: '节目', v: books })
    if (n.platforms.length) infos.push({ k: '平台', v: n.platforms.join('、') })
    if (order.kind === 'evidence') {
      title = '取证详情'
      kindLabel = order.tier_title || '委托取证'
      if (s === 'refunding' || s === 'refunded') {
        var r = text.refundParts(order)
        stepTone = 'refund'
        headline = s === 'refunded' ? '取证失败 · 已退款' : '取证失败 · 退款中'
        steps = stepList(['已付款', '未取回', s === 'refunded' ? '已退款' : '退款中'], 2)
        note = r.fee
          ? '没能取回证据。扣 ' + view.yuanLabel(r.fee) + '，其余 ' + view.yuanLabel(r.back) + (s === 'refunded' ? ' 已原路退回微信。' : ' 正在原路退回微信。')
          : '没能取回证据，' + view.yuanLabel(r.back) + (s === 'refunded' ? ' 已全额原路退回微信。' : ' 正在全额原路退回微信。')
        infos.push({ k: '实付', v: paid })
        if (r.fee) infos.push({ k: '扣除', v: view.yuanLabel(r.fee) })
        infos.push({ k: '退回', v: view.yuanLabel(r.back) })
        if (order.refunded_at) infos.push({ k: '退款时间', v: view.dateTime(order.refunded_at) })
      } else {
        headline = s === 'done' ? '已交付' : s === 'accepted' ? '取证中' : '待接单'
        steps = stepList(['已付款', '取证中', '已交付'], s === 'done' ? 2 : s === 'accepted' ? 1 : 0)
        // 不写预计交付时间（后端没有 ETA）
        if (s !== 'done') note = '客服会通过企业微信联系你，交付物会放在这里'
        if (order.tier_title) infos.push({ k: '时效', v: String(order.tier_title).replace('交付', '') })
        infos.push({ k: '实付', v: paid })
      }
    } else if (order.kind === 'source') {
      title = '来源详情'
      kindLabel = '获取来源'
      headline = s === 'done' ? '已完成' : s === 'accepted' ? '处理中' : '待接单'
      steps = stepList(['已付款', '处理中', '已完成'], s === 'done' ? 2 : s === 'accepted' ? 1 : 0)
      if (s !== 'done') note = '查到后会通知你，交付物会放在这里'
      infos.push({ k: '实付', v: paid })
    } else if (order.kind === 'unlock') {
      title = '解锁详情'
      kindLabel = '解锁'
      infos.push({ k: '消耗', v: text.price(order) })
    } else {
      title = text.isMember(order) ? '会员订单' : '灵石订单'
      kindLabel = text.kindText(order)
      infos.push({ k: text.isMember(order) ? '档位' : '商品', v: text.title(order).replace(/^购买 /, '') })
      infos.push({ k: '实付', v: paid })
    }
    if (order.created_at) infos.push({ k: '下单时间', v: view.dateTime(order.created_at) })
    infos.push({ k: '订单号', v: order.order_no })
    if (order.kind === 'source' || order.kind === 'evidence') {
      var phone = String(order.contact_phone || '').trim()
      var wechat = String(order.contact_wechat || '').trim()
      if (phone) infos.push({ k: '联系手机', v: phone })
      if (wechat) infos.push({ k: '微信号', v: wechat })
    }
    var file = order.deliverable && (order.deliverable.link || order.deliverable.pdf_url) ? order.deliverable : null
    if (file) {
      var meta = []
      var size = view.fileSize(file.pdf_size)
      if (size) meta.push(size)
      if (order.completed_at) meta.push(view.dateTime(order.completed_at))
      file = { link: file.link || '', code: file.code || '', pdf_url: file.pdf_url || '', pdf_name: file.pdf_name || '', meta: meta.join(' · ') }
    }
    this.setData({
      loaded: true,
      title: title,
      headline: headline,
      kindLabel: kindLabel,
      stepTone: stepTone,
      orderNo: order.order_no,
      steps: steps,
      note: note,
      infos: infos,
      disclaimer: order.kind === 'source' && s === 'done',
      showService: order.kind === 'source' || order.kind === 'evidence',
      deliverable: file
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
