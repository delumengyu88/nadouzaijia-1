var api = require('../../api/v3')
var contact = require('../../utils/contact')
var nav = require('../../utils/nav')
var view = require('../../utils/view')
var faqView = require('../../utils/faq')

var EMPTY = { qr: '', qrNote: '', showContact: false, chat: null, contactLabel: '联系客服', workHours: '', replyNote: '', faq: [], ready: false }

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    support: EMPTY,
    error: '',
    faq: [],
    faqShort: [],
    preview: [],
    faqOpen: -1
  },
  rawFaq: [],
  pricing: null,
  refreshFaq: function () {
    var faq = faqView.render(this.rawFaq, this.pricing)
    this.setData({ faq: faq, faqShort: faq.slice(0, 4) })
  },
  onLoad: function () { this.setData(nav.layout()) },
  onShow: function () {
    var self = this
    api.support().then(function (body) {
      var support = contact.presentSupport(body)
      self.rawFaq = support.faq
      self.setData({ support: support, error: '' })
      self.refreshFaq()
    }, function (error) {
      self.rawFaq = []
      self.setData({ support: EMPTY, error: view.messageOf(error) })
      self.refreshFaq()
    })
    api.platformRequests().then(function (body) {
      self.setData({ preview: (body.leaderboard || []).slice(0, 2) })
    }, function () {})
    api.pricing().then(function (body) {
      self.pricing = body || null
      self.refreshFaq()
    }, function () {
      // 价格配置读取失败：保留后台保存的回答原文（获取来源一条除外，仍用新口径）。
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
  openDemand: function () {
    wx.navigateTo({ url: '/pages/platform-request/index' })
  },
  back: function () { nav.back('/pages/me/index') },
  home: function () { nav.home() }
})
