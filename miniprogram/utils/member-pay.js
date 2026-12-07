// 会员下单：灵石铺和会员页共用。选档、降档、续费、升级确认、冻结和游客规则都在这里。
var guard = require('./guard')
var ui = require('./ui')
var view = require('./view')
var buy = require('./buy')

var DAY = 24 * 3600 * 1000

function day(ms) {
  var d = new Date(ms + 8 * 3600 * 1000)
  var m = d.getUTCMonth() + 1
  var dd = d.getUTCDate()
  return d.getUTCFullYear() + '-' + (m < 10 ? '0' : '') + m + '-' + (dd < 10 ? '0' : '') + dd
}

function currentOf(st) {
  if (!st || !st.active) return null
  return {
    id: st.tier_id,
    name: view.tierName(st.tier_title),
    expire: view.dateTime(st.expires_at).slice(0, 10),
    view: st.views_left,
    down: st.downloads_left
  }
}

function mount(page, st, packs) {
  var list = (st && st.tiers && st.tiers.length ? st.tiers : packs) || []
  page.state = st || null
  page.list = list
  var current = currentOf(st)
  page.setData({
    current: current,
    daysLeft: st && st.days_left != null ? st.days_left : 0,
    expiredText: st && st.expired ? '已过期' : ''
  })
  return list
}

function render(page, pick) {
  var list = page.list || []
  var current = page.data.current
  var curFen = -1
  list.forEach(function (t) { if (current && t.id === current.id) curFen = t.amount_fen })
  var rows = list.map(function (t) {
    var lower = curFen >= 0 && t.amount_fen < curFen
    var same = current && t.id === current.id
    var off = t.on_sale === false
    return {
      id: t.id,
      name: view.tierName(t.title),
      price: view.yuanLabel(t.amount_fen),
      days: t.days,
      view: t.view_quota,
      down: t.download_quota,
      lower: lower,
      off: off,
      state: (lower || off) ? 'dis' : (t.id === pick ? 'on' : ''),
      tag: off ? '已下架' : (lower ? '不支持降档' : (same ? '当前' : '')),
      tagTone: same ? 'dark' : '',
      action: (!lower && !off && current) ? ((same ? '续费 ' : '升级 ') + view.yuanLabel(t.amount_fen)) : view.yuanLabel(t.amount_fen)
    }
  })
  var chosen = rows.filter(function (r) { return r.id === pick && !r.lower && !r.off })[0]
  var patch = { tiers: rows, picked: chosen ? chosen.id : '' }
  if (!chosen) {
    patch.paySub = ''
    patch.payMain = '请选择档位'
    patch.payUntil = ''
  } else {
    var now = Date.now()
    var t = list.filter(function (x) { return x.id === chosen.id })[0]
    var views = t.view_quota
    var downs = t.download_quota
    var until = now + t.days * DAY
    var verb = '开通后'
    if (current && chosen.id === current.id) {
      views += Number(current.view) || 0
      downs += Number(current.down) || 0
      verb = '续费后'
      var exp = page.state && Date.parse(page.state.expires_at)
      if (exp) until = exp + t.days * DAY
    } else if (current) {
      verb = '升级后'
    }
    patch.paySub = verb + '查看 ' + views + ' 次 · 下载 ' + downs + ' 次'
    patch.payMain = chosen.name + ' ' + chosen.price
    patch.payUntil = '至 ' + day(until)
  }
  page.setData(patch)
  return !!chosen
}

function select(page, tierId) {
  var row = (page.data.tiers || []).filter(function (r) { return r.id === tierId })[0]
  if (row && row.off) {
    ui.tell('已下架档位到期后不可续费')
    return false
  }
  if (row && row.lower) {
    ui.tell('不支持降档，可以续费当前档位或升级')
    return false
  }
  return render(page, tierId)
}

function remember(page, payload) {
  try { wx.setStorageSync('nadou.pendingPay', payload) } catch (err) {}
}

