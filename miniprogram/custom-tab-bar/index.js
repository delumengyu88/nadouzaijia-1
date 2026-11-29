Component({
  data: {
    selected: 0,
    hidden: false,
    list: [
      { pagePath: '/pages/home/index', text: '找线索', icon: '/assets/tab-search.png', iconOn: '/assets/tab-search-on.png' },
      { pagePath: '/pages/shop/index', text: '豆铺', icon: '/assets/tab-bean.png', iconOn: '/assets/tab-bean-on.png' },
      { pagePath: '/pages/me/index', text: '我的', icon: '/assets/tab-me.png', iconOn: '/assets/tab-me-on.png' }
    ]
  },
  methods: {
    switchTab: function (e) {
      var path = e.currentTarget.dataset.path
      var index = Number(e.currentTarget.dataset.index)
      this.setData({ selected: index })
      wx.switchTab({ url: path })
    }
  }
})
