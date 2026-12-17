function yuan(fen) {
  var n = Math.round(Number(fen) || 0)
  var sign = n < 0 ? '-' : ''
  n = Math.abs(n)
  var whole = Math.floor(n / 100)
  var cent = n % 100
  if (!cent) return sign + String(whole)
  var text = cent < 10 ? whole + '.0' + cent : whole + '.' + cent
  return sign + text.replace(/0$/, '')
}

function yuanLabel(fen) {
  return '¥' + yuan(fen)
}

// 档位名统一去掉结尾的「会员」：后台可能填「标准」也可能填「标准会员」，页面里自己再拼「会员」，避免出现「标准会员会员」。
function tierName(title) {
  return String(title || '').replace(/\s*会员\s*$/, '')
}

function monthDay(value) {
  var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value || ''))
  if (!m) return ''
  return Number(m[2]) + '月' + Number(m[3]) + '日'
}

function book(name) {
  var text = String(name || '').trim()
  if (!text) return ''
  if (text.charAt(0) === '《' && text.charAt(text.length - 1) === '》') return text
  return '《' + text + '》'
}

function showTitle(name) {
  var text = name == null ? '' : String(name)
  if (!text) return ''
  if (text.charAt(0) === '《' && text.charAt(text.length - 1) === '》') return text
  return '《' + text + '》'
}

function programTitle(program) {
  if (!program) return ''
  if (typeof program.program_title === 'string' && program.program_title !== '') return program.program_title
  if (program.program_name == null) return ''
  return String(program.program_name)
}

var FAKE_NAMES = ['蓝海放映', '星河视界', '云岚剧场', '晴川影院', '南风频道', '拾光屏幕', '晚风放映', '青禾视界']

function fakeName(id) {
  var text = String(id || '')
  var hash = 0
  var i
  for (i = 0; i < text.length; i++) hash = (hash * 33 + text.charCodeAt(i)) >>> 0
  return FAKE_NAMES[hash % FAKE_NAMES.length]
}

function isClearShot(url) {
  var text = String(url || '')
  return /(?:^|[?&])variant=shot(?:&|$)/.test(text) || text.indexOf('/shot/') !== -1
}

function isBlurShot(url) {
  var text = String(url || '')
  return /(?:^|[?&])variant=blur(?:&|$)/.test(text) || text.indexOf('/blur/') !== -1 || text.indexOf('placeholder-blur') !== -1
}

function isPlaceholderShot(url) {
  var text = String(url || '')
  return !text || text.indexOf('placeholder-blur') !== -1
}

function dateTime(iso) {
  var matched = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/.exec(String(iso || ''))
  return matched ? matched[1] + ' ' + matched[2] : ''
}

function fileSize(bytes) {
  var n = Number(bytes) || 0
  if (!n) return ''
  if (n < 1024) return n + ' B'
  if (n < 1024 * 1024) return Math.round(n / 1024) + ' KB'
  return (n / 1024 / 1024).toFixed(1) + ' MB'
}

function discountText(rate) {
  var n = Number(rate)
  if (!isFinite(n) || n >= 0.99) return '原价'
  var zhe = Math.round(n * 10)
  if (Math.abs(n * 10 - zhe) > 0.05) zhe = Math.round(n * 100) / 10
  return zhe + '折'
}

function packageHint(rate) {
  var n = Number(rate)
  if (isFinite(n) && n <= 0.5) return '最低五折'
  return '多买更划算'
}

function splitMask(label) {
  var text = String(label || '')
  var at = text.indexOf('XXXX')
  if (at < 0) return { masked: false, mask: '', rest: text, full: text }
  return { masked: true, mask: 'XXXX', rest: text.slice(at + 4), full: text }
}

function matchText(match) {
  return match === 'fuzzy' ? '模糊匹配' : '精准匹配'
}

var BIG_CARRIERS = { '电信': 1, '联通': 1, '移动': 1 }

function listedDay(value) {
  var matched = /^(\d{4}-\d{2}-\d{2})/.exec(String(value || ''))
  return matched ? matched[1] : ''
}

function listedLabel(day) {
  return day ? '上架 ' + day : ''
}

function blockCount(label) {
  var i = 0
  while (label.charAt(i) === '█') i++
  return i
}

