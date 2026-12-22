var api = require('../../api/v3')
var guard = require('../../utils/guard')
var pay = require('../../utils/pay')
var media = require('../../utils/media')
var filename = require('../../utils/filename')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var text = require('../../utils/order-text')
var cancelOrder = require('../../utils/cancel-order')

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
    showService: false,
    showContinue: false,
    paying: false,
    canceling: false,
    headIcon: 'check',
    headTone: 'success',
    headWait: false
  },
  onLoad: function (query) {
    this.setData(nav.layout())
    this.no = query.no || ''
    if (!guard.ensure()) return
    this.load()
  },
  load: function () {
    var self = this
    if (!this.no) {
      this.setData({ loaded: true, title: '订单详情', headline: '没有订单号' })
      return
    }
    api.order(this.no).then(function (order) { self.render(order || {}) }, ui.fail)
  },
  render: function (order) {
    this.orderKind = order.kind || ''
    var n = text.names(order)
    var books = n.programs.map(function (name) { return view.book(name) }).join('')
    // 4.0.7：灵石支付的单子 amount_fen 为 0，实付显示「n 灵石」；微信等支付照旧显示金额。
    var paid = order.channel === 'beans' && (order.kind === 'source' || order.kind === 'evidence')
      ? (Number(order.beans) || 0) + ' 灵石'
      : view.yuanLabel(order.amount_fen)
    var s = order.status
    var steps = []
    var note = ''
    var stepTone = ''
    var headline = text.statusText(order)
    var kindLabel = ''
    var title = '订单详情'
    var infos = []
    var payHint = order.continue_pay || null
    var showContinue = false
    var headIcon = 'check'
    var headTone = 'success'
    var headWait = false
    if (books) infos.push({ k: '节目', v: books })
    if (n.platforms.length) infos.push({ k: '平台', v: n.platforms.join('、') })
    var payLabel = '去支付'
    var refundRule = ''
    var showMark = true
    if (order.kind === 'source' || order.kind === 'evidence') {
      title = '订单详情'
      kindLabel = order.kind === 'evidence' ? (order.tier_title || '委托取证') : '获取来源'
      var words = {
        unpaid: '待付款', pending: '待接单', accepted: '已接单', done: '已成交',
        refunded: '已退款', refunding: '退款中', closed: '已关闭'
      }
      headline = words[s] || text.statusText(order)
      var cur = { pending: 0, accepted: 1, done: 2, refunding: 0, refunded: 0 }[s]
      steps = ['已付款', '已接单', '已成交'].map(function (label, i) {
        return { label: label, done: cur !== undefined && i <= cur, current: i === cur }
      })
      note = {
        unpaid: '完成支付后，等待客服接单。',
        pending: '等待客服接单。',
        accepted: '客服已接单，正在处理中。',
        done: '订单已成交。',
        closed: '这笔订单已关闭，请重新下单。'
      }[s] || ''
      if (payHint && payHint.payable === false && payHint.message && s === 'unpaid') note = payHint.message
      showMark = false
      if (s === 'refunding' || s === 'refunded') {
        var parts = text.refundParts(order)
        var backText = view.yuanLabel(parts.back)
        var feeText = parts.fee ? view.yuanLabel(parts.fee) : ''
        if (order.kind === 'evidence') {
          note = parts.fee
            ? '平台已下架，无法完成录屏公证。扣 ' + feeText + '，其余 ' + backText + (s === 'refunded' ? ' 已原路退回。' : ' 正在原路退回。')
            : '平台已下架，无法完成录屏公证。' + backText + (s === 'refunded' ? ' 已全额原路退回。' : ' 正在全额原路退回。')
        } else {
          note = order.completed_at
            ? (s === 'refunded' ? '来源已交付，款项已原路退回。交付物仍可查看。' : '来源已交付，款项正在原路退回。交付物仍可查看。')
            : (s === 'refunded' ? '款项已原路退回。' : '款项正在原路退回。')
        }
        infos.push({ k: '实付', v: paid })
        if (parts.fee) infos.push({ k: '扣除', v: feeText })
        infos.push({ k: '退回', v: backText })
        if (order.refunded_at) infos.push({ k: '退款时间', v: view.dateTime(order.refunded_at) })
      } else if (s === 'closed') {
        infos.push({ k: '金额', v: paid })
      } else {
        infos.push({ k: s === 'unpaid' ? '应付' : '实付', v: paid })
        if (order.kind === 'evidence' && s === 'done') {
          var diff = Number(order.refund_fen) || 0
          if (diff) {
            note = '超时退回 ' + view.yuanLabel(diff) + '。一周档超时不退；本单按实际交付时效退差价。'
            infos.push({ k: '退回', v: view.yuanLabel(diff) })
            if (order.refunded_at) infos.push({ k: '退款时间', v: view.dateTime(order.refunded_at) })
          }
        }
      }
      if (order.tier_title && s !== 'closed') infos.push({ k: '时效', v: String(order.tier_title).replace(/交付$/, '') })
      showContinue = s === 'unpaid' && !!(payHint && payHint.payable)
      payLabel = '去支付 ' + paid
      refundRule = '以协议为准'
    } else if (s === 'unpaid') {
      headIcon = 'clock'
      headTone = 'warning'
      headWait = true
      headline = '待支付'
    }
    if (order.kind === 'source' || order.kind === 'evidence') {
      // 跑腿单已在上面画完。
    } else if (order.kind === 'unlock') {
      title = '解锁详情'
      kindLabel = '解锁'
      infos.push({ k: '消耗', v: text.price(order) })
    } else {
      title = text.isMember(order) ? '订单详情' : '灵石订单'
      kindLabel = text.kindText(order)
      if (text.isMember(order) && s === 'refunded') {
        headline = '会员已撤销'
        note = '会员已撤销，本单实付 ' + paid + ' 已原路退回。'
        infos.push({ k: '商品', v: String(text.title(order) || '').replace(/^购买 /, '') })
        infos.push({ k: '实付', v: paid })
        infos.push({ k: '退款', v: '会员已撤销 · ' + paid })
        if (order.refunded_at) infos.push({ k: '退款时间', v: view.dateTime(order.refunded_at) })
      } else if (!text.isMember(order) && Number(order.refunded_beans) > 0) {
        var beans = Number(order.refunded_beans)
        var back = view.yuanLabel(order.refunded_fen)
        headline = '已退款：' + beans + ' 个灵石'
        note = '已从充值账收回 ' + beans + ' 个灵石，退回金额 ' + back + '，原路退回。'
        infos.push({ k: '商品', v: String(text.title(order) || '').replace(/^购买 /, '') })
        infos.push({ k: '实付', v: paid })
        infos.push({ k: '已退款', v: beans + ' 个灵石 · ' + back })
        if (order.refunded_at) infos.push({ k: '退款时间', v: view.dateTime(order.refunded_at) })
      } else {
        infos.push({ k: text.isMember(order) ? '档位' : '商品', v: String(text.title(order) || '').replace(/^购买 /, '') })
        infos.push({ k: s === 'unpaid' ? '应付' : '实付', v: paid })
        if (s === 'unpaid') note = '充值订单不支持继续支付，如需购买请重新下单'
      }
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
      file = {
        link: file.link || '',
        code: file.code || '',
        pdf_url: file.pdf_url || '',
        pdf_name: file.pdf_name || '',
        meta: meta.join(' · '),
        // 「复制」把链接和提取码一起复制
        copyText: (file.link || '') + (file.code ? '\n提取码 ' + file.code : '')
      }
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
      disclaimer: order.kind === 'source' && (s === 'done' || !!order.completed_at),
      showService: order.kind === 'source' || order.kind === 'evidence',
      showContinue: showContinue,
      payLabel: payLabel,
      refundRule: refundRule,
      showMark: showMark,
      paying: false,
      canceling: false,
      headIcon: headIcon,
      headTone: headTone,
      headWait: headWait,
      deliverable: file
    })
  },
  cancelOrder: function () {
    var self = this
    if (!this.no || this.data.paying || this.data.canceling || !this.data.showContinue) return
    this.setData({ canceling: true })
    cancelOrder.confirmCancel(this.no).then(function (changed) {
      self.setData({ canceling: false })
      if (changed) self.load()
    })
  },
  continuePay: function () {
    var self = this
    if (!this.no || this.data.paying || !this.data.showContinue) return
    this.setData({ paying: true })
    ui.loading(true)
    api.repay(this.no).then(function (body) {
      ui.loading(false)
      if (!body || body.payable === false || !body.wechat_pay) {
        self.setData({ paying: false })
        var order = (body && body.order) || {}
        if (body && body.payable === false) {
          order.continue_pay = order.continue_pay || {
            payable: false,
            reason: body.reason,
            message: body.message
          }
        }
        self.render(order)
        return
      }
      return pay.checkout(body).then(function (result) {
        self.setData({ paying: false })
        // sync 返回的订单不带 continue_pay，统一重新拉详情，避免仍待支付时按钮消失。
        self.load()
      }, function (error) {
        if (error && error.code === 'cancel') {
          self.setData({ paying: false })
          ui.fail(error)
          return
        }
        return api.sync(self.no).then(function (synced) {
          self.setData({ paying: false })
          self.load()
        }, function () {
          self.setData({ paying: false })
          ui.fail(error)
        })
      })
    }, function (error) {
      ui.loading(false)
      self.setData({ paying: false })
      ui.fail(error)
      if (error && (error.code === 'already_paid' || error.code === 'order_expired')) self.load()
    })
  },
  service: function () {
    wx.navigateTo({ url: '/pages/service/index' })
  },
  copy: function (e) {
    var text = String(e.currentTarget.dataset.text || '')
    if (!text) {
      ui.tell('没有可复制的内容')
      return
    }
    wx.setClipboardData({
      data: text,
      success: function () { ui.tell('已复制') },
      fail: function (err) {
        var code = err && (err.errno || err.errCode)
        var msg = String((err && err.errMsg) || '')
        if (code === 112 || msg.indexOf('scope is not declared') !== -1) ui.tell('复制失败，请长按手动复制')
        else ui.tell('复制失败')
      }
    })
  },
  pdf: function () {
    var file = this.data.deliverable
    if (!file || !file.pdf_url) return
    ui.loading(true)
    var kind = this.orderKind === 'source' ? '来源报告' : '取证报告'
    media.openDoc(file.pdf_url, 'pdf', filename.downloadName(kind, 'pdf')).then(function () {
      ui.loading(false)
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  home: function () { nav.home() },
  back: function () { nav.back('/pages/orders/index') },
  home: function () { nav.home() }
})
