function isDevelop() {
  try {
    if (typeof wx.getAccountInfoSync !== 'function') return false
    var info = wx.getAccountInfoSync()
    var version = info && info.miniProgram && info.miniProgram.envVersion
    return version === 'develop'
  } catch (err) {
    return false
  }
}

module.exports = { isDevelop: isDevelop }
