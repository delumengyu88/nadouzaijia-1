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

// 4.0.8 先领先得。状态：可领 / 已领到 / 被别人领走 / 已退回；发送人自己打开看等待或谁领了，可以再转发。
// 4.0.8 之前按 ID 指定的红包（open 为 false）仍然只给原来指定的人。
function present(gift, balance) {
  var base = { ready: true, from: gift.from_name || '微信用户', amount: gift.beans, off: false, secondary: '', shareAgain: false, action: '' }
  if (gift.status === 'refunded') {
    return Object.assign(base, { off: true, headline: '红包已过期', note: '24 小时没人领，灵石已退回给' + base.from, primary: '返回首页', action: 'home' })
  }
  if (gift.from_me && !gift.for_me) {
    if (gift.status === 'claimed') return Object.assign(base, { headline: '红包已被领取', note: (gift.to_name || gift.to_uid || '好友') + ' 在 ' + stamp(gift.claimed_at) + ' 领取', primary: '返回首页', action: 'home' })
    if (gift.open === false) return Object.assign(base, { headline: '等对方领取', note: '仅 ' + gift.to_uid + ' 可领 · ' + stamp(gift.expires_at) + ' 前有效', secondary: '返回首页', primary: '再发一次', shareAgain: true })
    return Object.assign(base, { headline: '等好友来领', note: '先领先得 · 你自己不能领 · ' + stamp(gift.expires_at) + ' 前有效', secondary: '返回首页', primary: '再转发一次', shareAgain: true })
  }
  if (gift.for_me && gift.status === 'claimed') {
    return Object.assign(base, { headline: '已存入你的灵石', note: '当前余额 ' + balance + ' 灵石', secondary: '返回首页', primary: '去使用', action: 'use' })
  }
  if (gift.status === 'claimed') {
    return Object.assign(base, { off: true, headline: '手慢了，红包已被领走', note: stamp(gift.claimed_at) + ' 已被领走', primary: '返回首页', action: 'home' })
  }
  if (gift.open === false && !gift.for_me) {
    return Object.assign(base, { off: true, headline: '这个红包不是发给你的', note: '仅 ' + gift.to_uid + ' 可领', primary: '返回首页', action: 'home' })
  }
  return Object.assign(base, { headline: '先领先得', note: stamp(gift.expires_at) + ' 前有效', primary: '领取', action: 'claim' })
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
    primary: '',
    secondary: '',
    shareAgain: false,
    busy: false
  },
  onLoad: function (query) {
    this.setData(nav.layout())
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
        cover.draw(body.gift.beans).then(function (path) { self.coverPath = path })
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
    var share = { title: (g.from_name || '朋友') + '送你 ' + (g.beans || '') + ' 灵石', path: '/pages/claim/index?id=' + this.id }
    if (this.coverPath) share.imageUrl = this.coverPath
    return share
  }
})
