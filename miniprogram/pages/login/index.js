var session = require('../../api/session')
var state = require('../../api/state')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var dev = require('../../utils/dev-only')

Page({
  data: { statusBarHeight: 20, headerTop: 88, agreed: false, loading: false, develop: false },
  onLoad: function (query) {
    this.next = (query && query.next) || ''
    this.setData(nav.layout())
    this.setData({ develop: dev.isDevelop() })
  },
  onShow: function () {
    if (state.token()) this.finish()
  },
  toggle: function () {
    this.setData({ agreed: !this.data.agreed })
  },
  openDoc: function (e) {
    wx.navigateTo({ url: '/pages/legal-doc/index?id=' + e.currentTarget.dataset.id })
  },
  finish: function () {
    if (this.next === 'search') {
      wx.redirectTo({ url: '/pages/result/index' })
      return
    }
    if (getCurrentPages().length > 1) wx.navigateBack()
    else wx.switchTab({ url: '/pages/home/index' })
  },
  skip: function () {
    // 游客先看看：首页、灵石铺价格、我的页都能看，付款或检索时再登录
    wx.switchTab({ url: '/pages/home/index' })
  },
  submit: function () {
    if (this.data.loading) return
    if (!this.data.agreed) {
      ui.tell('请先阅读并同意协议')
      return
    }
    var self = this
    this.setData({ loading: true })
    session.login().then(function () {
      self.setData({ loading: false })
      self.finish()
    }, function (error) {
      self.setData({ loading: false })
      ui.fail(error)
    })
  },
  acceptance: function (e) {
    if (!dev.isDevelop()) return
    this.acceptPersona(e.currentTarget.dataset.code)
  },
  acceptPersona: function (code) {
    if (!dev.isDevelop()) return
    var self = this
    session.acceptanceLogin(code).then(function () {
      self.finish()
    }, function () {
      ui.tell('测试登录没有打开')
    })
  }
})
