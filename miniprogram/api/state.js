var KEY = 'nadou.session.v1'
var memory = null
var revision = 0

function read() {
  if (memory) return memory
  try { memory = wx.getStorageSync(KEY) || null } catch (err) { memory = null }
  return memory
}

function token() {
  var session = read()
  if (!session || !session.token) return ''
  if (session.expires_at && Date.parse(session.expires_at) <= Date.now()) return ''
  return session.token
}

function setSession(body) {
  memory = {
    token: body.token,
    expires_at: body.expires_at || '',
    user: body.user || {}
  }
  revision += 1
  try { wx.setStorageSync(KEY, memory) } catch (err) {}
}

function clearSession(expected) {
  var session = read()
  if (expected && session && session.token && session.token !== expected) return
  memory = null
  revision += 1
  try { wx.removeStorageSync(KEY) } catch (err) {}
}

function user() {
  var session = read()
  return session && session.user ? session.user : null
}

function sessionRevision() {
  return revision
}

module.exports = {
  token: token,
  setSession: setSession,
  clearSession: clearSession,
  user: user,
  sessionRevision: sessionRevision
}
