var HOME = '/pages/home/index'

Page({
  data: { top: 64 },
  onLoad: function () {
    var info = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync()
    var top = (info.statusBarHeight || 47) + 72
    this.setData({ top: top })
    var self = this
    this._timer = setTimeout(function () {
      self._timer = 0
      wx.switchTab({ url: HOME })
    }, 1800)
  },
  onUnload: function () {
    if (this._timer) clearTimeout(this._timer)
  }
})
