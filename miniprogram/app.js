var privacy = require('./utils/privacy')

App({
  globalData: {
    pricing: null
  },
  onLaunch: function () {
    if (typeof wx.onNeedPrivacyAuthorization === 'function') {
      wx.onNeedPrivacyAuthorization(function (resolve) {
        privacy.notify(resolve)
      })
    }
  }
})
