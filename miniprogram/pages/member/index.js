var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var buy = require('../../utils/buy')

var DAY = 24 * 3600 * 1000

function day(ms) {
  var d = new Date(ms + 8 * 3600 * 1000) // 北京时间
  var m = d.getUTCMonth() + 1
  var dd = d.getUTCDate()
  return d.getUTCFullYear() + '-' + (m < 10 ? '0' : '') + m + '-' + (dd < 10 ? '0' : '') + dd
}

Page({
  data: {
    statusBarHeight: 20,
    navHeight: 64,
    guest: false,
    current: null,
    expiredText: '',
    tiers: [],
    picked: '',
    paySub: '',
    payMain: '请选择档位',
    paying: false,
    agreed: false,
    frozen: false,
    daysLeft: 0,
    sheet: '',
    upName: '',
    upPrice: '',
    upDays: 30
  },
  onLoad: function (query) {
    this.setData(nav.layout())
    this.want = (query && query.tier) || ''
  },
  onShow: function () {
    this.load()
  },
  load: function () {
    var self = this
    var guest = !guard.loggedIn()
    this.setData({ guest: guest })
    var state = guest ? Promise.resolve(null) : api.member().then(null, function () { return null })
    var packs = api.packages().then(function (body) { return body.member_tiers || [] }, function () { return [] })
    return Promise.all([state, packs]).then(function (got) {
      var st = got[0]
      var list = (st && st.tiers && st.tiers.length ? st.tiers : got[1]) || []
      self.state = st
      self.list = list
      var current = null
      if (st && st.active) {
        current = {
          id: st.tier_id,
          name: view.tierName(st.tier_title),
          expire: view.dateTime(st.expires_at).slice(0, 10),
          view: st.views_left,
          down: st.downloads_left
        }
      }
      self.setData({
        current: current,
        daysLeft: st && st.days_left != null ? st.days_left : 0,
        expiredText: st && st.expired ? '已过期' : ''
      })
      if (!guest) {
        api.me().then(function (me) {
          self.setData({ frozen: !!(me && me.frozen) })
        }, function () {})
      }
      var pick = self.data.picked || self.want
      if (!pick) {
        // 默认选：当前档位的上一档；没有会员时选中间档
        var rank = -1
        list.forEach(function (t, i) { if (current && t.id === current.id) rank = i })
        if (current) pick = (list[rank + 1] || list[rank] || {}).id
        else pick = (list[Math.min(1, list.length - 1)] || {}).id
      }
      self.render(pick)
    })
  },
  render: function (pick) {
    var list = this.list || []
    var current = this.data.current
    var curFen = -1
    list.forEach(function (t) { if (current && t.id === current.id) curFen = t.amount_fen })
    var rows = list.map(function (t) {
      var lower = curFen >= 0 && t.amount_fen < curFen
      var same = current && t.id === current.id
      var off = t.on_sale === false
      return {
        id: t.id,
        name: view.tierName(t.title),
        price: view.yuanLabel(t.amount_fen),
        days: t.days,
        view: t.view_quota,
        down: t.download_quota,
        lower: lower,
        off: off,
        state: (lower || off) ? 'dis' : (t.id === pick ? 'on' : ''),
        tag: off ? '已下架' : (lower ? '不支持降档' : (same ? '当前' : '')),
        tagTone: same ? 'dark' : ''
      }
    })
    var chosen = rows.filter(function (r) { return r.id === pick && !r.lower })[0]
    var patch = { tiers: rows, picked: chosen ? chosen.id : '' }
    if (!chosen) {
      patch.paySub = ''
      patch.payMain = '请选择档位'
    } else {
      var now = Date.now()
      var t = list.filter(function (x) { return x.id === chosen.id })[0]
      var views = t.view_quota
      var downs = t.download_quota
      var until = now + t.days * DAY
      var verb = '开通后'
      if (current && chosen.id === current.id) {
        views += Number(current.view) || 0
        downs += Number(current.down) || 0
        verb = '续费后'
        var exp = Date.parse(this.state.expires_at)
        if (exp) until = exp + t.days * DAY
      } else if (current) {
        verb = '升级后'
      }
      patch.paySub = verb + '查看 ' + views + ' 次 · 下载 ' + downs + ' 次'
      patch.payMain = chosen.name + ' ' + chosen.price + ' · 至 ' + day(until)
    }
    this.setData(patch)
  },
  choose: function (e) {
    var id = e.currentTarget.dataset.id
    var row = this.data.tiers.filter(function (r) { return r.id === id })[0]
    if (row && row.off) {
      ui.tell('已下架档位到期后不可续费')
      return
    }
    if (row && row.lower) {
      ui.tell('不支持降档，可以续费当前档位或升级')
      return
    }
    this.render(id)
  },
  toggleAgree: function () {
    this.setData({ agreed: !this.data.agreed })
  },
  openDoc: function (e) {
    wx.navigateTo({ url: '/pages/legal-doc/index?id=' + e.currentTarget.dataset.id })
  },
  closeSheet: function () {
    this.setData({ sheet: '' })
  },
  noop: function () {},
  pay: function () {
    var self = this
    if (self.data.paying || !self.data.picked) return
    if (self.data.frozen) {
      ui.tell('账户因退款冻结，请联系客服')
      return
    }
    if (!self.data.agreed) {
      ui.tell('请先阅读并同意协议')
      return
    }
    if (!guard.ensure()) return
    var current = self.data.current
    if (current && self.data.picked !== current.id) {
      var row = self.data.tiers.filter(function (r) { return r.id === self.data.picked })[0]
      self.setData({
        sheet: 'upgrade',
        upName: row ? row.name : '',
        upPrice: row ? row.price : '',
        upDays: row ? row.days : 30
      })
      return
    }
    self.doPay()
  },
  doPay: function () {
    var self = this
    if (self.data.paying || !self.data.picked) return
    self.setData({ paying: true, sheet: '' })
    buy.member(self.data.picked).then(function (done) {
      self.setData({ paying: false })
      ui.tell(done.arrived ? '会员已生效' : '支付结果确认中，请稍后查看')
      if (done.arrived) {
        try { wx.setStorageSync('nadou.payHint', '会员已生效，可以用会员次数解锁') } catch (err) {}
      }
      self.setData({ picked: '' })
      self.want = ''
      self.load()
    }, function (error) {
      self.setData({ paying: false })
      ui.fail(error)
    })
  },
  service: function () { wx.navigateTo({ url: '/pages/service/index' }) },
  back: function () { nav.back('/pages/shop/index') },
  home: function () { nav.home() }
})