// 未解锁：每个遮挡字一块灰条，运营商词和后面的字、类型保持清晰。整段 XXXX 仍只露类型。
function lockedVisible(listing) {
  var label = String((listing && listing.platform_label) || '')
  var type = String((listing && listing.platform_type) || '').trim()
  var blocks = blockCount(label)
  if (blocks) {
    var rest = label.slice(blocks)
    if (type && rest.indexOf(type) < 0) rest = rest ? rest + ' ' + type : type
    return rest
  }
  if (label.indexOf('XXXX') < 0 && label) {
    // 4.0.7：未解锁节目里前 3 个 APP 后端下发真名，这一行旁边已有 APP 标签，不再追加「 APP」。
    // 4.0.8：第 4 个起的 APP（免费名单里的也一样）后端只给「XXXX APP」，走下面的打码分支。
    if (type === 'APP') return label
    if (type && label.indexOf(type) < 0) return label + ' ' + type
    return label
  }
  if (label.indexOf('厂商应用') !== -1) return '厂商应用'
  if (type === '待分类' || (label.indexOf('平台') !== -1 && type !== 'IPTV' && type !== 'OTT' && type !== '有线' && type !== '小程序')) {
    type = '平台'
  }
  var carrier = String((listing && listing.carrier) || '')
  if (!BIG_CARRIERS[carrier]) {
    carrier = ''
    ;['电信', '联通', '移动'].forEach(function (word) {
      if (!carrier && label.indexOf(word) !== -1) carrier = word
    })
  }
  if (carrier && type) return carrier + ' ' + type
  return type || carrier || '平台'
}

function lockedBlocks(listing) {
  var n = blockCount(String((listing && listing.platform_label) || ''))
  var out = []
  var i
  for (i = 0; i < n; i++) out.push(i)
  return out
}

function lockedCover(listing) {
  var label = String((listing && listing.platform_label) || '')
  if (blockCount(label) || label.indexOf('XXXX') >= 0) return true
  return false
}

function periodText(listing, unlocked) {
  if (unlocked) {
    var day = listing.last_seen_on || listing.first_seen_on || ''
    return day ? String(day).slice(0, 10) : ''
  }
  var period = listing.period || ''
  if (!period) return ''
  return period.indexOf('上架') === -1 ? period + '上架' : period
}

function decorateListingRow(listing, program) {
  // 3.9.0：逐行判断。APP 平台行后端直接给明文（unlocked: true），其余行付费后才有平台名和截图。
  // 老接口没有逐行字段时，沿用节目级 unlocked。
  var unlocked = listing.unlocked === undefined ? !!program.unlocked : !!listing.unlocked
  var title = programTitle(program)
  var base = {
    listing_id: listing.listing_id,
    unlocked: unlocked,
    program_name: program.program_name,
    program_title: title,
    match: program.match || 'exact',
    matchText: matchText(program.match),
    // 3.9：不再显示「近 X 个月上架」；分组按 APP / 其他（IPTV、OTT、有线）
    group: listing.group || (listing.platform_type === 'APP' ? 'APP' : '其他'),
    // 4.0.8：免费 APP 排到第 4 个以后会被打码（unlocked: false），这时按锁定行处理，不进 APP 直接展示组
    app: listing.group === 'APP' && listing.unlocked !== false,
    carrier: listing.carrier || '',
    platform_type: listing.platform_type || '',
    isApp: String(listing.platform_type || '').trim() === 'APP',
    first: listing.first_seen_on ? String(listing.first_seen_on).slice(0, 10) : '',
    last: listing.last_seen_on ? String(listing.last_seen_on).slice(0, 10) : '',
    listed: '',
    is_new: !!listing.is_new,
    selected: false,
    delisted: false,
    typeLabel: listing.platform_type || (listing.group || (listing.platform_type === 'APP' ? 'APP' : '其他')),
    shelf: '',
    visible: '',
    dateText: '',
    paywall: false,
    blocks: [],
    cover: false
  }
  if (listing.delisted) {
    var shown = listing.platform_name || listing.platform_label || '已下架'
    base.delisted = true
    base.unlocked = false
    base.name = shown
    base.title = shown
    base.rest = shown
    base.app = (listing.group || '') === 'APP'
    base.shot = ''
    base.thumb_url = ''
    base.missingShot = true
    base.visible = shown
    base.first = listing.first_seen_on ? String(listing.first_seen_on).slice(0, 10) : ''
    base.listed = base.last || base.first
    base.dateText = listedLabel(base.listed)
    return base
  }
  if (!unlocked) {
    var blurUrl = String(listing.thumb_url || '')
    if (isPlaceholderShot(blurUrl) || isClearShot(blurUrl)) blurUrl = ''
    base.fakeName = fakeName(listing.listing_id)
    base.visible = lockedVisible(listing)
    base.rest = base.visible
    base.blocks = lockedBlocks(listing)
    base.cover = lockedCover(listing)
    base.name = ''
    base.masked = true
    base.mask = ''
    base.title = ''
    base.shot = ''
    base.thumb_url = blurUrl
    base.missingShot = !blurUrl
    base.shelf = ''
    base.dateText = ''
    base.paywall = !!program.unlocked
    base.platform_key = listing.listing_id
    return base
  }
  var clear = String(listing.image_url || '')
  if (!clear || isBlurShot(clear)) clear = ''
  var name = listing.platform_name || ''
  base.title = name
  base.name = name
  base.masked = false
  base.mask = ''
  base.rest = name
  base.platform_key = listing.platform_raw || listing.platform_name || listing.listing_id
  base.image_url = clear
  base.shot = ''
  base.visible = name
  base.listed = base.last || base.first
  base.dateText = listedLabel(base.listed)
  base.missingShot = !clear
  base.frame_pending = listing.frame_status === 'frame_pending' || !clear
  return base
}

