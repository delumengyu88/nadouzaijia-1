// 订单记录（3.9 合成一页）和订单详情共用的文案。
// 状态颜色：待支付用提醒色，进行中浅青，完成描边灰，失败或退款粉色；类型标签统一灰色。订单号只在详情里显示。
var view = require('./view')

function tierShort(order) {
  var h = Number(order.tier_hours) || 0
  if (!h) return ''
  if (h === 168) return '一周'
  return h + ' 小时'
}

function isMember(order) {
  return order.kind === 'recharge' && (order.item_kind === 'pass' || order.package_id === 'member')
}

function kindText(order) {
  if (order.kind === 'evidence') return '委托取证' + (tierShort(order) ? ' · ' + tierShort(order) : '')
  if (order.kind === 'source') return '获取来源'
  if (order.kind === 'unlock') return '解锁'
  if (isMember(order)) return '会员'
  if (order.kind === 'recharge') return '灵石'
  return order.kind || ''
}

function refundParts(order) {
  var amount = Number(order.amount_fen) || 0
  var back = order.refund_fen === null || order.refund_fen === undefined ? null : Number(order.refund_fen)
  if (back === null) {
    var fee = Number(order.fail_fee_fen) || 0
    back = Math.max(0, amount - fee)
  }
  return { amount: amount, back: back, fee: Math.max(0, amount - back) }
}

function statusText(order) {
  var s = order.status
  if (order.kind === 'source' || order.kind === 'evidence') {
    if (s === 'unpaid') return '待付款'
    if (s === 'pending') return '待接单'
    if (s === 'accepted') return '已接单'
    if (s === 'done') return '已成交'
    if (s === 'closed' || s === 'refunded' || s === 'refunding') return '已作废'
  }
  if (s === 'unpaid') return '待支付'
  if (order.kind === 'evidence') {
    if (s === 'refunding' || s === 'refunded') {
      var r = refundParts(order)
      return s === 'refunded' ? '取证失败 · 已退 ' + view.yuanLabel(r.back) : '取证失败 · 退款中'
    }
    if (s === 'pending') return '待接单'
    if (s === 'accepted') return '取证中'
    if (s === 'done') return '已交付'
  }
  if (order.kind === 'source') {
    if (s === 'pending') return '待接单'
    if (s === 'accepted') return '处理中'
    if (s === 'done') return '已完成'
  }
  if (order.kind === 'unlock' && (s === 'paid' || s === 'done')) return '已完成'
  if (order.kind === 'recharge' && (s === 'paid' || s === 'done')) return isMember(order) ? '已支付' : '已到账'
  if (s === 'refunding') return '退款中'
  if (s === 'refunded') return '已退款'
  return order.status_text || ''
}

function tone(order) {
  var s = order.status
  if (s === 'unpaid') return 'warn'
  if (s === 'refunding' || s === 'refunded' || s === 'closed') return 'pink'
  if (s === 'pending' || s === 'accepted') return 'ice'
  if (s === 'done' || s === 'paid') return 'ok'
  return 'line'
}

function names(order) {
  var progs = []
  var plats = []
  ;(order.items || []).forEach(function (item) {
    if (item.program_name && progs.indexOf(item.program_name) < 0) progs.push(item.program_name)
    var p = item.platform_name || ''
    if (p && plats.indexOf(p) < 0) plats.push(p)
  })
  return { programs: progs, platforms: plats }
}

function memberProduct(order) {
  var item = (order.items || [])[0] || {}
  // Prefer the line item. A short order title of 「会员」 must not hide 「标准」.
  var candidates = [item.title, item.tier_title, order.tier_title, order.title]
  var i
  var name = ''
  for (i = 0; i < candidates.length; i++) {
    var raw = String(candidates[i] || '').replace(/\s*·\s*\d+\s*天\s*$/, '').trim()
    var stripped = view.tierName(raw)
    if (stripped) {
      name = stripped.slice(-2) === '会员' ? stripped : stripped + '会员'
      break
    }
  }
  if (!name) name = '会员'
  var days = item.days || order.days || 30
  return name + ' · ' + days + ' 天'
}

function title(order) {
  if (isMember(order)) return memberProduct(order)
  if (order.kind === 'recharge') return '购买 ' + (order.qty || order.beans || 1) + ' 灵石'
  var n = names(order)
  if (!n.programs.length) return order.order_no
  if (order.kind === 'unlock') {
    if (n.programs.length === 1) return view.book(n.programs[0])
    return view.book(n.programs[0]) + ' 等 ' + n.programs.length + ' 个节目'
  }
  var t = view.book(n.programs[0])
  if (n.programs.length > 1) t += ' 等 ' + n.programs.length + ' 个节目'
  if (n.platforms.length === 1) t += ' · ' + n.platforms[0]
  else if (n.platforms.length > 1) t += ' · ' + n.platforms[0] + ' 等'
  return t
}

function price(order) {
  if (order.kind === 'unlock') {
    if (order.paid_with === 'member' || order.channel === 'member') return (order.items || []).length + ' 次会员查看'
    return (order.beans || 0) + ' 灵石'
  }
  return view.yuanLabel(order.amount_fen)
}

module.exports = {
  kindText: kindText,
  statusText: statusText,
  tone: tone,
  title: title,
  price: price,
  names: names,
  refundParts: refundParts,
  tierShort: tierShort,
  isMember: isMember
}
