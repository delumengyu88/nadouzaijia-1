var filename = require('../utils/filename')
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

function inviteMe() {
  return request('/api/v3/invite/me')
}

function inviteShare() {
  return request('/api/v3/invite/share', null, { public: true })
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

function deviceId() {
  var id = ''
  try { id = wx.getStorageSync('nadou.deviceId') || '' } catch (err) { id = '' }
  if (!id || String(id).length < 8) {
    id = ('d' + Date.now().toString(36) + Math.random().toString(36).slice(2)).replace(/[^A-Za-z0-9]/g, '')
    if (id.length < 8) id = (id + 'devdevice1').slice(0, 16)
    id = id.slice(0, 32)
    try { wx.setStorageSync('nadou.deviceId', id) } catch (err) {}
  }
  return id
}

function search(names) {
  return request('/api/v3/search', { names: names }, { method: 'POST' })
}

function guestSearch(names) {
  return request('/api/v3/search/guest', { names: names }, {
    method: 'POST',
    public: true,
    header: { 'X-Device-Id': deviceId() }
  })
}

function searches(limit, offset, unlocked) {
  var query = { limit: limit || 20, offset: offset || 0 }
  if (unlocked) query.unlocked = 1
  return request('/api/v3/searches', query)
}

function unlockedPrograms(limit, offset, withListings) {
  var query = { limit: limit || 8, offset: offset || 0 }
  if (withListings) query.with_listings = 1
  return request('/api/v3/unlocked-programs', query)
}

function unlockedBadge() {
  return request('/api/v3/unlocked-programs/badge')
}

function markSearchSeen(id) {
  return request('/api/v3/searches/' + id + '/seen', {}, { method: 'POST' })
}

function announcementCurrent() {
  return request('/api/v3/announcements/current', null, { optionalAuth: true })
}

function announcementSeen(id) {
  return request('/api/v3/announcements/' + id + '/seen', {}, { method: 'POST' })
}

function createSearchJob(names, requestIdValue) {
  return request('/api/v3/search/jobs', { names: names, request_id: requestIdValue || requestId() }, { method: 'POST' })
}

function listSearchJobs(unnotified, limit) {
  return request('/api/v3/search/jobs', { unnotified: unnotified ? 1 : 0, limit: limit || 20 })
}

function getSearchJob(id) {
  return request('/api/v3/search/jobs/' + id)
}

function notifySearchJob(id) {
  return request('/api/v3/search/jobs/' + id + '/notified', {}, { method: 'POST' })
}

function searchDetail(id) {
  return request('/api/v3/searches/' + id)
}

function unlockQuote(programs, searchId) {
  // 当次检索解锁必须带 search_id。报价里有会员剩余查看次数（member_views_left）和 pay_with 建议。
  return request('/api/v3/unlock/quote', { programs: programs, search_id: searchId }, { method: 'POST' })
}

function unlock(programs, searchId, requestIdValue, expectedTotal, payWith) {
  // pay_with: auto（先扣会员查看次数，没有再扣灵石）| member | beans
  var body = { programs: programs, search_id: searchId, request_id: requestIdValue, pay_with: payWith || 'auto' }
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
  return media.openDoc(url, 'xlsx', filename.downloadName('线索记录表', 'xlsx'))
}

function listing(id) {
  return request('/api/v3/listings/' + id)
}

function beans(limit, beforeId) {
  var query = { limit: limit || 30 }
  if (beforeId) query.before_id = beforeId
  return request('/api/v3/beans', query)
}

function packages() {
  return request('/api/v3/recharge/packages', null, { public: true })
}

function recharge(packageId, requestIdValue, code, clientOs, qty, unlock) {
  var body = { package_id: packageId || 'gem', client_os: clientOs || 'android', qty: qty || 1 }
  if (requestIdValue) body.request_id = requestIdValue
  if (code) body.code = code
  if (unlock && unlock.search_id && unlock.programs && unlock.programs.length) body.unlock = unlock
  return request('/api/v3/recharge/orders', body, { method: 'POST' })
}

function memberOrder(tierId, requestIdValue, code, clientOs) {
  // 会员三档，30 天，按次查看和下载；同档续费到期日往后延 30 天，升级从当天重算，不能降档。
  var body = { tier_id: tierId, request_id: requestIdValue || requestId() }
  if (code) body.code = code
  if (clientOs) body.client_os = clientOs
  return request('/api/v3/member/orders', body, { method: 'POST' })
}

function member() {
  return request('/api/v3/member')
}

function me() {
  // SENH ID、昵称、灵石余额
  return request('/api/v3/me')
}

// 等额多份：beans 是每份灵石，shares 默认 1（不传也是 1 份，和老版本一样）
function sendGift(beans, requestIdValue, shares) {
  var n = Number(shares) || 1
  return request('/api/v3/gifts', {
    beans: beans,
    per_share_beans: beans,
    shares: n,
    request_id: requestIdValue || requestId()
  }, { method: 'POST' })
}

function gifts(box, limit, offset) {
  return request('/api/v3/gifts', { box: box || 'sent', limit: limit || 20, offset: offset || 0 })
}

function gift(id) {
  return request('/api/v3/gifts/' + encodeURIComponent(id))
}

function claimGift(id) {
  return request('/api/v3/gifts/' + encodeURIComponent(id) + '/claim', {}, { method: 'POST' })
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

function evidenceOrder(listingId, tierId, requestIdValue, code, clientOs, contact) {
  var body = { listing_id: listingId, client_os: clientOs || 'android' }
  if (tierId) body.tier_id = tierId
  if (requestIdValue) body.request_id = requestIdValue
  if (code) body.code = code
  if (contact) Object.assign(body, contact)
  return request('/api/v3/evidence/orders', body, { method: 'POST' })
}

function orders(kind, limit, offset, status) {
  var query = { kind: kind || 'all', limit: limit || 20, offset: offset || 0 }
  if (status && status !== 'all') query.status = status
  return request('/api/v3/orders', query)
}

function orderSummary() {
  return request('/api/v3/orders/summary')
}

function order(no) {
  return request('/api/v3/orders/' + no)
}

function sync(no) {
  return request('/api/v3/orders/' + no + '/sync', {}, { method: 'POST' })
}

function repay(no) {
  return request('/api/v3/orders/' + no + '/repay', {}, { method: 'POST' })
}

function cancelOrder(no) {
  return request('/api/v3/orders/' + no + '/cancel', {}, { method: 'POST' })
}

function platformRequests() {
  return request('/api/v3/platform-requests')
}

function submitPlatformRequest(body) {
  return request('/api/v3/platform-requests', body, { method: 'POST' })
}

function votePlatformRequest(id) {
  return request('/api/v3/platform-requests/' + id + '/vote', {}, { method: 'POST' })
}

module.exports = {
  requestId: requestId,
  home: home,
  support: support,
  inviteMe: inviteMe,
  inviteShare: inviteShare,
  pricing: pricing,
  parseTitles: parseTitles,
  search: search,
  guestSearch: guestSearch,
  searches: searches,
  unlockedPrograms: unlockedPrograms,
  unlockedBadge: unlockedBadge,
  markSearchSeen: markSearchSeen,
  announcementCurrent: announcementCurrent,
  announcementSeen: announcementSeen,
  createSearchJob: createSearchJob,
  listSearchJobs: listSearchJobs,
  getSearchJob: getSearchJob,
  notifySearchJob: notifySearchJob,
  searchDetail: searchDetail,
  unlockQuote: unlockQuote,
  unlock: unlock,
  unlocks: unlocks,
  clues: clues,
  exportClues: exportClues,
  listing: listing,
  beans: beans,
  packages: packages,
  recharge: recharge,
  memberOrder: memberOrder,
  member: member,
  me: me,
  sendGift: sendGift,
  gifts: gifts,
  gift: gift,
  claimGift: claimGift,
  sourceQuote: sourceQuote,
  sourceOrder: sourceOrder,
  evidenceOrder: evidenceOrder,
  orders: orders,
  orderSummary: orderSummary,
  order: order,
  sync: sync,
  repay: repay,
  cancelOrder: cancelOrder,
  platformRequests: platformRequests,
  submitPlatformRequest: submitPlatformRequest,
  votePlatformRequest: votePlatformRequest
}
