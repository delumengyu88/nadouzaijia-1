var nav = require('../../utils/nav')

Page({
  data: { statusBarHeight: 20, navHeight: 64, orderNo: '', kind: 'source' },
  onLoad: function (query) {
    var box = nav.layout()
    box.orderNo = query.no || ''
    box.kind = query.kind || 'source'
    this.setData(box)
  },
  home: function () {
    wx.switchTab({ url: '/pages/home/index' })
  },
  records: function () {
    var kind = this.data.kind === 'evidence' ? 'evidence' : 'source'
    wx.redirectTo({ url: '/pages/orders/index?kind=' + kind })
  }
})
