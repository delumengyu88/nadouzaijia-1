var HOME = '/pages/home/index'

Page({
  onLoad: function () {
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
