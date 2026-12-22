// 协议正文。线上以后台「协议管理」发布的最新版本为准（/api/v3/agreements/{slug}），
// 这里内置同一份定稿正文（docs-data.js，由 scripts/gen_agreement_docs.py 生成）作离线 / 失败兜底。
var data = require('./docs-data')
var request = require('../api/request')

var SLUG = { user: 'service', privacy: 'privacy', member: 'gems_membership' }
var IDS = ['user', 'privacy', 'member']
var ERRAND = {
  title: '跑腿说明',
  sections: [
    {
      h: '一、服务范围',
      ps: [
        '获取来源：对疑似侵权视频的传播来源与上游渠道进行人工核查验证。',
        '委托取证：依据你的委托，由专人完成录屏公证并向你交付取证材料。'
      ]
    },
    {
      h: '二、价格与支付',
      ps: [
        '获取来源：同一平台第 1 条 ¥199，第 2 条起半价（¥99.5/条）。',
        '委托取证：按交付时效分两档——一周内交付 ¥499、48 小时内交付 ¥999。具体价格以小程序下单页面展示为准。',
        '跑腿服务仅支持微信支付，不支持使用灵石抵扣。'
      ]
    },
    {
      h: '三、下单与交付',
      ps: [
        '下单时需填写联系手机号或微信号，仅用于客服沟通与结果交付；提交后可在「我的 → 跑腿订单」查看处理进度。',
        '委托取证的交付时效自付款成功起按 7×24 小时连续计时。',
        '未付款的跑腿订单超过 7 天将自动关闭。'
      ]
    },
    {
      h: '四、退款与售后',
      ps: [
        '取证失败（因目标平台已下架导致无法完成录屏公证）：扣除 ¥200 基础费用，其余款项原路退回。',
        '取证超时：48 小时档超时交付的，按实际用时退还差价；超过 168 小时按一周档标准结算。一周档不因超时退款，平台会继续完成交付。',
        '订单售后或退款事宜请联系平台客服，由客服核实后原路办理。'
      ]
    },
    {
      h: '五、其他说明',
      ps: [
        '用户发起委托前，应确保对目标内容享有合法权利或已取得合法授权。',
        '来源核查结果与取证材料供维权使用，完整法律条款以《飞刀帮用户服务协议》为准。'
      ]
    }
  ]
}

function slugOf(id) {
  if (id === 'recharge') id = 'member' // 老链接
  if (id === 'errand') return 'errand'
  if (SLUG[id]) return SLUG[id]
  return data.docs[id] ? id : ''
}

function list(group) {
  if (group === 'guide') {
    return [
      { id: 'member', title: data.docs.gems_membership.title },
      { id: 'errand', title: ERRAND.title }
    ]
  }
  if (group === 'legal') {
    return [
      { id: 'user', title: data.docs.service.title },
      { id: 'privacy', title: data.docs.privacy.title }
    ]
  }
  return IDS.map(function (id) { return { id: id, title: data.docs[SLUG[id]].title } })
}

function get(id) {
  if (id === 'errand') return { title: ERRAND.title, updated: data.updated, version: 1, sections: ERRAND.sections }
  var slug = slugOf(id)
  var doc = slug ? data.docs[slug] : null
  if (!doc) return null
  return { title: doc.title, updated: data.updated, version: 1, sections: doc.sections }
}

function day(iso) {
  var m = /^(\d{4}-\d{2}-\d{2})/.exec(String(iso || ''))
  return m ? m[1] : ''
}

// 取线上最新版；失败时 resolve 内置正文（不抛错），页面始终有字可看。
function fetch(id) {
  var slug = slugOf(id)
  var fallback = get(id)
  if (!slug || slug === 'errand') return Promise.resolve(fallback)
  return request('/api/v3/agreements/' + slug, null, { public: true }).then(function (body) {
    if (!body || !body.sections || !body.sections.length) return fallback
    return {
      title: body.title || (fallback && fallback.title) || '协议',
      updated: day(body.updated_at) || (fallback && fallback.updated) || '',
      version: body.version || 1,
      sections: body.sections,
      live: true
    }
  }, function () { return fallback })
}

module.exports = { list: list, get: get, fetch: fetch, UPDATED: data.updated }
