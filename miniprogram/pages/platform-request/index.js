var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')

var TYPES = ['有线', 'IPTV', 'OTT', 'APP']
var STATUS = {
  pending: { text: '评估中', tone: 'warning' },
  planned: { text: '已排期', tone: 'brand' },
  launched: { text: '已上线', tone: 'success' },
  rejected: { text: '未采纳', tone: 'mute' }
}

function dayText(value) {
  var day = String(value || '').slice(0, 10)
  return day ? day + ' 提交' : ''
}

Page({
  data: {
    statusBarHeight: 20,
    loaded: false,
    board: [],
    mine: [],
    sheet: false,
    tab: 'board',
    sheetBusy: false,
    types: TYPES,
    type: '有线',
    name: '',
    note: '',
    noteCount: 0
  },
  onLoad: function (query) {
    this.setData(nav.layout())
    this._openForm = !!(query && String(query.openForm) === '1')
  },
  onShow: function () {
    if (!guard.ensure()) return
    this.load()
    if (this._openForm) {
      this._openForm = false
      this.openForm()
    }
  },
  onPullDownRefresh: function () {
    var job = this.load()
    Promise.resolve(job).then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  load: function () {
    var self = this
    return api.platformRequests().then(function (body) {
      self.setData({
        loaded: true,
        board: body.leaderboard || [],
        mine: (body.my_requests || []).map(function (row) {
          var status = STATUS[row.status] || { text: '评估中', tone: 'mute' }
          return {
            id: row.id,
            platform_name: row.platform_name,
            platform_type: row.platform_type,
            when: dayText(row.created_at),
            statusText: status.text,
            tone: status.tone
          }
        })
      })
    }, function (error) {
      self.setData({ loaded: true })
      ui.fail(error)
    })
  },
  openForm: function () {
    this.setData({ sheet: true, sheetBusy: false, type: '有线', name: '', note: '', noteCount: 0 })
  },
  closeSheet: function () {
    if (this.data.sheetBusy) return
    this.setData({ sheet: false })
  },
  onName: function (e) {
    this.setData({ name: e.detail.value || '' })
  },
  onNote: function (e) {
    var value = e.detail.value || ''
    this.setData({ note: value, noteCount: value.length })
  },
  pickType: function (e) {
    this.setData({ type: e.currentTarget.dataset.type })
  },
  submit: function () {
    var self = this
    if (self.data.sheetBusy) return
    var name = (self.data.name || '').trim()
    if (!name) {
      ui.tell('请填写平台名称')
      return
    }
    self.setData({ sheetBusy: true })
    api.submitPlatformRequest({
      platform_name: name,
      platform_type: self.data.type,
      note: (self.data.note || '').trim()
    }).then(function () {
      self.setData({ sheetBusy: false, sheet: false })
      ui.tell('已提交')
      self.load()
    }, function (error) {
      self.setData({ sheetBusy: false })
      ui.fail(error)
    })
  },
  vote: function (e) {
    var self = this
    var id = Number(e.currentTarget.dataset.id)
    if (!id || e.currentTarget.dataset.voted === 1 || e.currentTarget.dataset.voted === '1') return
    if (self._voting) return
    self._voting = true
    api.votePlatformRequest(id).then(function (body) {
      self._voting = false
      var board = self.data.board.map(function (row) {
        if (row.id !== id) return row
        return Object.assign({}, row, { voted: true, vote_count: body.vote_count })
      })
      self.setData({ board: board })
    }, function (error) {
      self._voting = false
      ui.fail(error)
    })
  },
  setTab: function (e) {
    this.setData({ tab: e.currentTarget.dataset.tab })
  },
  back: function () { nav.back('/pages/service/index') },
  home: function () { nav.home() }
})
