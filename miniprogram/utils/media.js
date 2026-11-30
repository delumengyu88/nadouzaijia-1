var config = require('../config')
var state = require('../api/state')

function absolute(url) {
  if (!url) return ''
  if (/^https?:\/\//.test(url)) return url
  if (url.charAt(0) === '/') return config.apiUrl(url)
  return url
}

function needsAuth(url) {
  return url.indexOf('/api/') !== -1
}

function download(url) {
  var target = absolute(url)
  if (!target) return Promise.resolve('')
  if (!needsAuth(target)) return Promise.resolve(target)
  var token = state.token()
  return new Promise(function (resolve) {
    wx.downloadFile({
      url: target,
      header: token ? { Authorization: 'Bearer ' + token } : {},
      success: function (res) {
        if (res.statusCode >= 200 && res.statusCode < 300 && res.tempFilePath) resolve(res.tempFilePath)
        else resolve('')
      },
      fail: function () { resolve('') }
    })
  })
}

function openDoc(url, fileType) {
  return download(url).then(function (path) {
    if (!path) throw new Error('文件暂时无法打开')
    return new Promise(function (resolve, reject) {
      wx.openDocument({
        filePath: path,
        fileType: fileType || '',
        showMenu: true,
        success: function () { resolve() },
        fail: function () { reject(new Error('文件暂时无法打开')) }
      })
    })
  })
}

module.exports = { absolute: absolute, download: download, openDoc: openDoc }
