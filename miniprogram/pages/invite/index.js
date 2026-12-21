var api = require('../../api/v3')
var config = require('../../config')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

// 后台没传封面、或接口失败时，转发卡片用小程序内置的图。
var LOCAL_CARD = '/assets/invite-card.jpg'
var FALLBACK_TITLE = '邀请你体验飞刀帮，全平台版权监测'

function splitReward(text) {
  var raw = String(text || '')
  var matched = /^(.*?)(\d+)(.*)$/.exec(raw)
  if (!matched) return { lead: raw, num: '', tail: '' }
  return { lead: matched[1], num: matched[2], tail: matched[3] }
}

function cardUrl(share) {
  var url = (share && share.image_url) || ''
  if (url.charAt(0) === '/') return config.apiUrl(url) || LOCAL_CARD
  if (/^https:\/\//.test(url)) return url
  return LOCAL_CARD
}

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    enabled: false,
    loaded: false,
    rewardText: '邀请好友，首充送 1 灵石',
    rewardLead: '邀请好友，首充送 ',
    rewardNum: '1',
    rewardTail: ' 灵石',
    rules: [],
    invited: 0,
    rewarded: 0,
    totalGems: 0,
    records: []
  },
  onLoad: function () {
    this.setData(nav.layout())
    this.share = { title: FALLBACK_TITLE, path: '/pages/home/index', imageUrl: LOCAL_CARD }
  },
  onShow: function () {
    if (!guard.ensure()) return
    this.load()
  },
  onPullDownRefresh: function () {
    this.load().then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  load: function () {
    var self = this
    return api.inviteMe().then(function (body) {
      var share = body.share || {}
      self.share = {
        title: share.title || FALLBACK_TITLE,
        path: body.share_path || '/pages/home/index',
        imageUrl: cardUrl(share)
      }
      self.setData({
        loaded: true,
        enabled: !!body.enabled,
        rewardText: body.reward_text || '邀请好友，首充送 1 灵石',
        rewardLead: splitReward(body.reward_text || '邀请好友，首充送 1 灵石').lead,
        rewardNum: splitReward(body.reward_text || '邀请好友，首充送 1 灵石').num,
        rewardTail: splitReward(body.reward_text || '邀请好友，首充送 1 灵石').tail,
        rules: body.rules || [],
        invited: body.invited_count || 0,
        rewarded: body.rewarded_count || 0,
        totalGems: body.total_gems || 0,
        records: (body.records || []).map(function (row) {
          var name = row.name || '微信用户'
          return {
            name: name,
            initial: name.charAt(0),
            state: row.state,
            text: row.text,
            created_at: row.created_at,
            when: view.dateTime(row.created_at).slice(0, 10)
          }
        })
      })
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  onShareAppMessage: function () {
    var s = this.share || {}
    return { title: s.title || FALLBACK_TITLE, path: s.path || '/pages/home/index', imageUrl: s.imageUrl || LOCAL_CARD }
  },
  explain: function () { wx.navigateTo({ url: '/pages/legal-doc/index?id=member' }) },
  back: function () { nav.back('/pages/me/index') },
  home: function () { nav.home() }
})