// 4.0.6：这一行显示的平台名本身就是「APP」时，不再重复加 APP 标签。
function decorateListing(listing, program) {
  var row = decorateListingRow(listing, program)
  var shown = String((row.unlocked || row.delisted ? row.name : row.visible) || '').trim()
  row.isApp = row.isApp && shown !== 'APP'
  return row
}

function shotSource(row) {
  if (!row) return ''
  if (row.unlocked) return row.image_url || ''
  return row.thumb_url || ''
}

// 列表用的截图地址。免费或已解锁用清晰图，未解锁用鉴权模糊图。没有图或只是占位图时返回空。
function listingShotUrl(listing) {
  if (!listing) return ''
  var unlocked = !!listing.unlocked
  var url = unlocked ? String(listing.image_url || '') : String(listing.thumb_url || '')
  if (isPlaceholderShot(url)) return ''
  if (unlocked && isBlurShot(url)) return ''
  if (!unlocked && isClearShot(url)) return ''
  return url
}

function lockedOf(program) {
  if (typeof program.locked_count === 'number') return program.locked_count
  if (program.unlocked) return 0
  return program.platform_count || (program.listings || []).length
}

function lockedText(program) {
  var locked = lockedOf(program)
  var total = program.platform_count || (program.listings || []).length
  if (locked >= total) return '平台名称和截图已隐藏 / 用 1 灵石解锁后查看全部 ' + total + ' 个平台'
  return 'APP 平台已直接展示 / 另有 ' + locked + ' 个平台（有线、IPTV、OTT 等）需用 1 灵石解锁后查看'
}

// 头部统计的顺序和名称（0 不显示）
var GROUPS = [
  { key: 'APP', label: 'APP' },
  { key: '联通', label: '联通' },
  { key: '移动', label: '移动' },
  { key: '电信', label: '电信' },
  { key: '有线', label: '有线' },
  { key: 'OTT', label: 'OTT' },
  { key: '其他', label: '其他' }
]

function groupCountsOf(program) {
  if (program.group_counts) return program.group_counts
  var out = {}
  ;(program.listings || []).forEach(function (row) {
    var g = row.group || (row.platform_type === 'APP' ? 'APP' : '其他')
    out[g] = (out[g] || 0) + 1
  })
  return out
}

function shownCounts(list) {
  var sum = {}
  ;(list || []).forEach(function (counts) {
    Object.keys(counts || {}).forEach(function (k) {
      var key = GROUPS.some(function (g) { return g.key === k }) ? k : '其他'
      sum[key] = (sum[key] || 0) + (Number(counts[k]) || 0)
    })
  })
  return GROUPS.filter(function (g) { return sum[g.key] > 0 }).map(function (g) {
    return { key: g.key === 'APP' ? 'app' : g.key, label: g.label, n: sum[g.key] }
  })
}

function countText(counts) {
  return shownCounts([counts]).map(function (c) { return c.label + ' ' + c.n }).join(' · ')
}

