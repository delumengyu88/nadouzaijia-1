// 下载文件统一命名：飞刀帮-YYYYMMDD-HHMM-类型.扩展名（下载那一刻，北京时间，精确到分钟）。
// 批量检索模板固定为 飞刀帮-节目名模板.xlsx，不带时间。
var PREFIX = '飞刀帮'

function pad(n) {
  return (n < 10 ? '0' : '') + n
}

function beijingStamp(date) {
  var t = (date ? date.getTime() : Date.now()) + 8 * 3600 * 1000
  var d = new Date(t)
  return d.getUTCFullYear() + pad(d.getUTCMonth() + 1) + pad(d.getUTCDate()) +
    '-' + pad(d.getUTCHours()) + pad(d.getUTCMinutes())
}

function downloadName(kind, ext, date) {
  return PREFIX + '-' + beijingStamp(date) + '-' + kind + '.' + ext
}

module.exports = { beijingStamp: beijingStamp, downloadName: downloadName }
