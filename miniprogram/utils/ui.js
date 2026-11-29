var view = require('./view')

function tell(title) {
  var text = String(title || '请稍后再试')
  if (text.length <= 14) wx.showToast({ title: text, icon: 'none' })
  else wx.showModal({ title: '提示', content: text, showCancel: false })
}

function fail(error) {
  tell(view.messageOf(error))
}

function loading(on) {
  if (on) wx.showLoading({ title: '请稍候', mask: true })
  else wx.hideLoading({ noConflict: true })
}

module.exports = { tell: tell, fail: fail, loading: loading }
