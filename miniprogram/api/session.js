var state = require('./state')
var request = require('./request')
var invite = require('../utils/invite')

function wxCode() {
  return new Promise(function (resolve, reject) {
    wx.login({
      timeout: 10000,
      success: function (res) {
        if (!res.code) reject(new Error('登录失败，请重试'))
        else resolve(res.code)
      },
      fail: function () { reject(new Error('登录失败，请重试')) }
    })
  })
}

function login() {
  return wxCode().then(function (code) {
    var data = { code: code }
    var inviter = invite.pending()
    if (inviter) data.inviter_uid = inviter
    return request('/api/v1/auth/wechat/login', data, { method: 'POST', public: true })
  }).then(function (body) {
    if (!body || typeof body.token !== 'string' || !body.token || body.token_type !== 'bearer') {
      throw new Error('登录失败，请重试')
    }
    state.setSession(body)
    invite.clear()
    return body.user || {}
  })
}

function me() {
  return request('/api/v1/auth/me')
}

module.exports = { login: login, wxCode: wxCode, me: me }
