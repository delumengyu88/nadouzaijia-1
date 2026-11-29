var nav = require('../../utils/nav')
// TODO(api): 企业微信二维码等后端提供配置字段后再放回。当前只保留微信客服按钮。

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    faqs: [
      { q: '委托取证怎么进行？' },
      { q: '未取回怎么退款？' },
      { q: '线索可以直接当证据吗？' }
    ]
  },
  onLoad: function () { this.setData(nav.layout()) },
  back: function () { nav.back('/pages/me/index') }
})
