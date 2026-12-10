// 联系客服页「常见问题」：问题与回答的文字沿用后台「客服设置」里保存的常见问题，
// 其中的价格、天数、档位数按 /api/v3/pricing 的当前配置替换，后台改价后这里跟着变。
// 取证档位标题含「测试」的是测试档，不计入起价和档位数。
var view = require('./view')

var CN = ['零', '一', '两', '三', '四', '五', '六', '七', '八', '九', '十']
var SOURCE_ANSWER = '查明视频由谁提供，维权直达源头｜同平台第 2 条起半价'

function yuan(fen) {
  return view.yuanLabel(fen)
}

function isNum(v) {
  return v !== undefined && v !== null && v !== '' && isFinite(Number(v))
}

function realEvidenceTiers(pricing) {
  return (pricing.evidence_tiers || []).filter(function (t) {
    return String(t.title || '').indexOf('测试') < 0
  })
}

function sourceAnswer() {
  return SOURCE_ANSWER
}

function evidenceAnswer(pricing) {
  var tiers = realEvidenceTiers(pricing)
  if (!tiers.length) return ''
  var low = tiers.reduce(function (m, t) { return Math.min(m, Number(t.amount_fen)) }, Number(tiers[0].amount_fen))
  var hours = tiers.reduce(function (m, t) { return Math.max(m, Number(t.hours) || 0) }, 0)
  var week = tiers.filter(function (t) { return Number(t.hours) === hours })[0] || {}
  var weekName = String(week.title || '').replace(/内?交付$/, '') || '一周'
  var count = CN[tiers.length] || String(tiers.length)
  var text = yuan(low) + ' 起，按交付时效分' + count + '档，只能微信支付。'
  if (isNum(pricing.evidence_fail_fee_fen)) {
    text += '取证失败（平台已下架、无法完成录屏公证）扣 ' + yuan(pricing.evidence_fail_fee_fen) + '，其余原路退回。'
  }
  if (hours) {
    text += '超时按实际用时退差价，超过 ' + hours + ' 小时按' + weekName + '档算，' + weekName + '档不退。'
  }
  return text
}

function memberDays(pricing) {
  var days = []
  ;(pricing.member_tiers || []).forEach(function (t) {
    var d = Number(t.days)
    if (d > 0 && days.indexOf(d) < 0) days.push(d)
  })
  return days.length === 1 ? days[0] : 0
}

function render(faq, pricing) {
  var p = pricing || null
  return (faq || []).map(function (item) {
    var q = item.q || ''
    var a = item.a || ''
    if (q.indexOf('获取来源') >= 0) {
      a = sourceAnswer()
    } else if (p && q.indexOf('委托取证') >= 0) {
      a = evidenceAnswer(p) || a
    } else if (p && q.indexOf('会员怎么算') >= 0) {
      var days = memberDays(p)
      if (days) a = a.replace(/\d+ 天/g, days + ' 天')
    } else if (p && q.indexOf('灵石怎么退') >= 0 && isNum(p.gem_fen)) {
      a = a.replace(/每个 ¥[\d.]+/g, '每个 ' + yuan(p.gem_fen))
    } else if (p && q.indexOf('搜索收费') >= 0 && isNum(p.unlock_beans)) {
      a = a.replace(/\d+ 灵石解锁/g, p.unlock_beans + ' 灵石解锁')
    }
    return { q: q, a: a }
  })
}

module.exports = { render: render, SOURCE_ANSWER: SOURCE_ANSWER }
