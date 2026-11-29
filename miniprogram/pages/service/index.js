var nav = require('../../utils/nav')
// TODO(api): 联系客服页的企业微信二维码没有配置接口，当前用微信客服按钮。

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    faqs: [
      { q: '豆会过期吗？', a: '不过期。未使用的豆可以按实付金额申请退还。' },
      { q: '解锁管多久？', a: '只对这一次检索有效。再次检索如有新的平台数据，需要重新解锁。' },
      { q: '来源查不到怎么办？', a: '来源未查到不退豆。下单前会再次说明。' },
      { q: '取证多久？', a: '付款后看进度状态。大约 1 个月内没有交付，费用原路退回。' }
    ]
  },
  onLoad: function () { this.setData(nav.layout()) },
  back: function () { nav.back('/pages/me/index') }
})
