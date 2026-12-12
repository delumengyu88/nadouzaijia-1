var nav = require('../../utils/nav')
var docs = require('../../utils/docs')

Page({
  data: { statusBarHeight: 20, navHeight: 64, title: '协议', updated: '', sections: [], into: '' },
  onLoad: function (query) {
    var id = (query && query.id) || ''
    var doc = docs.get(id)
    var box = nav.layout()
    box.title = doc ? doc.title : '协议'
    box.updated = doc ? doc.updated : ''
    box.sections = doc ? doc.sections : [{ h: '', ps: ['正文暂未提供'] }]
    this.setData(box)
    var self = this
    // 先显示内置正文，再换成后台发布的最新版本；接口失败就保持内置正文。
    docs.fetch(id).then(function (live) {
      if (!live || !live.live) return
      self.setData({ title: live.title, updated: live.updated, sections: live.sections })
    })
  },
  jump: function (e) { this.setData({ into: 'sec-' + e.currentTarget.dataset.i }) },
  back: function () { nav.back('/pages/me/index') },
  home: function () { nav.home() }
})
