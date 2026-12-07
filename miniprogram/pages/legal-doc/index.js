var nav = require('../../utils/nav')
var docs = require('../../utils/docs')

Page({
  data: { statusBarHeight: 20, navHeight: 64, title: '协议', updated: '', sections: [], into: '' },
  onLoad: function (query) {
    var doc = docs.get(query.id)
    var box = nav.layout()
    box.title = doc ? doc.title : '协议'
    box.updated = doc ? doc.updated : ''
    box.sections = doc ? doc.sections : [{ h: '', ps: ['正文暂未提供'] }]
    this.setData(box)
  },
  jump: function (e) { this.setData({ into: 'sec-' + e.currentTarget.dataset.i }) },
  home: function () { nav.home() },
  back: function () { nav.back('/pages/me/index') },
  home: function () { nav.home() }
})
