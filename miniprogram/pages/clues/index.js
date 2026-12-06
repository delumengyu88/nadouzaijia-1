Page({
  onLoad: function () {
    try { wx.setStorageSync('nadou.searchesFilter', 'unlocked') } catch (err) {}
    wx.switchTab({ url: '/pages/searches/index' })
  }
})