function openMember(page, tierId) {
  if (page.data.paying) return
  if (page.data.frozen) {
    ui.tell('账户因退款冻结，请联系客服')
    return
  }
  if (!guard.loggedIn()) {
    remember(page, { page: page.data.payPage || 'member', kind: 'member', id: tierId })
    guard.ensure()
    return
  }
  if (!select(page, tierId)) return
  page.setData({ paySheet: memberSheet(page) })
}

function resume(page) {
  var raw = null
  try { raw = wx.getStorageSync('nadou.pendingPay') || null } catch (err) { raw = null }
  if (!raw || raw.page !== (page.data.payPage || 'member')) return
  if (!guard.loggedIn()) return
  try { wx.removeStorageSync('nadou.pendingPay') } catch (err) {}
  if (page.data.frozen) {
    ui.tell('账户因退款冻结，请联系客服')
    return
  }
  if (raw.kind === 'gem') {
    if (raw.qty) page.setData({ qty: Number(raw.qty) || 1 })
    if (page.price) page.price()
    if (page.openGemSheet) page.openGemSheet()
    return
  }
  if (raw.kind === 'member' && raw.id) openMember(page, raw.id)
}

function closedSheet() {
  return {
    show: false,
    kind: '',
    title: '',
    icon: '',
    name: '',
    sub: '',
    rows: [],
    note: '',
    total: ''
  }
}

function memberSheet(page) {
  var chosen = (page.data.tiers || []).filter(function (row) { return row.id === page.data.picked })[0]
  if (!chosen) return closedSheet()
  var tier = (page.list || []).filter(function (row) { return row.id === chosen.id })[0] || {}
  var current = page.data.current
  var sub = (tier.days || chosen.days) + ' 天 · 查看 ' + chosen.view + ' 次 · 下载 ' + chosen.down + ' 次'
  var until = String(page.data.payUntil || '').replace(/^至\s*/, '')
  var after = String(page.data.paySub || '').replace(/^(开通后|续费后|升级后)/, '')
  var title = '开通会员'
  var rows = [
    { k: '有效期', v: (tier.days || chosen.days) + ' 天，至 ' + until },
    { k: '支付方式', v: '微信支付' }
  ]
  var note = ''
  if (current && chosen.id === current.id) {
    title = '续费会员'
    rows = [
      { k: '当前剩余', v: '查看 ' + current.view + ' 次 · 下载 ' + current.down + ' 次' },
      { k: '续费后', v: after },
      { k: '新到期日', v: until }
    ]
  } else if (current) {
    title = '确认升级'
    note = '升级按新档全价付款，原剩余天数和次数作废。'
    rows = [
      { k: '当前档位', v: current.name + '会员 · 剩 ' + (page.data.daysLeft || 0) + ' 天' },
      { k: '升级后', v: after },
      { k: '到期日', v: until }
    ]
  }
  return {
    show: true,
    kind: 'member',
    title: title,
    icon: 'star',
    name: chosen.name + '会员',
    sub: sub,
    rows: rows,
    note: note,
    total: chosen.price
  }
}

function pay(page) {
  if (!page.data.picked) return
  openMember(page, page.data.picked)
}

function settle(page) {
  if (page.data.paying || !page.data.picked) return
  var tierId = page.data.picked
  page.setData({ paying: true, paySheet: closedSheet() })
  buy.member(tierId).then(function (done) {
    page.setData({ paying: false })
    ui.tell(done.arrived ? '会员已生效' : '支付结果确认中，请稍后查看')
    if (done.arrived) {
      try { wx.setStorageSync('nadou.payHint', '会员已生效，可以用会员次数解锁') } catch (err) {}
    }
    page.setData({ picked: '' })
    page.want = ''
    if (page.load) page.load()
  }, function (error) {
    page.setData({ paying: false })
    ui.fail(error)
    if (page.load) page.load()
  })
}

module.exports = {
  mount: mount,
  render: render,
  select: select,
  pay: pay,
  settle: settle,
  openMember: openMember,
  resume: resume,
  closedSheet: closedSheet
}
