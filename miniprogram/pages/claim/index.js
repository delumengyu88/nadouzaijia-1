var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var cover = require('../../utils/gift-cover')

function stamp(iso) {
  var m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/.exec(String(iso || ''))
  return m ? Number(m[2]) + '月' + Number(m[3]) + '日 ' + m[4] : ''
}

// 先领先得。单份：可领 / 已领到 / 被别人领走 / 已退回。多份另外有领取中、已领完、部分退回。
// 4.0.8 之前按 ID 指定的红包（open 为 false）仍然只给原来指定的人。
function claimRows(gift) {
  if ((gift.total_shares || 1) <= 1) return []
  return (gift.claims || []).map(function (row, index) {
    var name = row.name || '微信用户'
    return { key: String(index), name: name, initial: name.charAt(0), when: stamp(row.claimed_at) }
  })
}

function gotMine(gift) {
  if (gift.my_claim) return !gift.from_me
  return (gift.total_shares || 1) === 1 && gift.for_me && gift.status === 'claimed'
}

function present(gift, balance) {
  var multi = (gift.total_shares || 1) > 1
  var base = {
    ready: true,
    from: gift.from_name || '微信用户',
    fromInitial: String(gift.from_name || '微').charAt(0),
    progress: ((gift.total_shares || 1) > 1 ? Math.round(((gift.claimed_shares || 0) / (gift.total_shares || 1)) * 100) : 0) + '%',
    amount: multi ? (gift.per_share_beans || gift.beans) : gift.beans,
    off: false,
    secondary: '',
    shareAgain: false,
    action: '',
    foot: '',
    multi: multi,
    claims: claimRows(gift),
    totalShares: gift.total_shares || 1,
    remaining: gift.remaining_shares != null ? gift.remaining_shares : 0,
    perShare: gift.per_share_beans || gift.beans
  }
  if (gotMine(gift)) {
    var mineNote = '当前余额 ' + balance + ' 灵石'
    if (multi && gift.status === 'partial_refunded') mineNote = '你已领取 · 剩余 ' + (gift.refunded_beans || 0) + ' 颗已退回'
    else if (multi && gift.status === 'claiming') mineNote = '你已领取 1 份'
    return Object.assign(base, { headline: '已存入你的灵石', note: mineNote, secondary: '返回首页', primary: '去使用', action: 'use' })
  }
  if (gift.status === 'refunded') {
    return Object.assign(base, { off: true, headline: '红包已过期', note: '24 小时没人领，灵石已退回给' + base.from, primary: '返回首页', action: 'home' })
  }
  if (gift.status === 'partial_refunded') {
    return Object.assign(base, { off: true, headline: '部分已退回', note: '已领 ' + (gift.claimed_shares || 0) + ' 份，剩余 ' + (gift.refunded_beans || 0) + ' 颗已退回', primary: '返回首页', action: 'home' })
  }
  if (gift.from_me && !gift.for_me) {
    if (gift.status === 'claimed') {
      var doneNote = multi ? ('共 ' + gift.total_shares + ' 份已领完') : ((gift.to_name || gift.to_uid || '好友') + ' 在 ' + stamp(gift.claimed_at) + ' 领取')
      return Object.assign(base, { headline: multi ? '已领完' : '红包已被领取', note: doneNote, primary: '返回首页', action: 'home' })
    }
    if (multi && gift.status === 'claiming') {
      return Object.assign(base, { headline: '领取中', note: '已领 ' + gift.claimed_shares + '/' + gift.total_shares + ' 份 · 你自己不能领', secondary: '返回首页', primary: '再转发一次', shareAgain: true })
    }
    if (gift.open === false) return Object.assign(base, { headline: '等对方领取', note: '仅 ' + gift.to_uid + ' 可领 · ' + stamp(gift.expires_at) + ' 前有效', secondary: '返回首页', primary: '再发一次', shareAgain: true })
    return Object.assign(base, { headline: '等好友来领', note: '先领先得 · 你自己不能领 · ' + stamp(gift.expires_at) + ' 前有效', secondary: '返回首页', primary: '再转发一次', shareAgain: true })
  }
  if (gift.for_me && gift.status === 'claimed') {
    return Object.assign(base, { headline: '已存入你的灵石', note: '当前余额 ' + balance + ' 灵石', secondary: '返回首页', primary: '去使用', action: 'use' })
  }
  if (gift.status === 'claimed') {
    var slow = multi ? '手慢了，已被领完' : '手慢了，红包已被领走'
    return Object.assign(base, { off: true, headline: slow, note: slow, primary: '返回首页', action: 'home' })
  }
  if (gift.open === false && !gift.for_me) {
    return Object.assign(base, { off: true, headline: '这个红包不是发给你的', note: '仅 ' + gift.to_uid + ' 可领', primary: '返回首页', action: 'home' })
  }
  var expireFoot = stamp(gift.expires_at) ? (stamp(gift.expires_at) + ' 前有效 · 未领完自动退回') : '未领完自动退回'
  if (multi) {
    return Object.assign(base, { headline: '先领先得', note: '每人限领 1 份', foot: expireFoot, primary: '立即领取', action: 'claim' })
  }
  return Object.assign(base, { headline: '先领先得', note: '先领先得', foot: expireFoot, primary: '立即领取', action: 'claim' })
}

