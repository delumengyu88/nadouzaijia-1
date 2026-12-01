var request = require('./request')
var media = require('../utils/media')

function requestId() {
  var raw = 'r' + Date.now().toString(36) + Math.random().toString(36).slice(2)
  raw = raw.replace(/[^A-Za-z0-9_.:-]/g, '')
  if (raw.length < 8) raw = (raw + '00000000').slice(0, 8)
  return raw.slice(0, 64)
}

function home() {
  return request('/api/v3/home', null, { public: true })
}

function support() {
  return request('/api/v3/support', null, { public: true })
}

function pricing() {
  return request('/api/v3/pricing', null, { public: true })
}

function parseTitles(body, contentType) {
  return request('/api/v3/search/parse', body, {
    method: 'POST',
    raw: true,
    header: { 'Content-Type': contentType || 'text/plain' }
  })
}

function search(names) {
  return request('/api/v3/search', { names: names }, { method: 'POST' })
}

function searches(limit, offset) {
  return request('/api/v3/searches', { limit: limit || 20, offset: offset || 0 })
}

function searchDetail(id) {
  return request('/api/v3/searches/' + id)
}

function unlockQuote(programs, searchId) {
  // 当次检索解锁必须带 search_id。书面样例省略了该字段，当前分支在 search 口径下会返回 search_id_required。
  return request('/api/v3/unlock/quote', { programs: programs, search_id: searchId }, { method: 'POST' })
}

function unlock(programs, searchId, requestIdValue, expectedTotal) {
  var body = { programs: programs, search_id: searchId, request_id: requestIdValue }
  if (expectedTotal !== undefined && expectedTotal !== null) body.expected_total = expectedTotal
  return request('/api/v3/unlock', body, { method: 'POST' })
}

function unlocks(limit, offset) {
  return request('/api/v3/unlocks', { limit: limit || 20, offset: offset || 0 })
}

function clues(limit, offset) {
  return request('/api/v3/clues', { limit: limit || 50, offset: offset || 0 })
}

function exportClues(programName) {
  // 线索记录整单下载 / 单个节目下载：GET /api/v3/clues/export[?program_name=]，返回 xlsx。
  var url = '/api/v3/clues/export'
  if (programName) url += '?program_name=' + encodeURIComponent(programName)
  return media.openDoc(url, 'xlsx')
}

function listing(id) {
  return request('/api/v3/listings/' + id)
}

function beans(limit, beforeId) {
  var query = { limit: limit || 30 }
  if (beforeId) query.before_id = beforeId
  return request('/api/v3/beans', query)
}

function requestBeanRefund() {
  // TODO(api): 未使用的豆按实付金额原路退还。后台可以退，用户端 /api/v3 仍没有申请接口。
  var error = new Error('退还接口尚未开通，请联系客服办理未使用豆的退还')
  error.code = 'bean_refund_unavailable'
  return Promise.reject(error)
}

function packages() {
  return request('/api/v3/recharge/packages', null, { public: true })
}

function recharge(packageId, requestIdValue, code, clientOs) {
  var body = { package_id: packageId, client_os: clientOs || 'android' }
  if (requestIdValue) body.request_id = requestIdValue
  if (code) body.code = code
  return request('/api/v3/recharge/orders', body, { method: 'POST' })
}

function sourceQuote(ids) {
  return request('/api/v3/source/quote', { listing_ids: ids }, { method: 'POST' })
}

function sourceOrder(ids, requestIdValue, expectedTotal, code, contact) {
  var body = { listing_ids: ids, request_id: requestIdValue }
  if (expectedTotal !== undefined && expectedTotal !== null) body.expected_total = expectedTotal
  if (code) body.code = code
  if (contact) Object.assign(body, contact)
  return request('/api/v3/source/orders', body, { method: 'POST' })
}

function evidenceOrder(listingId, requestIdValue, code, clientOs, contact) {
  var body = { listing_id: listingId, client_os: clientOs || 'android' }
  if (requestIdValue) body.request_id = requestIdValue
  if (code) body.code = code
  if (contact) Object.assign(body, contact)
  return request('/api/v3/evidence/orders', body, { method: 'POST' })
}

function orders(kind, limit, offset) {
  return request('/api/v3/orders', { kind: kind, limit: limit || 20, offset: offset || 0 })
}

function order(no) {
  return request('/api/v3/orders/' + no)
}

function sync(no) {
  return request('/api/v3/orders/' + no + '/sync', {}, { method: 'POST' })
}

module.exports = {
  requestId: requestId,
  home: home,
  support: support,
  pricing: pricing,
  parseTitles: parseTitles,
  search: search,
  searches: searches,
  searchDetail: searchDetail,
  unlockQuote: unlockQuote,
  unlock: unlock,
  unlocks: unlocks,
  clues: clues,
  exportClues: exportClues,
  listing: listing,
  beans: beans,
  requestBeanRefund: requestBeanRefund,
  packages: packages,
  recharge: recharge,
  sourceQuote: sourceQuote,
  sourceOrder: sourceOrder,
  evidenceOrder: evidenceOrder,
  orders: orders,
  order: order,
  sync: sync
}
