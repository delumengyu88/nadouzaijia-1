Component({
  properties: {
    demo: { type: Boolean, value: false },
    active: { type: String, value: '' },
    showDot: { type: Boolean, value: false }
  },
  data: {
    selected: 0,
    hidden: false,
    // 旧称灵石铺。Tab 文案为「灵石」，与 app.json 逐项一致。
    list: [
      { pagePath: '/pages/searches/index', text: '线索', icon: '/assets/tab-clue.png', iconOn: '/assets/tab-clue-on.png', glyph: 'list', key: 'clue', dot: true },
      { pagePath: '/pages/orders/index', text: '订单', icon: '/assets/tab-orders.png', iconOn: '/assets/tab-orders-on.png', glyph: 'receipt', key: 'orders' },
      { pagePath: '/pages/home/index', text: '检索', icon: '/assets/tab-search.png', iconOn: '/assets/tab-search-on.png', glyph: 'search', key: 'search', fab: true },
      { pagePath: '/pages/shop/index', text: '灵石', icon: '/assets/tab-gem.png', iconOn: '/assets/tab-gem-on.png', glyph: 'gem', key: 'gem' },
      { pagePath: '/pages/me/index', text: '我的', icon: '/assets/tab-me.png', iconOn: '/assets/tab-me-on.png', glyph: 'user', key: 'me' }
    ],
    design: [
      { pagePath: '/pages/searches/index', text: '线索', glyph: 'list', key: 'clue', dot: true },
      { pagePath: '/pages/orders/index', text: '订单', glyph: 'receipt', key: 'orders' },
      { pagePath: '/pages/home/index', text: '检索', glyph: 'search', key: 'search', fab: true },
      { pagePath: '/pages/shop/index', text: '灵石', glyph: 'gem', key: 'gem' },
      { pagePath: '/pages/me/index', text: '我的', glyph: 'user', key: 'me' }
    ]
  },
  methods: {
    switchTab: function (e) {
      var path = e.currentTarget.dataset.path
      var index = Number(e.currentTarget.dataset.index)
      this.setData({ selected: index })
      if (this.data.demo) { this.triggerEvent('change', { path: path, index: index }); return }
      wx.switchTab({ url: path })
    }
  }
})
