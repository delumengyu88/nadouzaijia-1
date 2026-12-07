// 与后端 nadou.v3.files.parse_titles 同一套：空白、逗号、顿号、分号切开，去掉行首序号和书名号。
// 序号里的顿号要先剥掉，再把剩下的顿号当分隔。
var SPLIT = /[ \t\n\r\f\v\u00a0\u3000,，、;；]+/
var NUM_PAREN = /(^|[\s,，;；])[（(]\s*\d+\s*[）)]\s*/g
var NUM_MARK = /(^|[\s,，;；])\d+\s*[.、)）]\s*/g
var HEADERS = { '片名': 1, '节目名': 1, '节目名称': 1, '节目': 1, 'title': 1, 'name': 1, 'program': 1 }

function normalizeNumbers(text) {
  return String(text || '').replace(NUM_PAREN, '$1').replace(NUM_MARK, '$1')
}

function cleanTitle(raw) {
  var text = normalizeNumbers(raw).replace(/^\s+|\s+$/g, '')
  text = text.replace(/^[《》"'“”]+/, '').replace(/[《》"'“”]+$/, '')
  return text.replace(/^\s+|\s+$/g, '')
}

function splitTitles(text) {
  var parts = normalizeNumbers(text).split(SPLIT)
  var out = []
  var headerChecked = false
  parts.forEach(function (part) {
    var name = cleanTitle(part)
    if (!name) return
    if (!headerChecked) {
      headerChecked = true
      if (HEADERS[name.toLowerCase()]) return
    }
    if (out.indexOf(name) < 0) out.push(name)
  })
  return out.slice(0, 200)
}

module.exports = { splitTitles: splitTitles, cleanTitle: cleanTitle }
