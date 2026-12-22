var fs = require('fs')
var path = require('path')
var cp = require('child_process')

var repo = path.join(__dirname, '..')
var root = path.join(repo, 'miniprogram')
var failed = false

function fail(message) {
  console.error(message)
  failed = true
}

function walk(dir, out) {
  fs.readdirSync(dir).forEach(function (name) {
    var full = path.join(dir, name)
    if (fs.statSync(full).isDirectory()) walk(full, out)
    else out.push(full)
  })
  return out
}

var banned = ['待确认', '疑似命中', '确认命中', '别名', '匹配方式', '命中类型', '顺延', 'VIP 结束后生效', '13800002610']
walk(root, []).forEach(function (file) {
  if (['.png', '.webp'].indexOf(path.extname(file)) !== -1) return
  var text = fs.readFileSync(file, 'utf8')
  var rel = path.relative(root, file)
  banned.forEach(function (word) {
    if (text.indexOf(word) !== -1) fail('banned string ' + word + ' in ' + rel)
  })
  if (path.extname(file) === '.json') {
    try { JSON.parse(text) } catch (err) { fail('invalid json ' + rel + ': ' + err.message) }
  }
  if (path.extname(file) === '.js') {
    var check = cp.spawnSync(process.execPath, ['--check', file], { encoding: 'utf8' })
    if (check.status !== 0) fail((check.stderr || check.stdout || 'syntax error') + ' in ' + rel)
  }
})

function readJson(rel) {
  return JSON.parse(fs.readFileSync(path.join(root, rel), 'utf8'))
}

var frontendStopWords = readJson('stop-words.json')
if (JSON.stringify(require(path.join(root, 'stop-words.js'))) !== JSON.stringify(frontendStopWords)) {
  fail('miniprogram/stop-words.js must match stop-words.json')
}
// 小程序运行时 require 只能加载 .js，加载 .json 会白屏。
;(function scan(dir) {
  fs.readdirSync(dir, { withFileTypes: true }).forEach(function (e) {
    var p = path.join(dir, e.name)
    if (e.isDirectory()) return scan(p)
    if (/\.js$/.test(e.name) && /require\(\s*['"][^'"]+\.json['"]\s*\)/.test(fs.readFileSync(p, 'utf8'))) {
      fail('mini program must not require .json: ' + path.relative(root, p))
    }
  })
})(root)
var backendStopWords = JSON.parse(fs.readFileSync(path.join(repo, 'src/nadou/stop_words.json'), 'utf8'))
if (JSON.stringify(frontendStopWords) !== JSON.stringify(backendStopWords)) {
  fail('miniprogram stop words must exactly match backend defaults')
}

var packageBytes = walk(root, []).reduce(function (sum, file) { return sum + fs.statSync(file).size }, 0)
console.log('Main package source bytes: ' + packageBytes)
if (packageBytes >= 2 * 1024 * 1024) fail('main package must be below 2 MB')
var app = readJson('app.json')
var project = readJson('project.config.json')
if (project.appid !== 'touristappid') fail('appid is ' + project.appid)
var rootVal = project.miniprogramRoot
var rootOk = rootVal === undefined || rootVal === '' || rootVal === '.' || rootVal === './'
if (!rootOk) fail('miniprogramRoot is not the directory that contains app.json: ' + rootVal)
var resolvedRoot = path.resolve(root, rootVal || '.')
if (!fs.existsSync(path.join(resolvedRoot, 'app.json'))) fail('miniprogramRoot does not contain app.json')

var exts = ['.js', '.json', '.wxml', '.wxss']
function quad(rel) {
  exts.forEach(function (ext) {
    var file = path.join(root, rel + ext)
    if (!fs.existsSync(file)) fail('missing ' + rel + ext)
  })
}
app.pages.forEach(quad)
if ((app.tabBar.list || []).map(function (item) { return item.text }).join('/') !== '线索/检索/我的') {
  fail('tab bar texts changed')
}
app.tabBar.list.forEach(function (item) {
  quad(item.pagePath)
  ;['iconPath', 'selectedIconPath'].forEach(function (key) {
    if (!item[key] || !fs.existsSync(path.join(root, item[key]))) fail('missing tab icon ' + item[key])
  })
})
if (app.tabBar.custom) quad('custom-tab-bar/index')

