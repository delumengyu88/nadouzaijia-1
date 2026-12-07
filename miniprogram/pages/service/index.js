var api = require('../../api/v3')
var contact = require('../../utils/contact')
var nav = require('../../utils/nav')
var view = require('../../utils/view')

var EMPTY = { qr: '', qrNote: '', showContact: false, chat: null, contactLabel: '联系客服', workHours: '', replyNote: '', faq: [], ready: false }

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    support: EMPTY,
    error: '',
    faqOpen: 0
  },
  onLoad: function () { this.setData(nav.layout()) },
  onShow: function () {
    var self = this
    api.support().then(function (body) {
      self.setData({ support: contact.presentSupport(body), error: '' })
    }, function (error) {
      self.setData({ support: EMPTY, error: view.messageOf(error) })
    })
  },
  toggleFaq: function (e) {
    var i = Number(e.currentTarget.dataset.i)
    this.setData({ faqOpen: this.data.faqOpen === i ? -1 : i })
  },
  openKf: function () {
    var chat = this.data.support.chat
    if (!chat || !chat.url || typeof wx.openCustomerServiceChat !== 'function') return
    wx.openCustomerServiceChat({
      corpId: chat.corpId || '',
      extInfo: { url: chat.url }
    })
  },
  home: function () { nav.home() },
  back: function () { nav.back('/pages/me/index') },
  home: function () { nav.home() }
})
