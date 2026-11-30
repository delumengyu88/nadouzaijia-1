var nav = require('../../utils/nav')
var contact = require('../../utils/contact')

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    orderNo: '',
    kind: 'source',
    support: { qr: '', showContact: false, contactLabel: '联系客服', faq: [], ready: false }
  },
  onLoad: function (query) {
    var box = nav.layout()
    box.orderNo = query.no || ''
    box.kind = query.kind || 'source'
    box.support = contact.presentSupport(contact.readSupport())
    this.setData(box)
  },
  home: function () {
    wx.switchTab({ url: '/pages/home/index' })
  },
  records: function () {
    var kind = this.data.kind === 'evidence' ? 'evidence' : 'source'
    wx.redirectTo({ url: '/pages/orders/index?kind=' + kind })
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