Page({
  data: {
    statusBarHeight: 20,
    ready: false,
    error: '',
    from: '',
    amount: 0,
    off: false,
    headline: '',
    note: '',
    foot: '',
    primary: '',
    secondary: '',
    shareAgain: false,
    busy: false,
    multi: false,
    multiGap: 0,
    claims: [],
    totalShares: 1,
    remaining: 0,
    perShare: 0
  },
  onLoad: function (query) {
    var box = nav.layout()
    var width = 375
    var info = {}
    try {
      info = (typeof wx.getWindowInfo === 'function' ? wx.getWindowInfo() : wx.getSystemInfoSync()) || {}
    } catch (err) { info = {} }
    width = info.windowWidth || 375
    var rpx = width / 750
    // 单份卡片 top 是 660rpx。导航栏已经占了流式高度，空隙补到同一个起点。
    var navH = (box.capsuleTop || 0) + (box.capsuleHeight || 32) + 16 * rpx
    var gap = 660 * rpx - navH
    box.multiGap = gap > 0 ? gap : 0
    this.setData(box)
    this.id = (query && (query.id || query.gift)) || ''
  },
  onShow: function () {
    if (!this.id) {
      this.setData({ error: '红包链接不完整' })
      return
    }
    if (!guard.ensure()) return
    this.load()
  },
  load: function () {
    var self = this
    return api.gift(this.id).then(function (body) {
      self.gift = body.gift
      var shown = present(body.gift, body.balance)
      self.action = shown.action
      delete shown.action
      self.setData(shown)
      if (shown.shareAgain && !self.coverPath) {
        cover.draw(body.gift.per_share_beans || body.gift.beans).then(function (path) { self.coverPath = path })
      }
    }, function (error) {
      self.setData({ ready: false, error: view.messageOf(error) })
    })
  },
  primary: function () {
    var self = this
    if (this.action === 'home') return this.home()
    if (this.action === 'use') return wx.switchTab({ url: '/pages/home/index' })
    if (this.action !== 'claim' || this.data.busy) return
    this.setData({ busy: true })
    api.claimGift(this.id).then(function (body) {
      self.setData({ busy: false })
      self.gift = body.gift
      var shown = present(body.gift, body.balance)
      self.action = shown.action
      delete shown.action
      self.setData(shown)
    }, function (error) {
      self.setData({ busy: false })
      ui.fail(error)
      self.load()
    })
  },
  second: function () { this.home() },
  home: function () { nav.home() },
  back: function () { nav.back() },
  onShareAppMessage: function () {
    var g = this.gift || {}
    var each = g.per_share_beans || g.beans || ''
    var share = { title: (g.from_name || '朋友') + '送你 ' + each + ' 灵石', path: '/pages/claim/index?id=' + this.id }
    if (this.coverPath) share.imageUrl = this.coverPath
    return share
  }
})