function ruleBody(css, selector) {
  var text = css.replace(/\/\*[\s\S]*?\*\//g, '').replace(/@import[^;]+;/g, '')
  var i = 0
  while (i < text.length) {
    var open = text.indexOf('{', i)
    if (open < 0) return ''
    var sel = text.slice(i, open).replace(/\s+/g, ' ').trim()
    var close = text.indexOf('}', open)
    if (close < 0) return ''
    var matched = sel.split(',').some(function (part) { return part.trim() === selector })
    if (matched) return text.slice(open + 1, close)
    i = close + 1
  }
  return ''
}
function declMap(body) {
  var map = {}
  body.split(';').forEach(function (part) {
    var idx = part.indexOf(':')
    if (idx < 0) return
    var key = part.slice(0, idx).trim()
    var val = part.slice(idx + 1).trim().replace(/\s+/g, ' ')
    if (key) map[key] = val
  })
  return map
}
function pngSize(file) {
  var buf = fs.readFileSync(file)
  var sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])
  if (buf.length < 24 || !buf.slice(0, 8).equals(sig)) return null
  return { width: buf.readUInt32BE(16), height: buf.readUInt32BE(20) }
}
var tabCss = fs.readFileSync(path.join(root, 'custom-tab-bar/index.wxss'), 'utf8')
var barRule = declMap(ruleBody(tabCss, '.bar'))
var itemRule = declMap(ruleBody(tabCss, '.item'))
var iconRule = declMap(ruleBody(tabCss, '.icon'))
var labelRule = declMap(ruleBody(tabCss, '.label'))
var labelOnRule = declMap(ruleBody(tabCss, '.label.on'))
if (barRule['box-sizing'] !== 'border-box') fail('tab bar must set box-sizing:border-box')
if ((barRule.height || '').indexOf('var(--size-tabbar)') === -1) {
  fail('tab bar height must use the tabbar size token, got ' + barRule.height)
}
if (barRule['padding-bottom'] !== 'env(safe-area-inset-bottom)') {
  fail('tab bar padding-bottom must be the safe area, got ' + barRule['padding-bottom'])
}
if (itemRule['flex-direction'] !== 'column') fail('tab icon must sit above the label')
if (itemRule['align-items'] !== 'center') {
  fail('tab icon and label must be centered in the content area')
}
if ((itemRule.height || '').indexOf('var(--size-nav)') === -1) {
  fail('tab item content height must use the nav size token, got ' + itemRule.height)
}
if (labelRule['flex-shrink'] !== '0') fail('tab label must not shrink')
if (labelRule['font-size'] !== 'var(--font-size-caption)') fail('tab label must use the caption size token')
if (labelRule.color !== 'var(--color-text-placeholder)') fail('tab label must use the placeholder color token')
if (labelOnRule.color !== 'var(--color-brand-primary)') fail('tab selected color must use the brand token')
var tabWxml = fs.readFileSync(path.join(root, 'custom-tab-bar/index.wxml'), 'utf8')
var iconAt = tabWxml.indexOf('xl-icon')
var textAt = tabWxml.indexOf('<text')
if (iconAt < 0 || textAt < 0 || iconAt > textAt) fail('tab icon must be above the label in wxml')
var tabJs = fs.readFileSync(path.join(root, 'custom-tab-bar/index.js'), 'utf8')
if (tabJs.indexOf('线索') === -1 || tabJs.indexOf('检索') === -1 || tabJs.indexOf('我的') === -1 || tabJs.indexOf('fab: true') === -1 || tabJs.indexOf('豆铺') !== -1) {
  fail('custom tab bar must be 线索/检索/我的 with the raised search button')
}
var iconSpecs = []
var iconSpecRe = /icon(?:On)?:\s*'([^']+)'/g
var iconSpec
while ((iconSpec = iconSpecRe.exec(tabJs))) iconSpecs.push(iconSpec[1])
var expectedIcons = (app.tabBar.list || []).length * 2
if (iconSpecs.length !== expectedIcons) fail('custom tab bar must reference ' + expectedIcons + ' icon files, got ' + iconSpecs.length)
iconSpecs.forEach(function (spec) {
  var file = path.join(root, spec.replace(/^\//, ''))
  if (!fs.existsSync(file)) {
    fail('missing custom tab icon ' + spec)
    return
  }
  var size = pngSize(file)
  if (!size || size.width < 24 || size.height < 24 || size.width !== size.height) {
    fail('custom tab icon must be a square png at least 24px: ' + spec)
  }
})
var appCss = fs.readFileSync(path.join(root, 'app.wxss'), 'utf8')
var tabPageRule = declMap(ruleBody(appCss, '.tab-page'))
if (tabPageRule['box-sizing'] !== 'border-box') fail('tab page must keep border-box')
if (tabPageRule['padding-bottom'] !== 'calc(var(--size-tabbar) + var(--size-tabbar-fab-rise) + env(safe-area-inset-bottom))') {
  fail('tab page bottom space must clear the tab bar, its rise and the safe area once, got ' + tabPageRule['padding-bottom'])
}
if (app.sitemapLocation && !fs.existsSync(path.join(root, app.sitemapLocation))) fail('missing sitemap')

function resolveComponent(fromFile, spec) {
  if (spec.indexOf('plugin://') === 0) return null
  if (spec.charAt(0) === '/') return path.join(root, spec)
  return path.resolve(path.dirname(fromFile), spec)
}
walk(root, []).forEach(function (file) {
  if (path.extname(file) !== '.json') return
  var data = JSON.parse(fs.readFileSync(file, 'utf8'))
  var comps = data.usingComponents || {}
  Object.keys(comps).forEach(function (name) {
    var target = resolveComponent(file, comps[name])
    if (!target) return
    if (!fs.existsSync(target + '.js') && !fs.existsSync(target + '.json')) {
      fail('usingComponents ' + name + ' in ' + path.relative(root, file) + ' -> ' + comps[name])
    }
  })
})

var WXML_TAGS = {
  view: 1, text: 1, button: 1, image: 1, input: 1, textarea: 1, block: 1,
  'scroll-view': 1, navigator: 1, form: 1, label: 1, icon: 1, progress: 1,
  checkbox: 1, radio: 1, slider: 1, switch: 1, picker: 1, canvas: 1, video: 1,
  'cover-view': 1, 'cover-image': 1, 'rich-text': 1, slot: 1, template: 1,
  wxs: 1, import: 1, include: 1, camera: 1, map: 1, 'web-view': 1, audio: 1,
  'swiper': 1, 'swiper-item': 1, 'movable-view': 1, 'movable-area': 1,
  'official-account': 1, 'open-data': 1, ad: 1, page: 1, 'root-portal': 1
}
var VOID_TAGS = { input: 1, image: 1, import: 1, include: 1, progress: 1, checkbox: 1, radio: 1, slider: 1, switch: 1, camera: 1, icon: 1, wxs: 1 }

function checkWxml(file, text) {
  var rel = path.relative(root, file)
  var known = Object.assign({}, WXML_TAGS)
  var jsonFile = file.replace(/\.wxml$/, '.json')
  if (fs.existsSync(jsonFile)) {
    var conf = JSON.parse(fs.readFileSync(jsonFile, 'utf8'))
    Object.keys(conf.usingComponents || {}).forEach(function (name) { known[name] = 1 })
  }
  var i = 0
  var stack = [{ name: '#root', ifChain: false }]
  function tagEnd(from) {
    var quote = ''
    for (var p = from; p < text.length; p++) {
      var ch = text.charAt(p)
      if (quote) {
        if (ch === quote) quote = ''
        continue
      }
      if (ch === '"' || ch === "'") { quote = ch; continue }
      if (ch === '>') return p
    }
    return -1
  }
  function attrsOf(raw) {
    var attrs = {}
    var re = /([:@A-Za-z_][\w:.-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g
    var m
    while ((m = re.exec(raw))) attrs[m[1]] = m[2] || m[3] || m[4] || ''
    return attrs
  }
  while (i < text.length) {
    if (text.slice(i, i + 4) === '<!--') {
      var c = text.indexOf('-->', i)
      i = c < 0 ? text.length : c + 3
      continue
    }
    if (text.charAt(i) !== '<') { i++; continue }
    if (text.slice(i, i + 2) === '</') {
      var end = text.indexOf('>', i)
      var name = text.slice(i + 2, end).trim().split(/\s/)[0]
      var top = stack.pop()
      if (!top || top.name !== name) fail(rel + ': closing ' + name + ' does not match ' + (top && top.name))
      i = end + 1
      continue
    }
    var endPos = tagEnd(i + 1)
    if (endPos < 0) { fail(rel + ': unclosed tag'); break }
    var raw = text.slice(i + 1, endPos).replace(/\/\s*$/, '')
    var self = /\/\s*>$/.test(text.slice(i, endPos + 1))
    var name = raw.trim().split(/\s/)[0]
    if (!known[name]) fail(rel + ': unknown tag <' + name + '>')
    var attrs = attrsOf(raw.slice(name.length))
    ;['wx:if', 'wx:elif', 'wx:for'].forEach(function (key) {
      if (attrs[key] !== undefined && attrs[key].indexOf('{{') === -1) fail(rel + ': ' + key + ' needs {{ }}')
    })
    if (attrs['wx:for'] !== undefined && attrs['wx:key'] === undefined) {
      fail(rel + ': wx:for without wx:key')
    }
    if (name === 'image' && attrs.src && attrs.src.indexOf('{{') === -1) {
      var img = attrs.src.charAt(0) === '/'
        ? path.join(root, attrs.src)
        : path.resolve(path.dirname(file), attrs.src)
      if (!fs.existsSync(img)) fail(rel + ': missing image ' + attrs.src)
    }
    ;['bindtap', 'catchtap', 'bindinput', 'bindsubmit'].forEach(function (key) {
      if (attrs[key] !== undefined && !/^[A-Za-z_][\w$]*$/.test(attrs[key])) fail(rel + ': bad ' + key + '=' + attrs[key])
    })
    var parent = stack[stack.length - 1]
    var chain = !!(attrs['wx:if'] || attrs['wx:elif'] || Object.prototype.hasOwnProperty.call(attrs, 'wx:else'))
    if ((attrs['wx:elif'] || Object.prototype.hasOwnProperty.call(attrs, 'wx:else')) && !parent.ifChain) {
      fail(rel + ': ' + name + ' has wx:elif/wx:else without wx:if')
    }
    parent.ifChain = !!(attrs['wx:if'] || attrs['wx:elif'])
    if (!self && !VOID_TAGS[name]) stack.push({ name: name, ifChain: false })
    if (!chain && !attrs['wx:if']) parent.ifChain = parent.ifChain && chain ? parent.ifChain : (attrs['wx:if'] || attrs['wx:elif'] ? true : false)
    i = endPos + 1
  }
  if (stack.length !== 1) {
    fail(rel + ': unbalanced tags, still open ' + stack.map(function (n) { return n.name }).join(' > '))
  }
}

function checkWxss(file, text) {
  var rel = path.relative(root, file)
  var css = text.replace(/\/\*[\s\S]*?\*\//g, '')
  if (/(^|[,{}\n])\s*\*(?=\s|[,.{:#\[]|$)/.test(css)) fail(rel + ': universal selector is not valid in wxss')
  if (/:nth-|::placeholder|::selection/.test(css)) {
    fail(rel + ': unsupported wxss selector')
  }
  var re = /@import\s+(?:url\(\s*)?['"]([^'"]+)['"]\s*\)?\s*;/g
  var m
  while ((m = re.exec(css))) {
    var spec = m[1]
    if (spec.indexOf('http') === 0 || spec.charAt(0) === '/' || spec.slice(-5) !== '.wxss') {
      fail(rel + ': unsupported @import ' + spec)
      continue
    }
    if (!fs.existsSync(path.resolve(path.dirname(file), spec))) fail(rel + ': missing @import ' + spec)
  }
}

walk(root, []).forEach(function (file) {
  if (path.extname(file) === '.wxml') checkWxml(file, fs.readFileSync(file, 'utf8'))
  if (path.extname(file) === '.wxss') checkWxss(file, fs.readFileSync(file, 'utf8'))
})

var queue = []
global.setTimeout = function (fn) { queue.push(fn); return queue.length }
global.setInterval = function () { return 0 }
global.clearInterval = function () {}
global.clearTimeout = function () {}
function flush() {
  var batch = queue.splice(0, queue.length)
  batch.forEach(function (fn) { fn() })
}

var storage = {}
global.wx = {
  getStorageSync: function (key) { return storage[key] },
  setStorageSync: function (key, value) { storage[key] = value },
  removeStorageSync: function (key) { delete storage[key] },
  getSystemInfoSync: function () { return { statusBarHeight: 44, windowWidth: 390, windowHeight: 844, safeArea: { bottom: 844 } } },
  getMenuButtonBoundingClientRect: function () { return { top: 48, bottom: 80, height: 32, width: 87, left: 296, right: 383 } },
  showToast: function () {},
  showModal: function (opt) { if (opt && opt.success) opt.success({ confirm: true }) },
  navigateTo: function () {},
  redirectTo: function () {},
  switchTab: function () {},
  navigateBack: function () {},
  login: function (opts) { opts.success({ code: 'check-code' }) },
  request: function (opts) { opts.success({ statusCode: 200, data: {
    token: 'check-token', token_type: 'bearer', expires_at: new Date(Date.now() + 86400000).toISOString(),
    user: { id: 'check-user', tier: 'free' }
  } }) },
  chooseMessageFile: function () {},
  getFileSystemManager: function () { return { writeFile: function (opt) { if (opt && opt.success) opt.success() } } },
  env: { USER_DATA_PATH: '/tmp' },
  openDocument: function () {},
  saveImageToPhotosAlbum: function (opt) { if (opt && opt.success) opt.success() },
  stopPullDownRefresh: function () {},
  hideTabBar: function () {
    if (!wx._tabBarLog) wx._tabBarLog = []
    wx._tabBarLog.push('hide')
  },
  showTabBar: function () {
    if (!wx._tabBarLog) wx._tabBarLog = []
    wx._tabBarLog.push('show')
  }
}
global.getApp = function () {
  if (!global.__app) global.__app = { globalData: {} }
  if (!global.__app.globalData) global.__app.globalData = {}
  return global.__app
}
global.App = function (def) { global.__app = def }
global.Component = function (def) { global.__component = def }
global.getCurrentPages = function () { return [{}, {}] }

var defaults = require(path.join(root, 'config'))
if (defaults.mode !== 'live' || defaults.trialMode !== false || defaults.calibrating !== false ||
  defaults.virtualPayment !== true || defaults.diamondPayment !== true || defaults.liveOneYuanTest !== false) {
  fail('release defaults must be live, real virtual payment on, ¥1 tier on, calibrating and test SKU off')
}
if (defaults.apiBase !== 'https://nadou.youroem.cn') fail('production apiBase is ' + defaults.apiBase)
if (defaults.apiUrl('/api/healthz') !== 'https://nadou.youroem.cn/api/healthz') {
  fail('apiUrl must join the production root')
}

var productionHost = 'nadou.youroem.cn'
var hostHits = []
walk(root, []).forEach(function (file) {
  var ext = path.extname(file)
  if (['.js', '.json', '.wxml', '.wxss', '.md'].indexOf(ext) === -1) return
  var rel = path.relative(root, file)
  var text = fs.readFileSync(file, 'utf8')
  if (rel !== 'README.md' && text.indexOf('inadol.com') !== -1) {
    fail('inadol.com must not be requested by the mini program: ' + rel)
  }
  if (ext !== '.js') return
  var from = 0
  var at = text.indexOf(productionHost, from)
  while (at !== -1) {
    hostHits.push(rel)
    from = at + productionHost.length
    at = text.indexOf(productionHost, from)
  }
})
if (hostHits.length !== 1 || hostHits[0] !== 'config.js') {
  fail('production API host must be written once in config.js, found: ' + hostHits.join(', '))
}
var miniReadme = fs.readFileSync(path.join(root, 'README.md'), 'utf8')
if (miniReadme.replace(/`/g, '').indexOf('inadol.com 在备案下来之前不可用于小程序') === -1) {
  fail('miniprogram README must say inadol.com cannot be used before ICP filing')
}

// A copied local development override cannot enable demo data or another API host in an uploaded build.
var configSource = fs.readFileSync(path.join(root, 'config.js'), 'utf8')
;['develop', 'trial', 'release', 'unknown'].forEach(function (version) {
  var scope = { module: {}, wx: { getAccountInfoSync: function () { return { miniProgram: { envVersion: version } } } },
    require: function () { return { mode: 'mock', apiBase: 'https://example.invalid' } } }
  require('vm').runInNewContext(configSource, scope)
  var published = version !== 'develop'
  if (scope.module.exports.mode !== (published ? 'live' : 'mock')) fail('incorrect data source for ' + version)
  var expectedBase = published ? 'https://nadou.youroem.cn' : 'https://example.invalid'
  if (scope.module.exports.apiBase !== expectedBase) fail('incorrect apiBase for ' + version)
  if (scope.module.exports.apiUrl('/api/v1/auth/me') !== expectedBase + '/api/v1/auth/me') {
    fail('apiUrl did not follow apiBase for ' + version)
  }
})


var defs = {}
var currentRel = ''
global.Page = function (def) { defs[currentRel] = def }
app.pages.forEach(function (rel) {
  currentRel = rel
  require(path.join(root, rel + '.js'))
})
require(path.join(root, 'app.js'))
require(path.join(root, 'custom-tab-bar/index.js'))
var renderedTabs = global.__component.data.list
app.tabBar.list.forEach(function (item, index) {
  var tab = renderedTabs[index]
  if (!tab || tab.pagePath !== '/' + item.pagePath || tab.text !== item.text ||
      tab.icon !== '/' + item.iconPath || tab.iconOn !== '/' + item.selectedIconPath) {
    fail('rendered tab label, route and icons must match app.json for ' + item.text)
  }
})
app.pages.forEach(function (rel) {
  if (!defs[rel]) fail('page did not register ' + rel)
})

var view = require(path.join(root, 'utils/view'))
if (view.yuan(18000) !== '180' || view.yuan(50000) !== '500' || view.yuanLabel(72000) !== '¥720') {
  fail('yuan formatting')
}
if (view.discountText(1) !== '原价' || view.discountText(0.8) !== '8折' || view.discountText(0.5) !== '5折') {
  fail('discount labels')
}
if (view.monthDay('2026-11-01') !== '11月1日') fail('month day')
var masked = view.splitMask('XXXX IPTV')
if (!masked.masked || masked.mask !== 'XXXX' || masked.rest !== ' IPTV') fail('mask split')
var sample = view.presentSearch({
  search_id: 's1',
  results: [
    { query: '狂飙', hit: true, programs: [{
      program_name: '狂飙', match: 'exact', unlocked: false, platform_count: 1,
      listings: [{ listing_id: 'a', platform_label: 'XXXX有线', platform_type: '有线', period: '近3个月内', thumb_url: '/api/v3/listings/a/image?variant=blur' }]
    }]},
    { query: '没有', hit: false, programs: [] }
  ]
}, { historical: true })
if (!sample.historical || sample.single || sample.empty || sample.misses[0] !== '没有' || sample.programs[0].listings[0].rest !== '有线') {
  fail('search presentation')
}
var lockedRow = sample.programs[0].listings[0]
var lockedText = JSON.stringify(lockedRow)
if (lockedRow.unlocked || lockedRow.thumb_url.indexOf('variant=blur') === -1 || lockedRow.image_url ||
    lockedText.indexOf('variant=shot') !== -1 || lockedText.indexOf('land-') !== -1) {
  fail('locked listing must keep only the server blur thumb')
}
var opened = view.presentSearch({
  results: [{ query: '人民的名义', hit: true, programs: [{
    program_name: '人民的名义', program_title: '人民的名义', match: 'exact', unlocked: true,
    listings: [{
      listing_id: 'b', platform_name: '湖南联通', platform_type: '有线',
      thumb_url: '/api/v3/listings/b/image?variant=blur',
      image_url: '/api/v3/listings/b/image?variant=shot'
    }]
  }]}]
}, {})
var openRow = opened.programs[0].listings[0]
if (!openRow.unlocked || openRow.rest !== '湖南联通' || openRow.image_url.indexOf('variant=shot') === -1 ||
    openRow.thumb_url || view.shotSource(openRow).indexOf('variant=shot') === -1) {
  fail('unlocked listing must show the clear shot, not the blur thumb')
}
var bare = view.decorateListing({ listing_id: 'c', platform_name: '陕西移动', thumb_url: '/api/v3/listings/c/image?variant=blur' }, { unlocked: true, program_name: '甲' })
if (!bare.missingShot || bare.image_url || view.shotSource(bare)) fail('unlocked row without a clear shot stays empty')
if (view.shotSource(lockedRow).indexOf('variant=blur') === -1) fail('locked shot source is the blur thumb')
if (view.listingShotUrl(openRow).indexOf('variant=shot') === -1) fail('list shot for an open row is the clear image')
if (view.listingShotUrl(lockedRow).indexOf('variant=blur') === -1) fail('list shot for a locked row is the blur thumb')
if (view.listingShotUrl({ unlocked: true, image_url: '' })) fail('list shot stays empty when the row has no image')
var held = view.decorateListing({
  listing_id: 'h', platform_type: '有线', platform_label: 'XXXX有线',
  thumb_url: '/api/v3/media/placeholder-blur',
  image_url: '/api/v3/listings/h/image?variant=shot'
}, { unlocked: false, program_name: '甲' })
var heldText = JSON.stringify(held)
if (held.thumb_url || view.shotSource(held) || !held.missingShot || held.image_url ||
    heldText.indexOf('placeholder-blur') !== -1 || heldText.indexOf('variant=shot') !== -1) {
  fail('placeholder blur must not render as a locked image')
}
var heldEmpty = view.decorateListing({ listing_id: 'i', platform_type: '有线', thumb_url: '' }, { unlocked: false, program_name: '甲' })
if (heldEmpty.thumb_url || !heldEmpty.missingShot) fail('empty locked thumb stays a placeholder')
var lockCss = fs.readFileSync(path.join(root, 'app.wxss'), 'utf8')
if (lockCss.indexOf('blur(2.2px)') !== -1) fail('locked thumb must not add a CSS blur')
var lockWxml = fs.readFileSync(path.join(root, 'pages/lock-row.wxml'), 'utf8')
if (lockWxml.indexOf('截图补充中') === -1) fail('locked placeholder copy missing')
if (lockWxml.indexOf('暂无截图') === -1) fail('unlocked empty shot copy missing')
var mixed = view.presentSearch({
  results: [
    { query: '人民的名义', hit: true, programs: [
      { program_name: '人民的名义', match: 'exact', unlocked: false, listings: [
        { listing_id: 'e1', platform_type: '有线', platform_label: 'XXXX有线', period: '近3个月内', thumb_url: '/api/v3/listings/e1/image?variant=blur' }
      ]},
      { program_name: '人民的名义TV版', program_title: '人民的名义TV版', match: 'fuzzy', unlocked: false, listings: [
        { listing_id: 'f1', platform_name: '湖南联通', image_url: '/api/v3/listings/f1/image?variant=shot', thumb_url: '/api/v3/listings/f1/image?variant=blur' }
      ]},
      { program_name: '人民的名义 DVD', match: 'fuzzy', unlocked: true, listings: [
        { listing_id: 'f2', platform_name: '陕西移动', image_url: '/api/v3/listings/f2/image?variant=shot' }
      ]}
    ]},
    { query: '只有模糊', hit: true, programs: [
      { program_name: '只有模糊版', match: 'fuzzy', unlocked: false, listings: [
        { listing_id: 'g1', platform_type: '有线', thumb_url: '/api/v3/listings/g1/image?variant=blur' }
      ]}
    ]}
  ]
}, {})
var mixedText = JSON.stringify(mixed)
if (mixed.programs.length !== 1 || mixed.programs[0].program_name !== '人民的名义' ||
    mixed.listingTotal !== 1 || mixed.fuzzyListings !== 0 || mixed.empty ||
    mixed.misses.indexOf('只有模糊') < 0 || mixedText.indexOf('TV版') !== -1 ||
    mixedText.indexOf('湖南联通') !== -1 || mixedText.indexOf('variant=shot') !== -1) {
  fail('fuzzy programs must be hidden and fuzzy-only queries count as misses')
}
if (!view.samePlatformDiscount([
  { platform_key: 'p', program_name: '甲' },
  { platform_key: 'p', program_name: '乙' }
], 2)) fail('same platform discount')
if (view.samePlatformDiscount([
  { platform_key: 'p', program_name: '甲' },
  { platform_key: 'q', program_name: '乙' }
], 2)) fail('multi platform must stay full price')
var steps = view.evidenceSteps('accepted')
if (steps.refund || steps.steps[1].current !== true || steps.steps[0].done !== true) fail('progress steps')
if (!view.evidenceSteps('refunding').refund) fail('refund progress hides the date line')
if (view.messageOf({ code: 'network' }) !== '网络异常，请重试') fail('network copy')

var v3 = fs.readFileSync(path.join(root, 'api/v3.js'), 'utf8')
;['/api/v3/search', '/api/v3/unlock', '/api/v3/source/orders', '/api/v3/evidence/orders', '/api/v3/beans', '/api/v3/recharge/orders', 'search_id', 'client_os'].forEach(function (needle) {
  if (v3.indexOf(needle) === -1) fail('v3 client missing ' + needle)
})
if (v3.indexOf('TODO(api): 未使用的豆') !== -1 || v3.indexOf('requestBeanRefund') !== -1) {
  fail('unused gem refund must stay out of the v3 client')
}
if (v3.indexOf('/api/v3/clues/export') === -1 || v3.indexOf('function exportClues') === -1) {
  fail('clue export must call /api/v3/clues/export')
}
if (v3.indexOf('TODO(api): 线索记录整单下载') !== -1) fail('clue export must not stay a stub')
var searchesJs = fs.readFileSync(path.join(root, 'pages/searches/index.js'), 'utf8')
var searchesWxml = fs.readFileSync(path.join(root, 'pages/searches/index.wxml'), 'utf8')
if (searchesJs.indexOf('exportClues') === -1 || searchesWxml.indexOf('下载报告') === -1) {
  fail('clue records must download the real export')
}
var paySrc = fs.readFileSync(path.join(root, 'utils/pay.js'), 'utf8')
if (paySrc.indexOf('两端都走虚拟支付') === -1) fail('gem and membership must use virtual pay on both phones')
if (paySrc.indexOf('requestVirtualPayment') === -1 || paySrc.indexOf('requestPayment') === -1) {
  fail('pay client must follow wechat_pay and virtual_payment')
}

var removed = ['会员中心', '邀请码', '输入邀请码']
walk(root, []).forEach(function (file) {
  var ext = path.extname(file)
  if (['.wxml', '.js', '.wxss'].indexOf(ext) === -1) return
  var rel = path.relative(root, file)
  if (rel === 'config.js') return
  var body = fs.readFileSync(file, 'utf8')
  if (body.indexOf('低清') !== -1) fail('no user-facing 低清 in ' + rel)
  if (ext === '.wxml') {
    removed.forEach(function (word) {
      if (body.indexOf(word) !== -1) fail('old membership entry ' + word + ' in ' + rel)
    })
  }
})
var joined = app.pages.join('\n')
;['pages/home/index', 'pages/shop/index', 'pages/me/index', 'pages/login/index', 'pages/result/index', 'pages/listing/index', 'pages/beans/index', 'pages/service/index'].forEach(function (rel) {
  if (joined.indexOf(rel) === -1) fail('missing page ' + rel)
})
if (joined.indexOf('pages/member/index') === -1) fail('membership page must be registered')
if (/pages\/invite\/(?!index(?!\w))/.test(joined) || /pages\/invite-/.test(joined)) fail('only pages/invite/index (4.0.10 邀请好友得灵石) may be registered')
var memberPage = fs.readFileSync(path.join(root, 'pages/member/index.wxml'), 'utf8')
if (memberPage.indexOf('会员已停售') === -1) fail('member page must say membership is off sale')
if (memberPage.indexOf('pay-sheet') !== -1 || memberPage.indexOf('开通') !== -1) {
  fail('member page must not sell a tier')
}
var resultPage = fs.readFileSync(path.join(root, 'pages/result/index.wxml'), 'utf8')
if (resultPage.indexOf('开通会员') !== -1) fail('result page must not offer 开通会员')
if (resultPage.indexOf('灵石不足') === -1 || resultPage.indexOf('支付并解锁') === -1) {
  fail('result page must offer pay-and-unlock when beans are short')
}
var singleStart = resultPage.indexOf('<!-- result-single-start -->')
var singleEnd = resultPage.indexOf('<!-- result-single-end -->')
if (singleStart < 0 || singleEnd < singleStart) fail('result single block markers missing')
var singleBlock = resultPage.slice(singleStart, singleEnd)
if (singleBlock.indexOf('/assets/design/thumb') !== -1) {
  fail('locked result cards must use the backend blur thumb, not a local placeholder')
}
;['pages/result/index.wxml', 'pages/result/index.js', 'pages/searches/index.wxml', 'pages/searches/index.js'].forEach(function (rel) {
  var body = fs.readFileSync(path.join(root, rel), 'utf8')
  if (body.indexOf('/assets/design/thumb') !== -1) {
    fail(rel + ' must not use a local screenshot placeholder on real listings')
  }
})
if (/filter\s*:\s*blur/.test(singleBlock)) fail('result single block must not blur platform names')
var resultWxss = fs.readFileSync(path.join(root, 'pages/result/index.wxss'), 'utf8')
if (/filter\s*:\s*blur/.test(resultWxss)) fail('result page must not blur a platform name with filter')

var home = fs.readFileSync(path.join(root, 'pages/home/index.wxml'), 'utf8')
;['侵权线索', '免费先查', '100+ 平台定期更新', '三步拿证据', '免费检索', '解锁线索', '委托跑腿'].forEach(function (word) {
  if (home.indexOf(word) === -1) fail('home missing ' + word)
})
var homeJs = fs.readFileSync(path.join(root, 'pages/home/index.js'), 'utf8')
var searchBar = fs.readFileSync(path.join(root, 'components/search-bar/index.wxml'), 'utf8')
if (home.indexOf('readonly') === -1) fail('home search bar must be tap-only')
if (home.indexOf('value="{{keyword}}"') === -1) fail('home search bar must show the current draft')
if (/<search-bar[^>]*bindinput/.test(home) || /<search-bar[^>]*<input/.test(home)) {
  fail('home search bar must not be an input')
}
if (searchBar.indexOf('wx:if="{{!readonly}}"') === -1) fail('search-bar readonly mode must not render an input')
if (searchBar.indexOf('catchtap="onField"') === -1) fail('readonly search tap must be caught by a wrapper view')
if (searchBar.indexOf('pointer-events') !== -1) fail('search bar must not swallow taps with pointer-events')
var readonlyField = searchBar.split('wx:else')[0]
if (/<input\b/.test(readonlyField) || /disabled=/.test(readonlyField)) {
  fail('readonly search must not use a disabled input')
}
if (!/value="\{\{keywordInit\}\}"/.test(home)) fail('search sheet must set its initial value once')
var onInputAt = homeJs.indexOf('  onInput: function')
var openSearchAt = homeJs.indexOf('  openSearch: function')
if (onInputAt < 0 || openSearchAt < onInputAt) fail('home onInput missing')
var onInputBody = homeJs.slice(onInputAt, openSearchAt)
if (onInputBody.indexOf('setData') !== -1) fail('typing in 检索节目 must not setData')
if (onInputBody.indexOf('this._keyword') === -1) fail('search text must stay on the page instance')
if (homeJs.indexOf('keyword: text') === -1) fail('a draft from 再搜一次 must be shown on the top bar')
var closeAt = homeJs.indexOf('  closeSearch: function')
var clearAt = homeJs.indexOf('  clearRecent: function')
if (homeJs.slice(closeAt, clearAt).indexOf('keyword:') === -1) fail('closing the sheet must write the draft back once')
var goAt = homeJs.indexOf('  go: function')
var runAt = homeJs.indexOf('  run: function')
if (homeJs.slice(goAt, runAt).indexOf('keyword:') === -1) fail('confirming the search must write the draft back once')
var onShowAt = homeJs.indexOf('  onShow: function')
var dismissAt = homeJs.indexOf('  dismissOverlay: function')
if (homeJs.slice(onShowAt, dismissAt).indexOf('preloadRecent') === -1) {
  fail('recent searches must be loaded before the sheet opens')
}
var openedAt = homeJs.indexOf('  onSearchOpened: function')
if (homeJs.slice(openSearchAt, openedAt).indexOf('loadRecent') !== -1) {
  fail('opening search must not fetch recent searches after the sheet is shown')
}
if (homeJs.indexOf('keyboard-sheet') === -1) fail('both sheets must share the debounced keyboard handler')
var keyboardSheet = require(path.join(root, 'utils/keyboard-sheet.js'))
if (keyboardSheet.DEBOUNCE_MS < 50 || keyboardSheet.DEBOUNCE_MS > 80) {
  fail('keyboard debounce must stay between 50 and 80 ms')
}
if (keyboardSheet.settle(0, [120, 280, 336]) !== 336) fail('keyboard open must use the highest sample in the window')
if (keyboardSheet.settle(336, [380]) !== 336) fail('a small keyboard-height change must not move the sheet')
if (keyboardSheet.settle(336, [336, 0]) !== 0) fail('dismissing the keyboard must drop the sheet')
if (keyboardSheet.settle(336, [420]) === 336) fail('a large keyboard-height change must move the sheet')
if (keyboardSheet.lift(0) !== 0) fail('a closed keyboard must not add a gap')
if (keyboardSheet.lift(336) < 336 + keyboardSheet.THRESHOLD_PX) {
  fail('the sheet must leave enough room above the keyboard for the candidate bar')
}
var login = fs.readFileSync(path.join(root, 'pages/login/index.wxml'), 'utf8')
if (login.indexOf('微信一键登录') === -1 || login.indexOf('用户服务协议') === -1) fail('login copy')
var shop = fs.readFileSync(path.join(root, 'pages/shop/body.wxml'), 'utf8')
if (shop.indexOf('跑腿服务') === -1 || shop.indexOf('去选线索') === -1 || shop.indexOf('购买') === -1) fail('shop copy')
if (shop.indexOf('paybar') !== -1 || shop.indexOf('class="tier"') !== -1 || shop.indexOf('开通会员') !== -1) {
  fail('shop must not keep the floating pay bar, old tiers, or membership')
}
;['pages/shop/body.wxml', 'pages/member/index.wxml', 'pages/recharge/index.wxml'].forEach(function (rel) {
  var body = fs.readFileSync(path.join(root, rel), 'utf8')
  if (body.indexOf('我已阅读并同意') !== -1) fail(rel + ' must not keep the agree checkbox')
})
var paySheet = fs.readFileSync(path.join(root, 'components/pay-sheet/index.wxml'), 'utf8')
if (paySheet.indexOf('立即支付') === -1 || paySheet.indexOf('支付即表示同意') === -1) {
  fail('pay sheet must explain agreement and confirm with 立即支付')
}
if (shop.indexOf('豆') !== -1 || shop.indexOf('申请退还') !== -1 || shop.indexOf('不过期') !== -1) {
  fail('shop must sell 灵石 and must not offer an unused-gem refund')
}
if (shop.indexOf('核查疑似侵权内容的传播来源与渠道') === -1) fail('shop source card missing the channel line')
if (shop.indexOf('售后或退款事宜可联系客服核实办理') === -1) fail('shop source card missing the after-sales line')
if (shop.indexOf('查无来源不退') !== -1 || shop.indexOf('查不到来源') !== -1 || shop.indexOf('获取来源不退款') !== -1) {
  fail('shop source card must not keep the old no-refund line')
}
if (shop.indexOf('调度专人完成录屏公证并交付取证材料') === -1) fail('shop evidence card missing the delivery line')
if (shop.indexOf('sourceNext') === -1) fail('shop source card must show the half-price line')
if (shop.indexOf('evidenceRefund') === -1) fail('shop evidence refund must come from pricing')
if (shop.indexOf('全部长期有效') !== -1) fail('shop must not say 全部长期有效')
if (shop.indexOf('以协议为准') !== -1) fail('shop service cards must not say 以协议为准')
if (shop.indexOf('item.unit') !== -1 || shop.indexOf('合 ¥') !== -1) fail('shop packs must not show 合 ¥ per gem')
var shopLogic = require(path.join(root, 'pages/shop/logic.js'))
if (shopLogic.sourcePriceLine(19900) !== '单条 ¥199') fail('source price line: ' + shopLogic.sourcePriceLine(19900))
if (shopLogic.SOURCE_NEXT !== '同平台第 2 条起半价') fail('source second line changed')
var evidencePrices = shopLogic.evidencePriceLines([
  { id: 'h48', title: '48 小时内交付', amount_fen: 99900 },
  { id: 'w1', title: '一周内交付', amount_fen: 49900 }
])
if (evidencePrices.join('|') !== '一周内交付 ¥499|48 小时加急 ¥999') {
  fail('evidence price lines: ' + evidencePrices.join('|'))
}
if (shopLogic.evidenceRefundLine(20000) !== '因平台下架无法取证扣 ¥200 退余款，超时按档退差价') {
  fail('evidence refund line: ' + shopLogic.evidenceRefundLine(20000))
}
var shopLogicSrc = fs.readFileSync(path.join(root, 'pages/shop/logic.js'), 'utf8')
if (shopLogicSrc.indexOf('合 ¥') !== -1 || shopLogicSrc.indexOf("合 ") !== -1) fail('shop logic must not build 合 ¥ per gem')
if (shop.indexOf('position: fixed') !== -1 || shop.indexOf('position:fixed') !== -1) {
  fail('shop agree and freeze banner must stay in flow, above the pay bar')
}
var resultJs = fs.readFileSync(path.join(root, 'pages/result/index.js'), 'utf8')
if (resultJs.indexOf('canUnlock') === -1) fail('top-up unlock must include an already-unlocked program')
if (resultPage.indexOf('pack-unit') !== -1 || resultPage.indexOf('长期有效') !== -1 || resultPage.indexOf('合 ¥') !== -1) {
  fail('shortfall sheet must not show 合 ¥ or 长期有效')
}
if (resultJs.indexOf('合 ¥') !== -1 || resultJs.indexOf("合 ") !== -1) fail('result offers must not build a per-gem unit price')
var orderText = require(path.join(root, 'utils/order-text.js'))
var kept = orderText.title({
  kind: 'recharge',
  item_kind: 'pass',
  package_id: 'member',
  title: '会员',
  items: [{ kind: 'pass', title: '标准会员', days: 30 }]
})
if (kept.indexOf('标准') === -1) fail('member order title dropped the tier name: ' + kept)
var viewUtil = require(path.join(root, 'utils/view.js'))
if (!viewUtil.canUnlock({ unlocked: true, new_count: 2, listings: [] })) {
  fail('an unlocked program with new platforms must still be selectable')
}
var maskedIptv = viewUtil.decorateListing({
  listing_id: 'mask-iptv',
  unlocked: false,
  platform_label: '██电信超清',
  platform_type: 'IPTV',
  carrier: '电信',
  group: '电信',
  thumb_url: '/api/v3/listings/mask-iptv/image?variant=blur'
}, { program_name: '测', program_title: '测', unlocked: true })
if (maskedIptv.visible !== '电信超清 IPTV' || maskedIptv.blocks.length !== 2) {
  fail('locked carrier name keeps the tail and one block per place character: ' + maskedIptv.visible)
}
if (JSON.stringify(maskedIptv).indexOf('广东') !== -1) fail('locked row must not keep the place name')
if (!maskedIptv.paywall) fail('a new non-APP row on an unlocked program stays payable')
if (maskedIptv.dateText) fail('locked row must not carry a listing date')
if (String(maskedIptv.thumb_url).indexOf('/assets/') !== -1) fail('locked thumb must stay on the backend url')
var maskedOtt = viewUtil.decorateListing({
  listing_id: 'mask-ott',
  unlocked: false,
  platform_label: 'XXXX OTT',
  platform_type: 'OTT',
  carrier: '广电',
  group: 'OTT'
}, { program_name: '测', program_title: '测', unlocked: false })
if (maskedOtt.visible !== 'OTT') fail('a non-carrier operator must show only the type: ' + maskedOtt.visible)
if (maskedOtt.paywall) fail('a locked program is not a top-up row')
var maskedVendor = viewUtil.decorateListing({
  listing_id: 'mask-vendor',
  unlocked: false,
  platform_label: 'XXXX 厂商应用',
  platform_type: 'APP',
  carrier: '',
  group: '其他'
}, { program_name: '测', program_title: '测', unlocked: false })
if (maskedVendor.visible !== '厂商应用') fail('vendor apps stay 厂商应用: ' + maskedVendor.visible)
walk(root, []).forEach(function (file) {
  var ext = path.extname(file)
  if (ext !== '.wxml' && ext !== '.js') return
  var body = fs.readFileSync(file, 'utf8')
  if (body.indexOf('申请退还') !== -1 || body.indexOf('未使用的豆') !== -1 || body.indexOf('未使用的灵石') !== -1) {
    fail('unused gem refund copy in ' + path.relative(root, file))
  }
})
var listing = fs.readFileSync(path.join(root, 'pages/listing/index.wxml'), 'utf8')
if (listing.indexOf('同平台第 2 条起半价') === -1 || listing.indexOf('委托取证') === -1) fail('listing copy')
if (listing.indexOf('视频提供方来源') !== -1) fail('source card rule must use the 4.0.7 copy')

var screenCss = fs.readFileSync(path.join(root, 'app.wxss'), 'utf8')
var dockRule = screenCss.match(/\.dock-space\s*\{[^}]*\}/)
if (!dockRule) fail('dock-space missing')
else {
  var dockHeight = dockRule[0].match(/height:\s*(\d+)rpx/)
  if (!dockHeight || Number(dockHeight[1]) < 420) fail('dock-space must clear the fixed bar plus a margin')
  if (dockRule[0].indexOf('env(safe-area-inset-bottom)') === -1) fail('dock-space must include the safe area')
}
if (!/\.tab-page\s*\{[^}]*env\(safe-area-inset-bottom\)/.test(screenCss)) {
  fail('tab pages need a safe-area spacer')
}
walk(root, []).forEach(function (file) {
  if (path.extname(file) !== '.wxml') return
  var body = fs.readFileSync(file, 'utf8')
  var rel = path.relative(root, file)
  var tags = body.match(/<image\b[\s\S]*?>/g) || []
  tags.forEach(function (tag) {
    if (tag.indexOf('.webp') !== -1 && !/\bwebp=/.test(tag)) {
      fail(rel + ' image of a .webp must set webp')
    }
  })
  if (body.indexOf('/assets/') !== -1 && body.indexOf('.webp') !== -1) {
    fail(rel + ' must not use a package .webp; local images have to be png')
  }
})
walk(root, []).forEach(function (file) {
  if (path.extname(file) !== '.js') return
  var body = fs.readFileSync(file, 'utf8')
  var rel = path.relative(root, file)
  if (body.indexOf('/assets/') !== -1 && body.indexOf('.webp') !== -1) {
    fail(rel + ' must not use a package .webp; local images have to be png')
  }
})
walk(root, []).forEach(function (file) {
  if (path.extname(file) !== '.wxml') return
  var body = fs.readFileSync(file, 'utf8')
  var rel = path.relative(root, file)
  if (/\bpaybar\b/.test(body) && body.indexOf('dock-space') === -1) {
    fail('fixed paybar needs dock-space in ' + rel)
  }
  if (/\bdone-bar\b/.test(body) && body.indexOf('safe-area-inset-bottom') === -1) {
    fail('done bar needs a safe-area spacer in ' + rel)
  }
})

function wxssClasses(css) {
  var names = {}
  var stripped = css
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/@import[^;]*;/g, '')
    .replace(/url\([^)]*\)/g, '')
  var re = /\.([A-Za-z_][\w-]*)/g
  var match
  while ((match = re.exec(stripped))) names[match[1]] = 1
  return names
}
var globalClasses = wxssClasses(screenCss)
var clashes = []
walk(root, []).forEach(function (file) {
  var rel = path.relative(root, file)
  if (path.extname(file) !== '.wxss') return
  if (rel.indexOf('pages' + path.sep) !== 0 && rel.indexOf('components' + path.sep) !== 0) return
  var local = wxssClasses(fs.readFileSync(file, 'utf8'))
  Object.keys(local).sort().forEach(function (name) {
    if (globalClasses[name]) clashes.push(rel + ' .' + name)
  })
})
if (clashes.length) {
  console.log('warning: page/component class names also defined in app.wxss (' + clashes.length + ')')
  clashes.forEach(function (line) { console.log('  ' + line) })
}

var titles = require(path.join(root, 'utils/titles.js'))
if (titles.splitTitles('小当家 中华一番').join('|') !== '小当家|中华一番') fail('space splits titles')
if (titles.splitTitles('1.小当家\n2、中华一番').join('|') !== '小当家|中华一番') fail('leading numbers must be stripped')
if (titles.splitTitles('《小当家》、《中华一番》').join('|') !== '小当家|中华一番') fail('book marks must be stripped')
if (titles.splitTitles('小当家\n中华一番，繁花；三体、庆余年').join('|') !== '小当家|中华一番|繁花|三体|庆余年') {
  fail('newline comma and semicolon splits must stay')
}
var batch = viewUtil.presentSearch({
  query_count: 2,
  results: [
    { query: '小当家', hit: true, programs: [{ program_name: '小当家', match: 'exact', platform_count: 1, listings: [] }] },
    { query: '没有这部', hit: false, programs: [] }
  ]
})
if (batch.single || batch.empty || batch.misses.length !== 1) fail('one hit plus one miss must stay on the batch page')
var loneMiss = viewUtil.presentSearch({
  query_count: 1,
  results: [{ query: '没有', hit: false, programs: [] }]
})
if (!loneMiss.empty || loneMiss.single) fail('a single miss stays the empty page')
if (resultPage.indexOf('class="banner"') !== -1) fail('result page must not use the global banner class')
if (resultPage.indexOf('解锁新增平台') === -1 || resultPage.indexOf('近 3 个月内上架') === -1) {
  fail('result page lost the top-up button or the masked shelf line')
}
if (home.indexOf('上千个节目') !== -1 || home.indexOf('批量检索已完成') !== -1) {
  fail('home must not keep the offline quote or the batch-done notice')
}
if (v3.indexOf('function getSearchJob') === -1) fail('v3 client must read one search job')
walk(root, []).forEach(function (file) {
  var ext = path.extname(file)
  if (['.wxml', '.js', '.wxss'].indexOf(ext) === -1) return
  var body = fs.readFileSync(file, 'utf8')
  if (body.indexOf('补差价查看') !== -1) fail('补差价查看 remains in ' + path.relative(root, file))
})
// 4.0.5 待发布：截图不再「图标↔图片」互换；领取页发送人「再发一次」是分享按钮
var platRowsTpl = resultPage.slice(resultPage.indexOf('<template name="platRows">'), resultPage.indexOf('</template>'))
if (/<image[^>]*wx:if="\{\{item\.shot\}\}"/.test(platRowsTpl) || /wx:else[^>]*plat-thumb bare/.test(platRowsTpl)) {
  fail('result rows must keep one image node with the placeholder icon beneath, not swap icon and image')
}
if (platRowsTpl.indexOf('plat-thumb-img') === -1) fail('result rows must render the screenshot image over the placeholder icon')
var shotCache = require(path.join(root, 'utils/shot-cache.js'))
var signedA = shotCache.shotKey({ listing_id: 'L1', unlocked: true, image_url: 'https://bucket.example/s/L1.jpg?q-sign-algorithm=sha1&q-ak=AK&q-sign-time=1;2&q-key-time=1;2&q-header-list=host&q-url-param-list=&q-signature=aaa' })
var signedB = shotCache.shotKey({ listing_id: 'L1', unlocked: true, image_url: 'https://bucket.example/s/L1.jpg?q-sign-algorithm=sha1&q-ak=AK&q-sign-time=8;9&q-key-time=8;9&q-header-list=host&q-url-param-list=&q-signature=bbb' })
if (!signedA || signedA !== signedB) fail('screenshot cache key must ignore signature params: ' + signedA + ' vs ' + signedB)
var blurKey = shotCache.shotKey({ listing_id: 'L1', unlocked: false, thumb_url: '/api/v3/listings/L1/image?variant=blur' })
if (blurKey === signedA || blurKey.indexOf('variant=blur') === -1) fail('clear and blurred screenshots must have different cache keys')
if (resultJs.indexOf('this.restoreShots()') === -1) fail('result page must restore cached screenshots when results are shown again')
;['toggleProgram', 'toggleOpen', 'openLockRow'].forEach(function (name) {
  var at = resultJs.indexOf('  ' + name + ': function (e) {')
  var end = resultJs.indexOf('\n  },', at)
  if (at < 0 || resultJs.slice(at, end).indexOf('this.publishChrome()') === -1) {
    fail(name + ' must update only selection, open state and bottom bar')
  }
})
var claimPage = fs.readFileSync(path.join(root, 'pages/claim/index.wxml'), 'utf8')
if (!/<xl-button[^>]*wx:if="\{\{shareAgain\}\}"[^>]*openType="share"/.test(claimPage)) {
  fail('claim page 再发一次 must be a share button for the sender')
}

// 4.0.6：品牌改为「飞刀帮」；线索详情去掉协议勾选；结果列表 APP 行加 APP 标签
;['pages/splash/index.wxml', 'pages/login/index.wxml', 'pages/home/index.wxml', 'pages/give/index.js', 'components/privacy-popup/index.wxml', 'utils/docs-data.js', 'project.config.json'].forEach(function (rel) {
  var body = fs.readFileSync(path.join(root, rel), 'utf8')
  if (body.indexOf('小律飞刀') !== -1 || body.indexOf('那豆在架') !== -1) fail(rel + ' still shows the old brand name')
  if (body.indexOf('飞刀帮') === -1) fail(rel + ' must show 飞刀帮')
})
var docsJs = require(path.join(root, 'utils/docs.js'))
if (docsJs.UPDATED !== '2026-12-22') fail('docs UPDATED must be 2026-12-22')
var listingWxml = fs.readFileSync(path.join(root, 'pages/listing/index.wxml'), 'utf8')
var listingJs = fs.readFileSync(path.join(root, 'pages/listing/index.js'), 'utf8')
if (listingWxml.indexOf('我已阅读并同意') !== -1 || listingJs.indexOf('请先阅读并同意协议') !== -1 || /\bagreed\b/.test(listingJs)) {
  fail('listing page must not keep the agree checkbox or the agreed gate')
}
if (listingWxml.indexOf('《跑腿说明》') === -1 || listingWxml.indexOf('《服务协议》') === -1) {
  fail('listing page must show the pay-means-agree line under the 委托 button')
}
// 线索详情：价格本身是付款按钮。获取来源在委托取证上面。日期只留「上架」。
if (listingWxml.indexOf('确认取证') !== -1 || listingWxml.indexOf('确认获取') !== -1) fail('listing page must not keep 确认取证 or 确认获取')
if (listingWxml.indexOf('payTier') === -1) fail('each evidence tier must be a pay button')
if (listingWxml.indexOf('bind:tap="paySource"') === -1) fail('source price must be a pay button')
if (listingWxml.indexOf("paying === 'source'") === -1) fail('pay buttons must load and disable while payment starts')
var sourceAt = listingWxml.indexOf('获取来源')
var evidenceAt = listingWxml.indexOf('委托取证')
if (sourceAt < 0 || evidenceAt < 0 || sourceAt > evidenceAt) fail('获取来源 must sit above 委托取证')
if (listingWxml.indexOf('上架 {{listedOn}}') === -1 || listingWxml.indexOf('首次 ') !== -1) fail('listing date must be a single 上架 date')
if (listingWxml.indexOf('查无来源不退') !== -1) fail('listing must not keep 查无来源不退')
var listingWxss = fs.readFileSync(path.join(root, 'pages/listing/index.wxss'), 'utf8')
if (!/\.pay-agree\s*\{[^}]*white-space:\s*nowrap/.test(listingWxss)) {
  fail('pay-agree must stay one line at iPhone 12/13 width')
}
if (listingJs.indexOf('24 小时内交付') !== -1 || listingJs.indexOf("id: 'h24'") !== -1) fail('listing fallback must not sell the retired 24 hour tier')
if (resultPage.indexOf('上架 {{item.listed}}') === -1) fail('result cards must say 上架 plus the latest date')
var searchesWxml = fs.readFileSync(path.join(root, 'pages/searches/index.wxml'), 'utf8')
if (searchesWxml.indexOf('上架 {{row.date}}') === -1 || searchesWxml.indexOf('上架日期') !== -1) fail('clue cards must say 上架 plus the latest date')
var shelfRow = viewUtil.decorateListing({
  listing_id: 'shelf',
  unlocked: true,
  platform_type: 'APP',
  platform_name: '腾讯视频',
  first_seen_on: '2026-01-02',
  last_seen_on: '2026-11-03'
}, {})
if (shelfRow.listed !== '2026-11-03' || shelfRow.dateText !== '上架 2026-11-03') fail('card date uses the latest seen day: ' + shelfRow.dateText)
var shelfFirstOnly = viewUtil.decorateListing({
  listing_id: 'shelf-first',
  unlocked: true,
  platform_name: '腾讯视频',
  first_seen_on: '2026-04-01'
}, {})
if (shelfFirstOnly.listed !== '2026-04-01') fail('a row with only the first date still shows that day')
var platRows406 = resultPage.slice(resultPage.indexOf('<template name="platRows">'), resultPage.indexOf('</template>'))
if ((platRows406.match(/<xl-tag wx:if="\{\{item\.isApp\}\}" class="app-tag" size="sm" label="APP" \/>/g) || []).length !== 2) {
  fail('result rows must show the APP tag after the name on both unlocked and locked rows')
}
var viewUtil406 = require(path.join(root, 'utils/view.js'))
// 12-10：这一行显示的平台名本身就是「APP」时不加 APP 标签；显示具体 APP 平台名的行照常加。
if (viewUtil406.decorateListing({ listing_id: 'a', unlocked: false, platform_type: 'APP', platform_label: 'XXXX APP' }, {}).isApp) fail('row whose shown name is APP must not get the APP tag')
// 4.0.8：第 4 个起的免费 APP 后端按锁定行下发（group 仍是 APP），前端不能把它当直接展示的 APP 行
var capped408 = viewUtil406.decorateListing({ listing_id: 'c', unlocked: false, group: 'APP', platform_type: 'APP', platform_label: 'XXXX APP', carrier: '' }, {})
if (capped408.app || capped408.unlocked || capped408.name || !capped408.masked) fail('capped free APP row must render as a locked row')
if (viewUtil406.decorateListing({ listing_id: 'a2', unlocked: true, platform_type: 'APP', platform_name: 'APP' }, {}).isApp) fail('unlocked row named APP must not get the APP tag')
if (!viewUtil406.decorateListing({ listing_id: 'a3', unlocked: true, platform_type: 'APP', platform_name: '腾讯视频APP' }, {}).isApp) fail('unlocked APP platform row must be marked isApp')
if (viewUtil406.decorateListing({ listing_id: 'b', unlocked: true, platform_type: 'IPTV', platform_name: 'x' }, {}).isApp) fail('non-APP row must not be marked isApp')

// 4.0.6：线索详情「联系手机号」——输入框的 value 不能在 editing 状态下被清空
var fieldWxml406 = fs.readFileSync(path.join(root, 'components/field/index.wxml'), 'utf8')
if (/value="\{\{\s*state === 'editing' \? ''/.test(fieldWxml406) || fieldWxml406.indexOf('value="{{value}}"') === -1) {
  fail('field input must bind value="{{value}}" so typing is not cleared when the state becomes editing')
}

var readme = fs.readFileSync(path.join(root, 'README.md'), 'utf8')
if (readme.indexOf('4.0.19') === -1) fail('miniprogram readme must say 4.0.19')

// 4.0.10：邀请好友得灵石 + 协议正文接口化（内置定稿正文作兜底）
var appJson410 = fs.readFileSync(path.join(root, 'app.json'), 'utf8')
if (appJson410.indexOf('pages/invite/index') === -1) fail('app.json must register pages/invite/index')
var invitePage410 = ['index.wxml', 'index.js', 'index.wxss', 'index.json'].map(function (f) {
  return fs.readFileSync(path.join(root, 'pages/invite', f), 'utf8')
}).join('\n')
if (/拉人赚钱|返现|分销|提成|佣金/.test(invitePage410)) fail('invite page must not use 拉人赚钱 / 返现 / 分销 wording')
if (invitePage410.indexOf('onShareAppMessage') === -1 || invitePage410.indexOf('openType') === -1) fail('invite page needs a share button')
if (!fs.existsSync(path.join(root, 'assets/invite-card.jpg'))) fail('invite page needs the built-in assets/invite-card.jpg fallback')
var meJs = fs.readFileSync(path.join(root, 'pages/me/index.js'), 'utf8')
if (meJs.indexOf("name: '邀请好友'") === -1) fail('me page needs the 邀请好友 row')
if (meJs.indexOf("name: '灵石红包'") === -1) fail('me menu must say 灵石红包')
if (meJs.indexOf("name: '红包'") !== -1) fail('me menu must not keep the short 红包 label')
;['icon-line-invite.png', 'icon-line-gift.png', 'icon-line-service.png', 'icon-line-doc.png'].forEach(function (file) {
  if (!fs.existsSync(path.join(root, 'assets/design', file))) fail('me menu missing ' + file)
})
var meWxml = fs.readFileSync(path.join(root, 'pages/me/index.wxml'), 'utf8')
if (meWxml.indexOf('/assets/design/mascot-run.png') === -1 || meWxml.indexOf('mode="aspectFill"') === -1) {
  fail('me avatar must crop the mascot with aspectFill')
}
if (meWxml.indexOf('灵石余额') === -1) fail('balance card must show the gem balance label')
if (meWxml.indexOf('unpaid-marquee') === -1 || meWxml.indexOf('明细 ›') === -1 || meWxml.indexOf('充值') === -1) {
  fail('me due banner and balance actions')
}
if (meWxml.indexOf('class="due') !== -1) fail('me page must not keep the old static due card')
;['pages/searches/index.wxml', 'pages/home/index.wxml', 'pages/me/index.wxml'].forEach(function (rel) {
  var tab = fs.readFileSync(path.join(root, rel), 'utf8')
  if (tab.indexOf('<unpaid-marquee') === -1) fail(rel + ' must mount unpaid-marquee under the tab nav')
  if (tab.indexOf('nav-bar type="tab"') === -1) fail(rel + ' must keep the tab nav-bar')
})
var marqueeWxml = fs.readFileSync(path.join(root, 'components/unpaid-marquee/index.wxml'), 'utf8')
var marqueeJs = fs.readFileSync(path.join(root, 'components/unpaid-marquee/index.js'), 'utf8')
var marqueeWxss = fs.readFileSync(path.join(root, 'components/unpaid-marquee/index.wxss'), 'utf8')
if (marqueeWxml.indexOf('去支付') === -1) fail('unpaid marquee must keep the 去支付 action')
if (marqueeJs.indexOf('/pages/orders/index?status=unpaid') === -1) fail('unpaid marquee must open unpaid orders')
if (marqueeJs.indexOf('你有 ') === -1 || marqueeJs.indexOf('笔订单待付款') === -1) fail('unpaid marquee must reuse the due text format')
if (/countdown|倒计时|setInterval/.test(marqueeJs + marqueeWxml + marqueeWxss)) fail('unpaid marquee must not add a countdown')
if (marqueeWxss.indexOf('@keyframes') === -1) fail('unpaid marquee must scroll with CSS keyframes')
if (marqueeJs.indexOf('createSelectorQuery') === -1 || marqueeJs.indexOf('.in(this)') === -1) {
  fail('unpaid marquee must measure the track width in the component')
}
if (marqueeWxss.indexOf('min-width:200%') === -1 || marqueeWxss.indexOf('min-width:50%') === -1) {
  fail('unpaid marquee copies must each span the full track')
}
if (marqueeWxss.indexOf('overflow:hidden') === -1) fail('unpaid marquee track must clip overflow')
var resultFilters = fs.readFileSync(path.join(root, 'pages/result/index.wxml'), 'utf8')
if (resultFilters.indexOf('scroll-view class="rs-filters"') === -1 || resultFilters.indexOf('show-scrollbar="{{false}}"') === -1) {
  fail('result filters must hide the horizontal scrollbar')
}
var resultFilterCss = fs.readFileSync(path.join(root, 'pages/result/index.wxss'), 'utf8')
if (resultFilterCss.indexOf('scrollbar-width: none') === -1 || resultFilterCss.indexOf('.rs-filters::-webkit-scrollbar') === -1) {
  fail('result filters must hide the native scrollbar')
}
var ordersWxml = fs.readFileSync(path.join(root, 'pages/orders/index.wxml'), 'utf8')
if (ordersWxml.indexOf('取消订单') === -1 || ordersWxml.indexOf('catchtap="cancel"') === -1) {
  fail('unpaid order cards must offer 取消订单 without opening the card')
}
var orderWxml = fs.readFileSync(path.join(root, 'pages/order/index.wxml'), 'utf8')
if (orderWxml.indexOf('取消订单') === -1 || orderWxml.indexOf('bindtap="cancelOrder"') === -1) {
  fail('unpaid order detail must offer 取消订单 beside 去支付')
}
var resultWxmlCopy = fs.readFileSync(path.join(root, 'pages/result/index.wxml'), 'utf8')
if (resultWxmlCopy.indexOf('可查来源 · 取证 ›') === -1) fail('result card link must put 查来源 before 取证')
if (resultWxmlCopy.indexOf('点击平台看原图、查来源或取证') === -1) fail('result summary must put 查来源 before 取证')
if (resultWxmlCopy.indexOf('解锁后可获取来源 / 委托取证') === -1) fail('locked result hint must put 获取来源 before 委托取证')
if (resultWxmlCopy.indexOf('可取证 · 查来源') !== -1 || resultWxmlCopy.indexOf('取证或查来源') !== -1) {
  fail('result page still uses the old 取证-before-来源 copy')
}
if (meWxml.indexOf('跑腿订单') === -1 || meWxml.indexOf('联系平台') === -1) fail('me page must group errands and contact')
if (meWxml.indexOf('我的订单') !== -1 || meWxml.indexOf('会员中心') !== -1) fail('me page must not restore old headings')
if (fs.readFileSync(path.join(root, 'app.js'), 'utf8').indexOf('invite.capture') === -1) fail('app.js must capture the inviter query')
if (fs.readFileSync(path.join(root, 'api/session.js'), 'utf8').indexOf('inviter_uid') === -1) fail('login must send inviter_uid')
var docs410 = require(path.join(root, 'utils/docs-data.js'))
var titles410 = ['飞刀帮用户服务协议', '隐私处理规则', '灵石说明', '跑腿说明']
Object.keys(docs410.docs).forEach(function (slug, i) {
  if (docs410.docs[slug].title !== titles410[i]) fail('built-in agreement title mismatch: ' + slug)
})
if (Object.keys(docs410.docs).join() !== 'service,privacy,gems_membership,errand') fail('built-in agreements must be service/privacy/gems_membership/errand')
var docsJs410 = fs.readFileSync(path.join(root, 'utils/docs.js'), 'utf8')
if (docsJs410.indexOf('/api/v3/agreements/') === -1) fail('agreement page must fetch /api/v3/agreements/{slug}')
if (docsJs410.indexOf("slug === 'errand'") !== -1) fail('errand must fetch /api/v3/agreements/errand like the other agreements')
if (!docs410.docs.errand || docs410.docs.errand.sections.map(function (s) { return s.h }).join() !== '一、服务范围,二、价格与支付,三、下单与交付,四、退款与售后,五、其他说明') {
  fail('built-in errand must keep the five finalised sections')
}
if (docsJs.get('errand').title !== '跑腿说明') fail('docs.get(errand) must read data.docs.errand')
if (docsJs.list('guide').map(function (row) { return row.id }).join() !== 'member,errand') fail('guide list must stay member + errand')
if (docsJs.list('legal').map(function (row) { return row.id }).join() !== 'user,privacy') fail('legal list must stay service + privacy')
;['pages/login/index.wxml', 'pages/me/index.wxml', 'pages/listing/index.wxml', 'pages/result/index.wxml', 'components/pay-sheet/index.wxml'].forEach(function (f) {
  var text = fs.readFileSync(path.join(root, f), 'utf8')
  if (/《用户协议》|《隐私政策》|>用户协议<|>隐私政策<|>会员说明</.test(text)) fail(f + ' still uses the old agreement titles')
})

var searchesJs = fs.readFileSync(path.join(root, 'pages/searches/index.js'), 'utf8')
if (/isNew && unlocked && app/.test(searchesJs)) fail('unlocked non-APP new rows must show 新增')
if (searchesJs.indexOf('isNew && unlocked') === -1) fail('searches row view must mark unlocked new rows')
if (searchesJs.indexOf('body.has_new') === -1 && searchesJs.indexOf('body && body.has_new') === -1) {
  fail('clue page must open 已解锁 when the tab dot is on')
}
var setFilterSrc = searchesJs.slice(searchesJs.indexOf('setFilter: function'), searchesJs.indexOf('toggle: function'))
if (setFilterSrc.indexOf('setFilter: function') !== 0) fail('clue setFilter missing')
if (setFilterSrc.indexOf('loaded: false') !== -1 || setFilterSrc.indexOf('loaded:false') !== -1) {
  fail('switching clue filters must not blank the list')
}
if (searchesJs.indexOf('nadou.searchesFilterPref') === -1) fail('clue filter choice must persist locally')
if (searchesJs.indexOf("wx.removeStorageSync('nadou.searchesFilter')") === -1) {
  fail('one-shot searchesFilter flag must still be consumed')
}
var rowViewSrc = searchesJs.slice(searchesJs.indexOf('function rowView'), searchesJs.indexOf('\nPage({'))
function clueBranch(src, marker, next) {
  var at = src.indexOf(marker)
  var end = src.indexOf(next, at + marker.length)
  if (at < 0 || end < 0) return ''
  return src.slice(at, end)
}
var payBranch = clueBranch(rowViewSrc, "state: 'paywall'", "state: 'new'")
var newBranch = clueBranch(rowViewSrc, "state: 'new'", "state: 'default'")
if (newBranch.indexOf('remote:') === -1) fail('new clue rows must set remote')
if (payBranch.indexOf('remote:') === -1) fail('paywall clue rows must set remote')
if (payBranch.indexOf('fresh: isNew') === -1) fail('paywall 新增 badge must follow is_new')
if (rowViewSrc.indexOf('!unlocked && (!app || isNew)') === -1) {
  fail('seen locked non-APP rows must stay on the paywall layout')
}
if (rowViewSrc.indexOf('listingShotUrl') === -1) fail('clue thumbs must use listingShotUrl so locked rows stay blurred')
if (searchesWxml.indexOf('plat-lock') === -1 || searchesWxml.indexOf("row.state === 'paywall'") === -1) {
  fail('paywall rows must stay on the lock template')
}
if (searchesWxml.indexOf('wx:if="{{row.fresh}}"') === -1) {
  fail('paywall 新增 tag must hide after the row is seen')
}
if (/loaded\s*&&\s*!days\.length/.test(searchesWxml) || /loaded\s*&&\s*!groups\.length/.test(searchesWxml)) {
  fail('clue empty state must not use the previous filter loaded flag')
}
if (searchesWxml.indexOf('readyAll && !days.length') === -1 || searchesWxml.indexOf('readyUnlocked && !groups.length') === -1) {
  fail('clue empty state must wait for the current filter response')
}
var showAt = resultJs.indexOf('  show: function (body, historical, open) {')
var showEnd = resultJs.indexOf('  onPageScroll: function', showAt)
if (showAt < 0 || showEnd < 0 || resultJs.slice(showAt, showEnd).indexOf('this.markSeen') !== -1) {
  fail('result page must not mark the report seen as soon as it is shown')
}
if (resultJs.indexOf('onPageScroll: function') === -1) fail('result page must mark seen when the user scrolls')
if (resultJs.indexOf('this.lineIsNew(id)') === -1) fail('result page must mark seen when a new row is opened')
var listingJsSeen = fs.readFileSync(path.join(root, 'pages/listing/index.js'), 'utf8')
if (listingJsSeen.indexOf('markSearchSeen') === -1) fail('listing page must mark the search seen when opened from a clue')

// 4.0.8：灵石红包先领先得——give 不再有填 ID 的输入；分享卡片按位数取字号、整体居中、不超 680
var give408 = fs.readFileSync(path.join(root, 'pages/give/index.wxml'), 'utf8') + fs.readFileSync(path.join(root, 'pages/give/index.js'), 'utf8')
if (/SENH|lookupUser|toId|对方 ID/.test(give408)) fail('give page must not ask for the other user ID')
var gifts408 = fs.readFileSync(path.join(root, 'pages/gifts/index.wxml'), 'utf8')
if (gifts408.indexOf('SENH') !== -1) fail('gift records copy must not mention SENH ID')
var cover408 = require(path.join(root, 'utils/gift-cover.js'))
var fakeMeasure = function (text, px) { return text.length * px * (/\d/.test(text) ? 0.57 : 1) }
;[['8', 196], ['88', 196], ['100', 180], ['8888', 156], ['88888', 134]].forEach(function (c) {
  var box = cover408.layout(Number(c[0]), fakeMeasure)
  if (box.numSize !== c[1]) fail('share card amount ' + c[0] + ' must start at ' + c[1] + 'px, got ' + box.numSize)
  if (box.total > 680) fail('share card amount ' + c[0] + ' wider than 680')
  if (Math.abs(box.numX + box.total / 2 - 500) > 0.01) fail('share card amount must be centred on x=500')
  if (box.baseline !== 688) fail('share card amount baseline must be 688')
})
var wide408 = cover408.layout(88888, function (text, px) { return text.length * px * 1.2 })
if (wide408.total > 680 && wide408.numSize !== 64) fail('share card must shrink to fit 680 or stop at 64')
if (cover408.layout(88888, function () { return 10000 }).numSize !== 64) fail('share card min font size is 64')

function checkSearchesStability() {
  var api = require(path.join(root, 'api/v3'))
  var state = require(path.join(root, 'api/state'))
  var saved = {
    searches: api.searches,
    listSearchJobs: api.listSearchJobs,
    unlockedPrograms: api.unlockedPrograms,
    unlockedBadge: api.unlockedBadge,
    downloadFile: wx.downloadFile
  }
  var downloads = 0
  var searchesBody = { items: [] }
  var unlockedBody = { items: [], total: 0 }
  var hasNew = true
  var releaseSearches = null

  function restore() {
    api.searches = saved.searches
    api.listSearchJobs = saved.listSearchJobs
    api.unlockedPrograms = saved.unlockedPrograms
    api.unlockedBadge = saved.unlockedBadge
    if (saved.downloadFile) wx.downloadFile = saved.downloadFile
    else delete wx.downloadFile
    state.clearSession()
    wx.removeStorageSync('nadou.searchesFilterPref')
    wx.removeStorageSync('nadou.searchesFilter')
  }
  function assert(cond, message) {
    if (!cond) throw new Error(message)
  }
  function boot() {
    var def = defs['pages/searches/index']
    var page = {
      data: { filter: 'all', days: [], groups: [], loaded: false, unlockedCount: '' },
      setData: function (patch) {
        var next = {}
        var key
        for (key in this.data) {
          if (Object.prototype.hasOwnProperty.call(this.data, key)) next[key] = this.data[key]
        }
        for (key in patch) {
          if (Object.prototype.hasOwnProperty.call(patch, key)) next[key] = patch[key]
        }
        this.data = next
      }
    }
    Object.keys(def).forEach(function (key) {
      if (key !== 'data') page[key] = def[key]
    })
    return page
  }
  function show(page) {
    var job = Promise.resolve()
    var load = page.load
    page.load = function () {
      job = load.apply(page, arguments)
      return job
    }
    page.onShow()
    page.load = load
    return job
  }
  function stamp(offset, hour) {
    var now = new Date()
    now.setDate(now.getDate() + offset)
    var month = now.getMonth() + 1
    var day = now.getDate()
    function pad(n) { return n < 10 ? '0' + n : '' + n }
    return now.getFullYear() + '-' + pad(month) + '-' + pad(day) + 'T' + pad(hour) + ':00:00'
  }
  function searchRow(id, unseen, offset, name) {
    return {
      search_id: id,
      searched_at: stamp(offset, 9),
      names: [name || id],
      query_count: 1,
      hit_programs: 1,
      platform_count: 2,
      new_unseen: unseen
    }
  }
  function prog(id, name, unseen, count, firstName) {
    var listings = []
    for (var i = 0; i < count; i++) {
      var row = {
        listing_id: id + '-' + i,
        unlocked: true,
        platform_name: i === 0 && firstName ? firstName : (id + '平台' + i),
        platform_type: 'APP',
        is_new: i < unseen
      }
      if (id === 'b' && i === 4) row.image_url = '/api/v3/listings/b-4/image?variant=shot'
      listings.push(row)
    }
    return {
      search_id: id,
      program_name: name,
      unlocked_at: '2026-12-01T01:02:03',
      new_unseen: unseen,
      listings: listings
    }
  }
  function groupOf(page, id, name) {
    var key = id + '|' + name
    var found = null
    ;(page.data.groups || []).forEach(function (group) {
      if (group.key === key) found = group
    })
    if (!found) throw new Error('missing group ' + key + ' in ' + (page.data.groups || []).map(function (g) { return g.key }).join(','))
    return found
  }
  function orderOf(page) {
    return (page.data.groups || []).map(function (group) { return group.key }).join(',')
  }
  function dayKeys(page) {
    return (page.data.days || []).map(function (bucket) {
      return bucket.rows.map(function (row) { return row.key }).join(',')
    }).join('|')
  }
  function emptyState(page) {
    var data = page.data || {}
    if (data.listFilter === 'all') return !!(data.readyAll && !(data.days || []).length)
    if (data.listFilter === 'unlocked') return !!(data.readyUnlocked && !(data.groups || []).length)
    return false
  }
  function rowOf(page, key) {
    var found = null
    ;(page.data.days || []).forEach(function (bucket) {
      ;(bucket.rows || []).forEach(function (row) {
        if (row.key === key) found = row
      })
    })
    if (!found) throw new Error('missing row ' + key + ' in ' + dayKeys(page))
    return found
  }

  wx.downloadFile = function (opts) {
    downloads += 1
    if (opts && opts.fail) opts.fail({ errMsg: 'fail' })
  }
  api.unlockedBadge = function () { return Promise.resolve({ has_new: hasNew }) }
  api.listSearchJobs = function () { return Promise.resolve({ items: [] }) }
  api.searches = function () {
    if (releaseSearches) {
      var pending = new Promise(function (resolve) { releaseSearches = resolve })
      return pending
    }
    return Promise.resolve(searchesBody)
  }
  api.unlockedPrograms = function () { return Promise.resolve(unlockedBody) }
  state.setSession({
    token: 'check-clue',
    expires_at: new Date(Date.now() + 3600000).toISOString(),
    user: { id: 'check-clue' }
  })
  wx.removeStorageSync('nadou.searchesFilterPref')
  wx.removeStorageSync('nadou.searchesFilter')

  var page
  var rebuilt
  var todayKey
  return Promise.resolve().then(function () {
    hasNew = true
    unlockedBody = { total: 2, items: [prog('a', '甲', 0, 5), prog('b', '乙', 2, 5)] }
    page = boot()
    page.onLoad({ unlocked: '1' })
    assert(page.data.filter === 'unlocked', 'query unlocked=1 selects 已解锁')
    return show(page)
  }).then(function () {
    assert(orderOf(page) === 'b|乙,a|甲', 'fresh load sorts new cards first, got ' + orderOf(page))
    var freshB = groupOf(page, 'b', '乙')
    var freshA = groupOf(page, 'a', '甲')
    assert(freshB.open && freshB.shown.length === 5 && freshB.badge === '+2 新增', 'new card starts expanded')
    assert(freshB.shown[0].state === 'new', 'new platform row is marked 新增')
    assert(!freshA.open && freshA.shown.length === 3 && freshA.more, 'card without new rows stays at 3')
    assert(downloads === 1, 'first thumb download, got ' + downloads)
    var shot = freshB.rows.filter(function (row) { return row.listing_id === 'b-4' })[0]
    assert(shot && shot.remote, 'unlocked shot row keeps a remote url')
    shot.shot = 'mem://shot'
    page.toggle({ currentTarget: { dataset: { key: 'a|甲' } } })
    page.toggle({ currentTarget: { dataset: { key: 'b|乙' } } })
    assert(groupOf(page, 'a', '甲').open && groupOf(page, 'a', '甲').shown.length === 5, 'manual expand')
    assert(!groupOf(page, 'b', '乙').open && groupOf(page, 'b', '乙').shown.length === 3, 'manual collapse')
    unlockedBody = {
      total: 3,
      items: [prog('a', '甲', 0, 6), prog('b', '乙', 0, 5, '乙改名'), prog('c', '丙', 3, 4)]
    }
    return show(page)
  }).then(function () {
    assert(orderOf(page) === 'b|乙,a|甲,c|丙', 'return refresh keeps order and appends new cards, got ' + orderOf(page))
    var keptA = groupOf(page, 'a', '甲')
    var keptB = groupOf(page, 'b', '乙')
    var addedC = groupOf(page, 'c', '丙')
    assert(keptA.open && keptA.shown.length === 6 && keptA.summary === '命中 6 个平台', 'manual expand survives and content updates')
    assert(!keptB.open && keptB.shown.length === 3 && keptB.more, 'manual collapse survives after 新增 clears')
    assert(keptB.badge === '' && keptB.shown[0].platform === '乙改名' && keptB.shown[0].state === 'default', 'badges and row content still update')
    var shot = keptB.rows.filter(function (row) { return row.listing_id === 'b-4' })[0]
    assert(shot && shot.shot === 'mem://shot', 'return refresh reuses the downloaded shot')
    assert(downloads === 1, 'return refresh must not download the same shot again, got ' + downloads)
    assert(addedC.open && addedC.shown.length === 4 && addedC.badge === '+3 新增', 'a genuinely new card still expands from its new state')
    unlockedBody = {
      total: 3,
      items: [prog('a', '甲', 0, 6), prog('b', '乙', 5, 5, '乙改名'), prog('c', '丙', 9, 4)]
    }
    var load = page.load
    var job
    page.load = function () {
      job = load.apply(page, arguments)
      return job
    }
    page.onPullDownRefresh()
    page.load = load
    return job
  }).then(function () {
    assert(orderOf(page) === 'c|丙,b|乙,a|甲', 'pull-to-refresh re-sorts by new state, got ' + orderOf(page))
    assert(groupOf(page, 'a', '甲').open && groupOf(page, 'a', '甲').shown.length === 6, 'pull does not collapse a card the user opened')
    assert(!groupOf(page, 'b', '乙').open && groupOf(page, 'b', '乙').shown.length === 3, 'pull does not re-expand a card the user closed')
    assert(groupOf(page, 'c', '丙').open && groupOf(page, 'c', '丙').shown.length === 4, 'pull keeps an already open card open')
    assert(downloads === 1, 'pull reuses shots too, got ' + downloads)

    wx.removeStorageSync('nadou.searchesFilterPref')
    searchesBody = { items: [searchRow('a', 0, 0, '甲'), searchRow('b', 3, 0, '乙')] }
    page = boot()
    wx.setStorageSync('nadou.searchesFilterPref', 'all')
    page.onLoad({})
    assert(page.data.filter === 'all' && page._filterChosen, 'saved 全部 is restored on a new page')
    return show(page)
  }).then(function () {
    assert(page.data.filter === 'all', 'saved 全部 wins over the new-item auto switch')
    assert(dayKeys(page) === 'b,a', 'fresh 全部 list sorts new rows first, got ' + dayKeys(page))
    assert(rowOf(page, 'b').badge === '+3 新增', 'fresh badge')
    todayKey = page.data.days[0].key
    searchesBody = {
      items: [searchRow('a', 0, 0, '甲'), searchRow('b', 0, 0, '乙更新'), searchRow('d', 5, 0, '丁'), searchRow('c', 9, -1, '丙')]
    }
    return show(page)
  }).then(function () {
    assert(dayKeys(page) === 'b,a,d|c', 'return refresh keeps 全部 order and appends new rows, got ' + dayKeys(page))
    assert(page.data.days[0].key === todayKey, 'existing day bucket keeps its key')
    assert(page.data.days[0].day.indexOf('今天') === 0, 'today bucket stays first')
    assert(rowOf(page, 'b').badge === '' && rowOf(page, 'b').label === '《乙更新》', '全部 row badge and title update in place')
    assert(rowOf(page, 'd').badge === '+5 新增', 'appended row keeps its badge')
    searchesBody = { items: [searchRow('b', 0, 0, '乙更新'), searchRow('d', 5, 0, '丁'), searchRow('c', 9, -1, '丙')] }
    return show(page)
  }).then(function () {
    assert(dayKeys(page) === 'b,d|c', 'rows that disappeared are dropped without re-sorting the rest, got ' + dayKeys(page))
    var load = page.load
    var job
    page.load = function () {
      job = load.apply(page, arguments)
      return job
    }
    page.onPullDownRefresh()
    page.load = load
    return job
  }).then(function () {
    assert(dayKeys(page) === 'd,b|c', 'pull-to-refresh re-sorts the 全部 list, got ' + dayKeys(page))

    wx.removeStorageSync('nadou.searchesFilterPref')
    hasNew = true
    unlockedBody = { total: 1, items: [prog('a', '甲', 1, 4)] }
    page = boot()
    page.onLoad({})
    assert(!page._filterChosen, 'no saved filter means the user has not chosen')
    return show(page)
  }).then(function () {
    assert(page.data.filter === 'unlocked' && page.data.groups.length === 1, 'auto switch to 已解锁 still happens when nothing was saved')
    assert(!wx.getStorageSync('nadou.searchesFilterPref'), 'auto switch must not become a saved choice')
    var held = page.data.groups
    var job
    var loadAll = page.loadAll
    releaseSearches = function () {}
    page.loadAll = function () {
      job = loadAll.apply(page, arguments)
      return job
    }
    searchesBody = { items: [searchRow('a', 0, 0, '甲')] }
    page.setFilter({ currentTarget: { dataset: { filter: 'all' } } })
    page.loadAll = loadAll
    assert(page.data.filter === 'all', 'filter chip changes as soon as the user taps')
    assert(page.data.loaded === true, 'switching filters must not set loaded false')
    assert(page.data.groups === held && held.length === 1, 'old 已解锁 data is not wiped')
    assert(wx.getStorageSync('nadou.searchesFilterPref') === 'all', 'manual filter is saved immediately')
    var resolve = releaseSearches
    releaseSearches = null
    resolve(searchesBody)
    return job
  }).then(function () {
    assert(page.data.filter === 'all', 'a finished 全部 request must not put the filter back')
    assert(page.data.loaded === true && page.data.days.length === 1, 'new 全部 list is shown')
    assert(page.data.groups.length === 1, 'previous list data is not cleared')
    rebuilt = boot()
    rebuilt.onLoad({})
    assert(rebuilt.data.filter === 'all' && rebuilt._filterChosen, 'rebuilt page prefers the saved filter')
    wx.setStorageSync('nadou.searchesFilter', 'unlocked')
    return show(rebuilt)
  }).then(function () {
    assert(rebuilt.data.filter === 'unlocked', 'one-shot navigation still opens 已解锁 for this visit')
    assert(!wx.getStorageSync('nadou.searchesFilter'), 'one-shot flag is consumed')
    assert(wx.getStorageSync('nadou.searchesFilterPref') === 'all', 'one-shot must not erase the saved choice')
    var later = boot()
    later.onLoad({})
    assert(later.data.filter === 'all' && later._filterChosen, 'a rebuilt page returns to the saved filter')
    wx.setStorageSync('nadou.searchesFilterPref', 'nope')
    var junk = boot()
    junk.onLoad({})
    assert(!junk._filterChosen && junk.data.filter === 'all', 'unknown saved filter is ignored')
    wx.setStorageSync('nadou.searchesFilterPref', 'all')
    var queried = boot()
    queried.onLoad({ unlocked: '1' })
    assert(queried.data.filter === 'unlocked' && queried._filterChosen, 'unlocked=1 still wins for this open')
    assert(wx.getStorageSync('nadou.searchesFilterPref') === 'all', 'query open does not overwrite the saved choice')
    var beforeShots = downloads
    searchesBody = { total: 8, items: [searchRow('a', 0, 0, '甲'), searchRow('b', 0, 0, '乙')] }
    unlockedBody = {
      total: 3,
      items: [{
        search_id: 's',
        program_name: '新增图',
        unlocked_at: '2026-12-01T01:02:03',
        new_unseen: 2,
        listings: [
          {
            listing_id: 'clear',
            unlocked: true,
            is_new: true,
            platform_name: '腾讯视频',
            platform_type: 'APP',
            image_url: '/api/v3/listings/clear/image?variant=shot'
          },
          {
            listing_id: 'lock',
            unlocked: false,
            is_new: true,
            platform_label: '██电信',
            platform_type: 'IPTV',
            thumb_url: '/api/v3/listings/lock/image?variant=blur',
            image_url: '/api/v3/listings/lock/image?variant=shot'
          },
          {
            listing_id: 'leak',
            unlocked: false,
            is_new: true,
            platform_label: '████',
            platform_type: 'OTT',
            thumb_url: '/api/v3/listings/leak/image?variant=shot',
            image_url: '/api/v3/listings/leak/image?variant=shot'
          },
          {
            listing_id: 'seen',
            unlocked: false,
            is_new: false,
            platform_type: 'IPTV',
            platform_name: '广东移动IPTV',
            platform_label: '██移动IPTV',
            first_seen_on: '2026-01-02',
            last_seen_on: '2026-02-03',
            image_url: '/api/v3/listings/seen/image?variant=shot',
            thumb_url: '/api/v3/listings/seen/image?variant=blur'
          },
          {
            listing_id: 'app3',
            unlocked: false,
            is_new: false,
            platform_type: 'APP',
            platform_name: '腾讯视频',
            platform_label: '腾讯视频'
          }
        ]
      }]
    }
    var cold = boot()
    wx.setStorageSync('nadou.searchesFilterPref', 'all')
    cold.onLoad({})
    return show(cold).then(function () {
      assert(cold.data.filter === 'all', 'cold start can stay on 全部')
      assert(cold.data.allCount === '8', '全部 count comes from the search total, got ' + cold.data.allCount)
      assert(cold.data.unlockedCount === '3', '已解锁 count is filled while 全部 is selected, got ' + cold.data.unlockedCount)
      var opened = boot()
      opened.onLoad({ unlocked: '1' })
      return show(opened).then(function () {
        assert(opened.data.allCount === '8', '全部 count stays correct while 已解锁 is selected, got ' + opened.data.allCount)
        assert(opened.data.unlockedCount === '3', '已解锁 count comes from the unlocked total, got ' + opened.data.unlockedCount)
        var rows = (opened.data.groups[0] && opened.data.groups[0].rows) || []
        function row(id) {
          var found = null
          rows.forEach(function (item) { if (item.listing_id === id) found = item })
          if (!found) throw new Error('missing listing ' + id)
          return found
        }
        var clear = row('clear')
        var lock = row('lock')
        var leak = row('leak')
        assert(clear.state === 'new' && clear.remote === '/api/v3/listings/clear/image?variant=shot', 'unlocked new row must carry the clear remote')
        assert(lock.state === 'paywall' && lock.fresh && lock.remote === '/api/v3/listings/lock/image?variant=blur', 'paywall new row must carry the blur remote')
        assert(lock.remote.indexOf('variant=shot') === -1 && leak.state === 'paywall' && !leak.remote, 'a locked new row must not receive a clear shot url')
        var seen = row('seen')
        var seenText = JSON.stringify(seen)
        assert(seen.state === 'paywall' && !seen.fresh && seen.date === '', 'a seen locked non-APP row stays on the paywall without a date or 新增 tag')
        assert(seen.platform === '██移动IPTV' && seenText.indexOf('广东移动IPTV') === -1, 'a seen locked non-APP row must not show the real platform name')
        assert(seen.remote === '/api/v3/listings/seen/image?variant=blur' && seen.remote.indexOf('variant=shot') === -1, 'a seen locked non-APP row keeps the blur thumb')
        assert(row('app3').state === 'default', 'a seen locked APP row keeps the existing APP layout')
        assert(downloads === beforeShots + 3, 'fillThumbs downloads the clear and blur shots only, got ' + (downloads - beforeShots))
      })
    }).then(function () {
      var waitAll = []
      var waitUnlocked = []
      api.searches = function (limit) {
        if (limit === 1) return Promise.resolve({ total: 2, items: [] })
        return new Promise(function (resolve) { waitAll.push(resolve) })
      }
      api.unlockedPrograms = function (limit, offset, withListings) {
        if (withListings) return new Promise(function (resolve) { waitUnlocked.push(resolve) })
        return Promise.resolve({ total: 20, items: [] })
      }
      var fromUnlocked = boot()
      fromUnlocked._filterChosen = true
      fromUnlocked.setData({
        filter: 'unlocked',
        listFilter: 'unlocked',
        readyUnlocked: true,
        loaded: true,
        groups: [{ key: 'old|旧节目', program_name: '《旧节目》', rows: [], shown: [], open: false }]
      })
      var slowUnlocked = fromUnlocked.load()
      assert(waitUnlocked.length === 1, 'staying on 已解锁 starts an unlocked list request')
      var allJob
      var loadAll = fromUnlocked.loadAll
      fromUnlocked.loadAll = function () {
        allJob = loadAll.apply(fromUnlocked, arguments)
        return allJob
      }
      fromUnlocked.setFilter({ currentTarget: { dataset: { filter: 'all' } } })
      fromUnlocked.loadAll = loadAll
      assert(fromUnlocked.data.filter === 'all', 'tap 全部 applies immediately')
      assert(fromUnlocked.data.listFilter === 'unlocked', 'the previous list stays visible while 全部 is pending')
      assert(!emptyState(fromUnlocked), 'no empty state while the first 全部 request is pending')
      assert(wx.getStorageSync('nadou.searchesFilterPref') === 'all', 'tap 全部 is saved')
      assert(waitAll.length === 1, 'switching to 全部 starts an all-list request')
      waitAll[0]({ total: 2, items: [searchRow('fatal', 3, 0, '致命筹码')] })
      return allJob.then(function () {
        assert(fromUnlocked.data.filter === 'all', '全部 response keeps 全部 selected')
        assert(dayKeys(fromUnlocked) === 'fatal', '全部 response writes the 全部 list, got ' + dayKeys(fromUnlocked))
        waitUnlocked[0]({
          total: 20,
          items: [prog('earth', '流浪地球', 0, 1)]
        })
        return slowUnlocked.then(function () {
          assert(fromUnlocked.data.filter === 'all', 'a late 已解锁 response must not restore the filter')
          assert(dayKeys(fromUnlocked) === 'fatal', 'a late 已解锁 response must not replace the 全部 list, got ' + dayKeys(fromUnlocked))
          assert(orderOf(fromUnlocked).indexOf('流浪地球') === -1, 'a late 已解锁 response must not write the unlocked list')
          var fromAll = boot()
          fromAll._filterChosen = true
          fromAll.setData({
            filter: 'all',
            listFilter: 'all',
            readyAll: true,
            loaded: true,
            days: [{ day: '今天', key: 'today', rows: [{ key: 'old', label: '旧检索' }] }]
          })
          waitAll = []
          waitUnlocked = []
          var slowAll = fromAll.load()
          var unlockedJob
          var loadUnlocked = fromAll.loadUnlocked
          fromAll.loadUnlocked = function () {
            unlockedJob = loadUnlocked.apply(fromAll, arguments)
            return unlockedJob
          }
          fromAll.setFilter({ currentTarget: { dataset: { filter: 'unlocked' } } })
          fromAll.loadUnlocked = loadUnlocked
          assert(fromAll.data.filter === 'unlocked', 'tap 已解锁 applies immediately')
          assert(fromAll.data.listFilter === 'all', 'the previous list stays visible while 已解锁 is pending')
          assert(!emptyState(fromAll), 'no empty state while the first 已解锁 request is pending')
          waitUnlocked[0]({ total: 1, items: [prog('earth', '流浪地球', 0, 1)] })
          return unlockedJob.then(function () {
            assert(orderOf(fromAll) === 'earth|流浪地球', '已解锁 response writes the unlocked list, got ' + orderOf(fromAll))
            waitAll[0]({ total: 1, items: [searchRow('fatal', 3, 0, '致命筹码')] })
            return slowAll.then(function () {
              assert(fromAll.data.filter === 'unlocked', 'a late 全部 response must not restore the filter')
              assert(orderOf(fromAll) === 'earth|流浪地球', 'a late 全部 response must not replace the unlocked list')
              assert(dayKeys(fromAll) === 'old', 'a late 全部 response must not write the 全部 list, got ' + dayKeys(fromAll))
            })
          })
        })
      })
    })
  }).then(function () {
    restore()
  }, function (err) {
    restore()
    throw err
  })
}

// 线索页：从详情返回不重排、手动筛选记住、切换筛选不把列表清空。
var stability
try {
  stability = checkSearchesStability()
} catch (err) {
  fail(err && err.stack ? err.stack : String(err))
  stability = Promise.resolve()
}
stability.then(function () {
  if (failed) process.exit(1)
  console.log('miniprogram check ok')
}, function (err) {
  fail(err && err.stack ? err.stack : String(err))
  process.exit(1)
})
