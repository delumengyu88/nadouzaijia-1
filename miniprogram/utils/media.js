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

function headerOf(res, name) {
  var headers = (res && (res.header || res.headers)) || {}
  var want = String(name || '').toLowerCase()
  var key
  for (key in headers) {
    if (Object.prototype.hasOwnProperty.call(headers, key) && String(key).toLowerCase() === want) {
      return headers[key]
    }
  }
  return ''
}

function isImageType(value) {
  var ct = String(value || '').split(';')[0].trim().toLowerCase()
  return !ct || ct.indexOf('image/') === 0
}

function looksLikeImage(url) {
  return /\/image(\?|$)/.test(url) || /variant=(shot|blur)/.test(url)
}

// 指定了文件名时，下载到 USER_DATA_PATH/文件名，这样打开和转发时显示统一的文件名。
// 同名旧文件先删掉，避免 downloadFile 因文件已存在而失败。
function namedPath(fileName) {
  if (!fileName) return ''
  var path = wx.env.USER_DATA_PATH + '/' + fileName
  try { wx.getFileSystemManager().unlinkSync(path) } catch (e) {}
  return path
}

function download(url, fileName) {
  var target = absolute(url)
  if (!target) return Promise.resolve('')
  if (!needsAuth(target)) return Promise.resolve(target)
  var token = state.token()
  return new Promise(function (resolve) {
    var opts = {
      url: target,
      header: token ? { Authorization: 'Bearer ' + token } : {},
      success: function (res) {
        var path = res.filePath || res.tempFilePath
        if (!(res.statusCode >= 200 && res.statusCode < 300 && path)) {
          resolve('')
          return
        }
        if (looksLikeImage(target) && !isImageType(headerOf(res, 'content-type'))) {
          resolve('')
          return
        }
        resolve(path)
      },
      fail: function () { resolve('') }
    }
    var local = namedPath(fileName)
    if (local) opts.filePath = local
    wx.downloadFile(opts)
  })
}

function openDoc(url, fileType, fileName) {
  return download(url, fileName).then(function (path) {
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
