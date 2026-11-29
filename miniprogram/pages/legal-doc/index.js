var nav = require('../../utils/nav')
var docs = require('../../utils/docs')

Page({
  data: { statusBarHeight: 20, navHeight: 64, title: '协议', paragraphs: [] },
  onLoad: function (query) {
    var doc = docs.get(query.id)
    var box = nav.layout()
    box.title = doc ? doc.title : '协议'
    box.paragraphs = doc ? doc.paragraphs : ['正文暂未提供']
    this.setData(box)
  },
  back: function () { nav.back('/pages/me/index') }
})
