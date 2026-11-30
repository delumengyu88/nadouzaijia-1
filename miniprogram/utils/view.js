function yuan(fen) {
  var n = Math.round(Number(fen) || 0)
  var sign = n < 0 ? '-' : ''
  n = Math.abs(n)
  var whole = Math.floor(n / 100)
  var cent = n % 100
  if (!cent) return sign + String(whole)
  if (cent < 10) return sign + whole + '.0' + cent
  return sign + whole + '.' + cent
}

function yuanLabel(fen) {
  return '¥' + yuan(fen)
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

function periodText(listing, unlocked) {
  if (unlocked) {
    var day = listing.last_seen_on || listing.first_seen_on || ''
    return day ? String(day).slice(0, 10) : ''
  }
  var period = listing.period || ''
  if (!period) return ''
  return period.indexOf('上架') === -1 ? period + '上架' : period
}

function decorateListing(listing, program) {
  var unlocked = !!program.unlocked
  var title = programTitle(program)
  var base = {
    listing_id: listing.listing_id,
    unlocked: unlocked,
    program_name: program.program_name,
    program_title: title,
    match: program.match || 'exact',
    matchText: matchText(program.match),
    period: periodText(listing, unlocked),
    platform_type: listing.platform_type || '',
    selected: false
  }
  if (!unlocked) {
    var blurUrl = String(listing.thumb_url || '')
    if (isPlaceholderShot(blurUrl) || isClearShot(blurUrl)) blurUrl = ''
    base.fakeName = fakeName(listing.listing_id)
    base.rest = listing.platform_type || ''
    base.masked = false
    base.mask = ''
    base.title = ''
    base.shot = ''
    base.thumb_url = blurUrl
    base.missingShot = !blurUrl
    base.platform_key = listing.listing_id
    return base
  }
  var clear = String(listing.image_url || '')
  if (!clear || isBlurShot(clear)) clear = ''
  var name = listing.platform_name || ''
  base.title = name
  base.masked = false
  base.mask = ''
  base.rest = name
  base.platform_key = listing.platform_raw || listing.platform_name || listing.listing_id
  base.image_url = clear
  base.shot = ''
  base.missingShot = !clear
  base.frame_pending = listing.frame_status === 'frame_pending' || !clear
  return base
}

function shotSource(row) {
  if (!row) return ''
  if (row.unlocked) return row.image_url || ''
  return row.thumb_url || ''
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
    platform_count: program.platform_count || (program.listings || []).length,
    selected: false,
    open: false,
    listings: (program.listings || []).map(function (row) {
      return decorateListing(row, titled)
    })
  }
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
  if (programs.length === 1) programs[0].open = true
  var exactListings = 0
  programs.forEach(function (program) {
    exactListings += program.listings.length
  })
  var fuzzyListings = 0
  return {
    searchId: (body && body.search_id) || opts.searchId || '',
    historical: !!opts.historical,
    misses: misses,
    programs: programs,
    single: programs.length === 1,
    empty: programs.length === 0,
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

function selectedLocked(programs) {
  return lockedPrograms(programs).filter(function (program) { return program.selected })
}

function selectedSources(programs) {
  var rows = []
  ;(programs || []).forEach(function (program) {
    if (!program.unlocked) return
    program.listings.forEach(function (row) {
      if (row.selected) rows.push(row)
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
  if (code === 'insufficient_beans') return '豆不足，请先充值'
  if (code === 'quote_changed') return '价格已变化，请重新确认'
  if (code === 'duplicate_open_order') return error.message || '已有处理中的订单'
  if (code === 'nothing_to_unlock') return '所选节目已解锁或没有结果'
  if (code === 'search_id_required') return '请从本次检索结果里解锁'
  if (code === 'pay_not_configured' || code === 'xpay_unavailable' || code === 'xpay_item_missing') return '支付暂未开通'
  if (code === 'cancel') return '已取消支付'
  if (code === 'bean_refund_unavailable' || code === 'clue_export_unavailable') return error.message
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
  if (kind === 'recharge') return '充值'
  if (kind === 'unlock') return '解锁'
  if (kind === 'source') return '获取来源'
  if (kind === 'adjust') return '调整'
  if (kind === 'refund') return '退款'
  if (kind === 'legacy') return '折算'
  return kind || ''
}

function ledgerSide(kind) {
  if (kind === 'recharge') return 'in'
  if (kind === 'unlock' || kind === 'source') return 'out'
  return 'other'
}

module.exports = {
  yuan: yuan,
  yuanLabel: yuanLabel,
  monthDay: monthDay,
  book: book,
  showTitle: showTitle,
  programTitle: programTitle,
  shotSource: shotSource,
  decorateListing: decorateListing,
  dateTime: dateTime,
  fileSize: fileSize,
  discountText: discountText,
  packageHint: packageHint,
  splitMask: splitMask,
  presentSearch: presentSearch,
  applyFilter: applyFilter,
  lockedPrograms: lockedPrograms,
  selectedLocked: selectedLocked,
  selectedSources: selectedSources,
  samePlatformDiscount: samePlatformDiscount,
  messageOf: messageOf,
  evidenceSteps: evidenceSteps,
  statusTone: statusTone,
  kindText: kindText,
  ledgerSide: ledgerSide,
  matchText: matchText
}
