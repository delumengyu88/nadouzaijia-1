// 协议正文。线上以后台「协议管理」发布的最新版本为准（/api/v3/agreements/{slug}），
// 这里内置同一份定稿正文（docs-data.js，由 scripts/gen_agreement_docs.py 生成）作离线 / 失败兜底。
var data = require('./docs-data')
var request = require('../api/request')

var SLUG = { user: 'service', privacy: 'privacy', member: 'gems_membership' }
var IDS = ['user', 'privacy', 'member']
var ERRAND = {
  title: '跑腿说明',
  sections: [
    { h: '服务范围', ps: ['获取来源用于核查侵权视频的传播来源与上游渠道。委托取证由专人录屏公证并交付材料。'] },
    { h: '价格与交付', ps: ['获取来源同一平台第 2 条起半价。委托取证按交付时效分档，价格以页面展示为准。'] },
    { h: '退款', ps: ['取证失败按页面说明扣除约定费用后退还余款。具体规则以《飞刀帮用户服务协议》为准。'] }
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
