var session = require('../../api/session')
var state = require('../../api/state')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')

Page({
  data: { statusBarHeight: 20, headerTop: 88, agreed: false, loading: false },
  onLoad: function (query) {
    this.next = (query && query.next) || ''
    this.setData(nav.layout())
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
    if (this.next && this.next.indexOf('/pages/platform-request/index') === 0) {
      wx.redirectTo({ url: this.next })
      return
    }
    if (getCurrentPages().length > 1) wx.navigateBack()
    else wx.switchTab({ url: '/pages/home/index' })
  },
  close: function () {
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
  }
})
