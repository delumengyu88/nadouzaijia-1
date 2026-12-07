var state = require('./state')
var request = require('./request')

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
    return request('/api/v1/auth/wechat/login', { code: code }, { method: 'POST', public: true })
  }).then(function (body) {
    if (!body || typeof body.token !== 'string' || !body.token || body.token_type !== 'bearer') {
      throw new Error('登录失败，请重试')
    }
    state.setSession(body)
    return body.user || {}
  })
}

function me() {
  return request('/api/v1/auth/me')
}

function acceptanceLogin(code) {
  return request('/api/v1/auth/acceptance-login', { code: code }, { method: 'POST', public: true }).then(function (body) {
    if (!body || typeof body.token !== 'string' || !body.token) {
      throw new Error('测试登录没有打开')
    }
    state.setSession(body)
    return body.user || {}
  })
}

module.exports = { login: login, wxCode: wxCode, me: me, acceptanceLogin: acceptanceLogin }
