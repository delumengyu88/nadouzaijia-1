var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

function splitTitles(text) {
  var parts = String(text || '').split(/[\n\r,，、;；\t]+/)
  var out = []
  parts.forEach(function (part) {
    var text = part.trim()
    if (text && out.indexOf(text) < 0) out.push(text)
  })
  return out.slice(0, 200)
}

Page({
  data: {
    statusBarHeight: 20,
    headerTop: 96,
    capsuleTop: 48,
    capsulePad: 96,
    capsuleStar: 168,
    keyword: '',
    updated: '数据定期更新',
    unlocked: [],
    sheet: false,
    paste: '',
    recognized: 0,
    invalidCount: 0,
    fileName: '',
    parsed: null
  },
  onLoad: function () {
    this.setData(nav.layout())
  },
  onShow: function () {
    nav.syncTab(this, 0)
    nav.setTab(this, this.data.sheet)
    var draft = ''
    try { draft = wx.getStorageSync('nadou.homeDraft') || '' } catch (err) { draft = '' }
    if (draft) {
      try { wx.removeStorageSync('nadou.homeDraft') } catch (err) {}
      this.setData({ keyword: draft })
    }
    this.load()
    if (guard.loggedIn()) this.remindMember()
  },
  remindMember: function () {
    // 会员到期提醒：快到期时每天最多弹一次（不自动续费）。
    var today = new Date().toISOString().slice(0, 10)
    var seen = ''
    try { seen = wx.getStorageSync('nadou.memberRemind') || '' } catch (err) { seen = '' }
    if (seen === today) return
    api.member().then(function (state) {
      if (!state || !state.remind) return
      try { wx.setStorageSync('nadou.memberRemind', today) } catch (err) {}
      wx.showModal({
        title: '会员即将到期',
        content: state.remind_reason === 'quota' ? '你的会员查看次数快用完了，可以升级档位，剩余次数会合并。' : '你的会员还剩 ' + state.days_left + ' 天到期。会员不会自动续费，同档续费到期日往后延 30 天。',
        confirmText: '去续费',
        cancelText: '稍后',
        success: function (res) { if (res.confirm) wx.navigateTo({ url: '/pages/member/index' }) }
      })
    }, function () {})
  },
  onPullDownRefresh: function () {
    var self = this
    this.load().then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  onHide: function () {
    nav.setTab(this, false)
  },
  onUnload: function () {
    nav.setTab(this, false)
  },
  load: function () {
    var self = this
    var home = api.home().then(function (body) {
      var count = body.platform_count || 0
      var day = view.monthDay(body.data_updated_to)
      var line = day ? '数据更新至 ' + day : '数据定期更新'
      if (count) line = count + ' 个平台定期更新 · ' + line
      self.setData({ updated: line })
    }, function () {})
    if (!guard.loggedIn()) {
      this.setData({ unlocked: [] })
      return home
    }
    var cards = api.unlockedPrograms(8, 0).then(function (body) {
      self.setData({
        unlocked: (body.items || []).map(function (item) {
          var day = String(item.unlocked_at || '').slice(0, 10)
          return {
            search_id: item.search_id,
            program_name: item.program_name,
            platform_count: item.platform_count || 0,
            new_count: item.new_count || 0,
            when: day ? day + ' 解锁' : ''
          }
        })
      })
    }, function () {})
    return Promise.all([home, cards])
  },
  onInput: function (e) {
    this.setData({ keyword: e.detail.value })
  },
  go: function () {
    var name = (this.data.keyword || '').trim()
    if (!name) {
      ui.tell('请输入节目名')
      return
    }
    this.run([name])
  },
  run: function (names) {
    if (!names.length) {
      ui.tell('请输入节目名')
      return
    }
    if (!guard.loggedIn()) {
      if (names.length > 20) {
        ui.tell('一次最多 20 个节目，请先登录后再批量检索')
        return
      }
      try { wx.setStorageSync('nadou.pendingNames', names.slice(0, 20)) } catch (err) {}
      wx.navigateTo({ url: '/pages/result/index?guest=1' })
      return
    }
    try { wx.setStorageSync('nadou.pendingNames', names.slice(0, 200)) } catch (err) {}
    wx.navigateTo({ url: '/pages/result/index' })
  },
  openHistory: function (e) {
    wx.navigateTo({ url: '/pages/result/index?id=' + e.currentTarget.dataset.id + '&history=1' })
  },
  openUnlocked: function () {
    wx.navigateTo({ url: '/pages/searches/index?unlocked=1' })
  },
  openReport: function (e) {
    var id = e.currentTarget.dataset.id
    var name = e.currentTarget.dataset.name || ''
    wx.navigateTo({
      url: '/pages/result/index?id=' + id + '&history=1&program=' + encodeURIComponent(name)
    })
  },
  openSheet: function () {
    this.setData({ sheet: true })
    nav.setTab(this, true)
  },
  closeSheet: function () {
    this.setData({ sheet: false })
    nav.setTab(this, false)
  },
  askService: function () {
    this.closeSheet()
    wx.navigateTo({ url: '/pages/service/index' })
  },
  noop: function () {},
  onPaste: function (e) {
    var text = e.detail.value || ''
    this.setData({ paste: text, recognized: splitTitles(text).length, parsed: null, invalidCount: 0, fileName: '' })
  },
  afterParse: function (body) {
    var titles = body.titles || []
    this.setData({
      parsed: titles,
      recognized: titles.length,
      invalidCount: (body.invalid_rows || []).length
    })
    if (!titles.length) {
      ui.tell('没有识别到节目名')
      return
    }
    if (body.truncated) ui.tell('已按前 200 个节目检索')
    this.closeSheet()
    this.run(titles)
  },
  startBatch: function () {
    var self = this
    if (self.data.parsed && self.data.parsed.length) {
      self.closeSheet()
      self.run(self.data.parsed)
      return
    }
    var text = (self.data.paste || '').trim()
    if (!text) {
      ui.tell('请粘贴节目名或上传文件')
      return
    }
    if (!guard.loggedIn()) {
      var titles = splitTitles(text)
      if (!titles.length) {
        ui.tell('没有识别到节目名')
        return
      }
      if (titles.length > 20) {
        ui.tell('一次最多 20 个节目，请先登录后再批量检索')
        return
      }
      self.closeSheet()
      self.run(titles)
      return
    }
    ui.loading(true)
    api.parseTitles(text, 'text/plain; charset=utf-8').then(function (body) {
      ui.loading(false)
      self.afterParse(body)
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  pickFile: function () {
    var self = this
    if (!guard.ensure()) return
    this.openSheet()
    wx.chooseMessageFile({
      count: 1,
      type: 'file',
      extension: ['xlsx', 'xls', 'csv', 'txt'],
      success: function (res) {
        var file = (res.tempFiles || [])[0]
        if (!file) return
        self.setData({ fileName: file.name || '已选择文件' })
        var fs = wx.getFileSystemManager()
        fs.readFile({
          filePath: file.path,
          success: function (read) {
            var name = String(file.name || '').toLowerCase()
            var type = name.indexOf('.csv') >= 0 ? 'text/csv' : 'application/octet-stream'
            ui.loading(true)
            api.parseTitles(read.data, type).then(function (body) {
              ui.loading(false)
              self.afterParse(body)
            }, function (error) {
              ui.loading(false)
              ui.fail(error)
            })
          },
          fail: function () { ui.tell('文件读取失败') }
        })
      }
    })
  },
  template: function () {
    var fs = wx.getFileSystemManager()
    var path = wx.env.USER_DATA_PATH + '/节目名模板.csv'
    fs.writeFile({
      filePath: path,
      data: '\uFEFF节目名\n',
      encoding: 'utf8',
      success: function () {
        wx.openDocument({ filePath: path, fileType: 'csv', showMenu: true })
      },
      fail: function () { ui.tell('模板暂时无法保存') }
    })
  }
})
