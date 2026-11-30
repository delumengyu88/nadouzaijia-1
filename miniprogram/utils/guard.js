var state = require('../api/state')

function loggedIn() {
  return !!state.token()
}

function ensure() {
  if (loggedIn()) return true
  var pages = getCurrentPages()
  var open = pages.some(function (page) { return page.route === 'pages/login/index' })
  if (!open) wx.navigateTo({ url: '/pages/login/index' })
  return false
}

module.exports = { loggedIn: loggedIn, ensure: ensure }
