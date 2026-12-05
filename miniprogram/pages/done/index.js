var api = require('../../api/v3')
var nav = require('../../utils/nav')
var view = require('../../utils/view')
var text = require('../../utils/order-text')
var contact = require('../../utils/contact')

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    orderNo: '',
    kind: 'source',
    lead: '',
    rows: [],
    support: { qr: '', showContact: false, contactLabel: '联系客服', faq: [], ready: false }
  },
  onLoad: function (query) {
    var box = nav.layout()
    box.orderNo = query.no || ''
    box.kind = query.kind || 'source'
    box.support = contact.presentSupport(contact.readSupport())
    box.lead = box.kind === 'evidence' ? '客服会通过企业微信联系你' : '查到后会通知你，结果在订单里看'
    this.setData(box)
    var self = this
    if (box.orderNo) {
      api.order(box.orderNo).then(function (order) {
        var rows = []
        var n = text.names(order)
        if (order.kind === 'evidence' && order.tier_title) rows.push({ k: '时效', v: order.tier_title })
        else if (n.platforms.length) rows.push({ k: '平台', v: n.platforms.join('、') })
        rows.push({ k: '实付', v: view.yuanLabel(order.amount_fen) })
        rows.push({ k: '订单号', v: order.order_no })
        self.setData({ rows: rows })
      }, function () {
        self.setData({ rows: [{ k: '订单号', v: box.orderNo }] })
      })
    }
  },
  home: function () {
    wx.switchTab({ url: '/pages/home/index' })
  },
  records: function () {
    if (this.data.orderNo) wx.redirectTo({ url: '/pages/order/index?no=' + this.data.orderNo })
    else wx.redirectTo({ url: '/pages/orders/index' })
  },
  openKf: function () {
    var chat = this.data.support.chat
    if (!chat || !chat.url || typeof wx.openCustomerServiceChat !== 'function') return
    wx.openCustomerServiceChat({
      corpId: chat.corpId || '',
      extInfo: { url: chat.url }
    })
  }
})