function decorateProgram(program, query) {
  var unlocked = !!program.unlocked
  var titled = Object.assign({}, program, { program_title: programTitle(program) })
  return {
    program_name: program.program_name,
    program_title: titled.program_title,
    query: query || '',
    match: program.match === 'fuzzy' ? 'fuzzy' : 'exact',
    matchText: matchText(program.match),
    unlocked: unlocked,
    paid: !!program.paid,
    platform_count: program.platform_count || (program.listings || []).length,
    locked_count: lockedOf(program),
    lockedText: lockedText(program),
    new_count: Number(program.new_count) || 0,
    selected: false,
    open: false,
    listings: (program.listings || []).map(function (row) {
      return decorateListing(row, titled)
    }),
    group_counts: groupCountsOf(program),
    countText: countText(groupCountsOf(program))
  }
}

// 每个节目的行拆成 APP 组和 IPTV / OTT / 有线 组（引用同一行对象，选中状态共用）
function splitRows(program) {
  program.freeRows = program.listings.filter(function (row) { return row.app })
  program.lockRows = program.listings.filter(function (row) { return !row.app })
  return program
}

// 结果列表：已解锁的在前，打码的在后。单节目页和批量展开共用这一份。
function listRows(program) {
  var open = []
  var shut = []
  ;(program.listings || []).forEach(function (row) {
    if (row.unlocked || row.delisted) open.push(row)
    else shut.push(row)
  })
  program.rows = open.concat(shut)
  return program
}

function presentSearch(body, opts) {
  opts = opts || {}
  var programs = []
  var misses = []
  ;((body && body.results) || []).forEach(function (result) {
    var kept = (result.programs || []).filter(function (program) {
      return !program || program.match !== 'fuzzy'
    })
    if (!kept.length) {
      if (result.query) misses.push(result.query)
      return
    }
    kept.forEach(function (program) {
      programs.push(decorateProgram(program, result.query))
    })
  })
  var queryCount = Number((body && body.query_count) || 0)
  if (!queryCount) queryCount = ((body && body.results) || []).length
  var multi = queryCount > 1 || !!(opts && opts.batch)
  if (programs.length === 1 && !multi) programs[0].open = true
  var exactListings = 0
  programs.forEach(function (program) {
    exactListings += program.listings.length
  })
  var fuzzyListings = 0
  var empty = programs.length === 0 && (!multi || !misses.length)
  return {
    searchId: (body && body.search_id) || opts.searchId || '',
    historical: !!opts.historical,
    misses: misses,
    programs: programs,
    queryCount: queryCount,
    single: !empty && !multi && programs.length === 1,
    empty: empty,
    listingTotal: exactListings + fuzzyListings,
    exactListings: exactListings,
    fuzzyListings: fuzzyListings,
    lockedCount: programs.filter(function (program) { return !program.unlocked }).length
  }
}

function applyFilter(model, filter) {
  var programs = (model.programs || []).map(function (program) {
    var copy = Object.assign({}, program)
    copy.listings = program.listings.filter(function (row) {
      if (filter === 'exact') return program.match !== 'fuzzy'
      if (filter === 'fuzzy') return program.match === 'fuzzy'
      return true
    })
    return copy
  }).filter(function (program) { return program.listings.length })
  return programs
}

function lockedPrograms(programs) {
  return (programs || []).filter(function (program) { return !program.unlocked })
}

// A program can still be topped up after it was unlocked, when later platforms are locked.
function canUnlock(program) {
  if (!program) return false
  if (program.new_count) return true
  var rows = program.listings || []
  var i
  for (i = 0; i < rows.length; i++) {
    if (!rows[i].unlocked && !rows[i].delisted) return true
  }
  return !program.unlocked
}

function selectedLocked(programs) {
  return lockedPrograms(programs).filter(function (program) { return program.selected })
}

function selectedSources(programs) {
  var rows = []
  ;(programs || []).forEach(function (program) {
    program.listings.forEach(function (row) {
      if (row.unlocked && row.selected) rows.push(row)
    })
  })
  return rows
}

function samePlatformDiscount(rows, minPrograms) {
  var min = minPrograms || 2
  var platforms = {}
  var names = {}
  ;(rows || []).forEach(function (row) {
    platforms[row.platform_key] = true
    names[row.program_name] = true
  })
  return Object.keys(platforms).length === 1 && Object.keys(names).length >= min
}

