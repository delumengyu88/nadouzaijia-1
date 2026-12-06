var dev = require('../../utils/dev-only')

var ICONS = ['search', 'right', 'left', 'down', 'close', 'check', 'download', 'gem', 'gift', 'headset', 'list', 'receipt', 'user', 'zoom', 'lock', 'copy', 'clock', 'file', 'shield', 'phone', 'wechat', 'plus', 'minus', 'home']

Page({
  data: {
    allowed: false,
    icons: ICONS,
    tabs: ['clue', 'orders', 'search', 'gem', 'me']
  },
  onLoad: function () {
    if (!dev.isDevelop()) {
      wx.switchTab({ url: '/pages/home/index' })
      return
    }
    this.setData({ allowed: true })
  },
  noop: function () {}
})
