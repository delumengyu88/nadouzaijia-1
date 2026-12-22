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
    box.lead = box.kind === 'evidence' ? '客服会通过企业微信联系你' : '查到后通知你'
    box.rows = [
      { k: '平台', v: '' },
      { k: '实付', v: '' },
      { k: '订单号', v: box.orderNo }
    ]
    this.setData(box)
    var self = this
    if (box.orderNo) {
      api.order(box.orderNo).then(function (order) {
        var n = text.names(order)
        var platform = n.platforms.join('、') || order.program_name || ''
        var rows = [
          { k: '平台', v: platform }
        ]
        if (order.kind === 'evidence' && order.tier_title) {
          rows.push({ k: '档位', v: order.tier_title })
        }
        rows.push({ k: '实付', v: view.yuanLabel(order.amount_fen) })
        rows.push({ k: '订单号', v: order.order_no })
        self.setData({ rows: rows })
      }, function () {})
    }
  },
  home: function () { nav.home() },
  back: function () { nav.back() },
  records: function () {
    if (this.data.orderNo) wx.navigateTo({ url: '/pages/order/index?no=' + this.data.orderNo })
    else wx.navigateTo({ url: '/pages/orders/index' })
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
