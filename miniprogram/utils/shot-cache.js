var view = require('./view')

// 截图缓存：同一张图后端每次签名参数都不同（或 downloadFile 每次给新的临时路径），
// 键用「平台行 id + 清晰/模糊 + 去掉签名参数的地址」，重新拉取结果时沿用已经显示的那张，不再重下、不再换地址。
// 对象存储签名链接的查询参数都以 q- 开头（q-sign-algorithm、q-signature、q-ak…）；variant 这类业务参数保留。
var SIGN_PARAM = /^(q-|x-amz-|signature$|expires$|ossaccesskeyid$)/i

function stableUrl(url) {
  var text = String(url || '')
  var at = text.indexOf('?')
  if (at < 0) return text
  var kept = text.slice(at + 1).split('&').filter(function (pair) {
    var name = pair.split('=')[0]
    return pair && !SIGN_PARAM.test(name)
  })
  return text.slice(0, at) + (kept.length ? '?' + kept.join('&') : '')
}

function shotKey(row) {
  var source = view.shotSource(row)
  if (!row || !row.listing_id || !source) return ''
  return row.listing_id + '|' + (row.unlocked ? 'shot' : 'blur') + '|' + stableUrl(source)
}

module.exports = { stableUrl: stableUrl, shotKey: shotKey }
