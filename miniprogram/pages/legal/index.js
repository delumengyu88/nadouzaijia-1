var nav = require('../../utils/nav')
var docs = require('../../utils/docs')

Page({
  data: { statusBarHeight: 20, navHeight: 64, rows: [] },
  onLoad: function (query) {
    var box = nav.layout()
    box.rows = docs.list(query && query.group)
    this.setData(box)
  },
  open: function (e) {
    wx.navigateTo({ url: '/pages/legal-doc/index?id=' + e.currentTarget.dataset.id })
  },
  home: function () { nav.home() },
  back: function () { nav.back('/pages/me/index') },
  home: function () { nav.home() }
})