function messageOf(error) {
  if (!error) return '请稍后再试'
  var code = error.code || ''
  var contact = require('./contact')
  var contactText = contact.message(code)
  if (contactText) return contactText
  if (code === 'unauthorized' || error.status === 401) return '请先登录'
  if (code === 'insufficient_beans') return '灵石不足，可以购买灵石或套餐'
  if (code === 'quote_changed') return '价格已变化，请重新确认'
  if (code === 'duplicate_open_order') return error.message || '已有处理中的订单'
  if (code === 'already_paid') return '该线索已付款'
  if (code === 'order_expired') return error.message || '这笔订单已超过支付时限，请重新下单'
  if (code === 'nothing_to_unlock') return '本次结果都已可查看，无需购买'
  if (code === 'member_views_used_up') return '本期会员查看次数已用完，可以用灵石解锁'
  if (code === 'member_required') return '请使用灵石解锁'
  if (code === 'no_downgrade') return '会员不支持降档，可以续费当前档位或升级'
  if (code === 'package_off_sale') return '这个商品已下架'
  if (code === 'gift_not_for_you') return '这个红包不是发给你的'
  if (code === 'gift_refunded') return '红包已过期，灵石已退回'
  if (code === 'search_id_required') return '请从本次检索结果里解锁'
  if (code === 'pay_not_configured' || code === 'xpay_unavailable' || code === 'xpay_item_missing') return '支付暂未开通'
  if (code === 'cancel') return '已取消支付'
  if (code === 'clue_export_unavailable') return error.message
  if (code === 'network') return '网络异常，请重试'
  if (error.message) return error.message
  return '服务暂不可用'
}

function evidenceSteps(status) {
  if (status === 'refunding' || status === 'refunded') {
    var done = status === 'refunded'
    return {
      refund: true,
      status: status,
      label: done ? '已退款' : '未取回 · 退款中',
      steps: [
        { label: '已接单', done: true, current: false },
        { label: '未取回', done: true, current: false },
        { label: done ? '已退款' : '退款中', done: done, current: !done }
      ]
    }
  }
  var order = ['pending', 'accepted', 'done']
  var labels = ['待处理', '已接单', '已完成']
  var index = order.indexOf(status)
  if (index < 0) index = 0
  return {
    refund: false,
    status: status,
    index: index,
    steps: labels.map(function (label, i) {
      return { label: label, done: i < index, current: i === index }
    })
  }
}

function statusTone(status) {
  if (status === 'done') return 'dark'
  if (status === 'paid') return ''
  if (status === 'refunding' || status === 'refunded') return 'pink'
  if (status === 'accepted') return 'ice'
  if (status === 'pending') return 'line'
  return ''
}

function kindText(kind) {
  if (kind === 'recharge') return '购买'
  if (kind === 'unlock') return '解锁'
  if (kind === 'source') return '获取来源'
  if (kind === 'adjust') return '调整'
  if (kind === 'refund') return '退款'
  if (kind === 'legacy') return '折算'
  if (kind === 'gift') return '红包'
  if (kind === 'gift_send') return '送出红包'
  if (kind === 'gift_back') return '红包退回'
  return kind || ''
}

function ledgerSide(kind) {
  if (kind === 'recharge' || kind === 'gift' || kind === 'gift_back' || kind === 'legacy') return 'in'
  if (kind === 'unlock' || kind === 'source' || kind === 'gift_send') return 'out'
  return 'other'
}

module.exports = {
  tierName: tierName,
  yuan: yuan,
  yuanLabel: yuanLabel,
  monthDay: monthDay,
  book: book,
  showTitle: showTitle,
  programTitle: programTitle,
  shotSource: shotSource,
  listingShotUrl: listingShotUrl,
  lockedVisible: lockedVisible,
  decorateListing: decorateListing,
  dateTime: dateTime,
  fileSize: fileSize,
  discountText: discountText,
  packageHint: packageHint,
  splitMask: splitMask,
  presentSearch: presentSearch,
  applyFilter: applyFilter,
  lockedPrograms: lockedPrograms,
  canUnlock: canUnlock,
  selectedLocked: selectedLocked,
  selectedSources: selectedSources,
  samePlatformDiscount: samePlatformDiscount,
  messageOf: messageOf,
  evidenceSteps: evidenceSteps,
  statusTone: statusTone,
  kindText: kindText,
  ledgerSide: ledgerSide,
  listedDay: listedDay,
  listedLabel: listedLabel,
  matchText: matchText,
  shownCounts: shownCounts,
  countText: countText,
  splitRows: splitRows,
  listRows: listRows
}
