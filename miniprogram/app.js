var privacy = require('./utils/privacy')
var invite = require('./utils/invite')

App({
  globalData: {
    pricing: null
  },
  onLaunch: function (options) {
    invite.capture(options && options.query)
    if (typeof wx.onNeedPrivacyAuthorization === 'function') {
      wx.onNeedPrivacyAuthorization(function (resolve) {
        privacy.notify(resolve)
      })
    }
  },
  onShow: function (options) {
    invite.capture(options && options.query)
  }
})
