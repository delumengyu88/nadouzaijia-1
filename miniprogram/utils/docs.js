// 协议正文。线上以后台「协议管理」发布的最新版本为准（/api/v3/agreements/{slug}），
// 这里内置同一份定稿正文（docs-data.js，由 scripts/gen_agreement_docs.py 生成）作离线 / 失败兜底。
var data = require('./docs-data')
var request = require('../api/request')

var SLUG = { user: 'service', privacy: 'privacy', member: 'gems_membership', errand: 'errand' }
var IDS = ['user', 'privacy', 'member']

function slugOf(id) {
  if (id === 'recharge') id = 'member' // 老链接
  if (SLUG[id]) return SLUG[id]
  return data.docs[id] ? id : ''
}

function list(group) {
  if (group === 'guide') {
    return [
      { id: 'member', title: data.docs.gems_membership.title },
      { id: 'errand', title: data.docs.errand.title }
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
  if (!slug) return Promise.resolve(fallback)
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
