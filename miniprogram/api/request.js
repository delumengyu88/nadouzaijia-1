var config = require('../config')
var state = require('./state')

function makeError(message, extra) {
  var err = new Error(message || '服务暂不可用')
  extra = extra || {}
  err.code = extra.code || ''
  err.status = extra.status || 0
  err.payload = extra.payload || null
  return err
}

function messageFrom(body, status) {
  body = body || {}
  if (status === 401) return '请先登录'
  var message = body.message || body.detail
  if (message && typeof message !== 'string') return '请检查输入'
  return message || '服务暂不可用'
}

function fromResponse(res) {
  var body = res.data
  if (typeof body === 'string') {
    try { body = JSON.parse(body) } catch (err) { body = {} }
  }
  return makeError(messageFrom(body, res.statusCode), {
    code: (body && body.code) || '',
    status: res.statusCode,
    payload: body || null
  })
}

module.exports = function (path, data, options) {
  options = options || {}
  var url = config.apiUrl(path)
  if (!url) return Promise.reject(makeError('未配置服务地址'))
  var token = options.public ? '' : state.token()
  if (!options.public && !options.optionalAuth && !token) {
    return Promise.reject(makeError('请先登录', { code: 'unauthorized', status: 401 }))
  }
  var header = {}
  if (token) header.Authorization = 'Bearer ' + token
  if (options.header) {
    Object.keys(options.header).forEach(function (key) { header[key] = options.header[key] })
  }
  var method = options.method || 'GET'
  var payload = data
  if (!options.raw && (payload === undefined || payload === null)) payload = {}
  if (config.mode === 'mock') {
    var mocked = require('../mock/v3-orders').match(path, payload, options)
    if (mocked) return mocked
  }
  return new Promise(function (resolve, reject) {
    try {
      wx.request({
        url: url,
        method: method,
        timeout: options.timeout || 20000,
        data: payload,
        header: header,
        success: function (res) {
          if (res.statusCode === 401 && token) state.clearSession(token)
          if (options.readBody || options.exposeStatus) {
            if (options.exposeStatus) resolve({ statusCode: res.statusCode, data: res.data })
            else resolve(res.data === undefined || res.data === null ? {} : res.data)
            return
          }
          if (res.statusCode >= 200 && res.statusCode < 300) {
            resolve(res.data === undefined || res.data === null ? {} : res.data)
            return
          }
          reject(fromResponse(res))
        },
        fail: function () { reject(makeError('网络异常，请重试', { code: 'network' })) }
      })
    } catch (err) {
      reject(makeError('网络异常，请重试', { code: 'network' }))
    }
  })
}
