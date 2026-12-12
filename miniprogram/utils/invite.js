// 邀请好友（4.0.10）：分享卡片带来的邀请人先存本机，第一次登录时随登录请求交给服务端绑定。
// 服务端只在「这次登录新建了账号」时才绑定，老用户登录不会被补绑，所以这里不用判断新老。
var KEY = 'nadou.pendingInviter'
var PATTERN = /^SENH\d{1,9}$/i

function normalize(value) {
  var text = String(value || '').trim().toUpperCase()
  return PATTERN.test(text) ? text : ''
}

function capture(query) {
  var found = normalize(query && query.inviter)
  if (!found) return ''
  try { wx.setStorageSync(KEY, found) } catch (err) {}
  return found
}

function pending() {
  try { return normalize(wx.getStorageSync(KEY)) } catch (err) { return '' }
}

function clear() {
  try { wx.removeStorageSync(KEY) } catch (err) {}
}

module.exports = { capture: capture, pending: pending, clear: clear, normalize: normalize }
