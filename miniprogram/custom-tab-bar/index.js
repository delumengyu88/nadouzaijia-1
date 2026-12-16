Component({
  properties: {
    demo: { type: Boolean, value: false },
    active: { type: String, value: '' },
    showDot: { type: Boolean, value: false }
  },
  data: {
    selected: 0,
    hidden: false,
    list: [
      { pagePath: '/pages/home/index', text: '检索', icon: '/assets/tab-search.png', iconOn: '/assets/tab-search-on.png', glyph: 'search', key: 'search' },
      { pagePath: '/pages/searches/index', text: '线索', icon: '/assets/tab-clue.png', iconOn: '/assets/tab-clue-on.png', glyph: 'list', key: 'clue', dot: true },
      { pagePath: '/pages/shop/index', text: '跑腿', icon: '/assets/tab-orders.png', iconOn: '/assets/tab-orders-on.png', glyph: 'run', key: 'run' },
      { pagePath: '/pages/me/index', text: '我的', icon: '/assets/tab-me.png', iconOn: '/assets/tab-me-on.png', glyph: 'user', key: 'me' }
    ],
    design: [
      { pagePath: '/pages/home/index', text: '检索', glyph: 'search', key: 'search' },
      { pagePath: '/pages/searches/index', text: '线索', glyph: 'list', key: 'clue', dot: true },
      { pagePath: '/pages/shop/index', text: '跑腿', glyph: 'run', key: 'run' },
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
