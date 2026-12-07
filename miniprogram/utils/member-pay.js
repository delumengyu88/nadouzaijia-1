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
      tagTone: same ? 'dark' : ''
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

function pay(page) {
  if (page.data.paying || !page.data.picked) return
  if (page.data.frozen) {
    ui.tell('账户因退款冻结，请联系客服')
    return
  }
  if (!page.data.agreed) {
    ui.tell('请先阅读并同意协议')
    return
  }
  if (!guard.ensure()) return
  var current = page.data.current
  if (current && page.data.picked !== current.id) {
    var row = page.data.tiers.filter(function (r) { return r.id === page.data.picked })[0]
    page.setData({
      sheet: 'upgrade',
      upName: row ? row.name : '',
      upPrice: row ? row.price : '',
      upDays: row ? row.days : 30
    })
    return
  }
  settle(page)
}

function settle(page) {
  if (page.data.paying || !page.data.picked) return
  var tierId = page.data.picked
  page.setData({ paying: true, sheet: '' })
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
  settle: settle
}
