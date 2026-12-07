var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var ui = require('../../utils/ui')
var view = require('../../utils/view')

var TABS = {
  '/pages/home/index': 1,
  '/pages/searches/index': 1,
  '/pages/orders/index': 1,
  '/pages/shop/index': 1,
  '/pages/me/index': 1
}

function splitTitles(text) {
  var parts = String(text || '').split(/[\n\r,，、;；\t]+/)
  var out = []
  parts.forEach(function (part) {
    var name = part.trim()
    if (name && out.indexOf(name) < 0) out.push(name)
  })
  return out.slice(0, 200)
}

function overlayOf(data) {
  return !!(data.sheet || data.searchOn || data.noticeOn || data.privacyOn || data.privacyShot)
}

Page({
  data: {
    keyword: '',
    unlocked: [],
    sheet: false,
    searchOn: false,
    paste: '',
    recognized: 0,
    invalidCount: 0,
    fileName: '',
    parsed: null,
    batchLabel: '开始检索',
    notice: null,
    noticeOn: false,
    privacyOn: false,
    privacyShot: false,
    jobBar: '',
    jobMessage: '',
    jobId: '',
    jobSearchId: '',
    recent: [],
    safeTop: 96
  },
  onShow: function () {
    var box = nav.layout()
    this.setData({ safeTop: box.safeTop })
    nav.syncTab(this, 2)
    nav.setTab(this, overlayOf(this.data))
    var draft = ''
    try { draft = wx.getStorageSync('nadou.homeDraft') || '' } catch (err) { draft = '' }
    if (draft) {
      try { wx.removeStorageSync('nadou.homeDraft') } catch (err) {}
      this.setData({ keyword: draft })
    }
    this.load()
    this.watchJobs()
    this.loadNotice()
    this.paintDot()
    if (guard.loggedIn()) this.remindMember()
  },
  dismissOverlay: function () {
    if (this.data.searchOn || this.data.sheet) this.setData({ searchOn: false, sheet: false })
    nav.setTab(this, false)
  },
  onHide: function () {
    this.stopJobs()
    this.dismissOverlay()
  },
  onUnload: function () {
    this.stopJobs()
    this.dismissOverlay()
  },
  paintDot: function () {
    var self = this
    if (!guard.loggedIn()) { nav.setDot(self, false); return }
    api.unlockedBadge().then(function (body) {
      nav.setDot(self, body && body.has_new)
    }, function () {})
  },
  cover: function (patch) {
    var next = Object.assign({}, this.data, patch || {})
    if (patch) this.setData(patch)
    nav.setTab(this, overlayOf(next))
  },
  remindMember: function () {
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
    this.load().then(function () { wx.stopPullDownRefresh() }, function () { wx.stopPullDownRefresh() })
  },
  load: function () {
    var self = this
    var home = api.home().then(function () {}, function () {})
    if (!guard.loggedIn()) {
      this.setData({ unlocked: [] })
      return home
    }
    var cards = api.unlockedPrograms(2, 0).then(function (body) {
      self.setData({
        unlocked: (body.items || []).slice(0, 2).map(function (item) {
          var day = String(item.unlocked_at || '').slice(0, 10)
          var unseen = Number(item.new_unseen) || 0
          var total = (Number(item.platform_count) || 0) + (Number(item.new_count) || 0)
          return {
            search_id: item.search_id,
            program_name: view.book(item.program_name),
            rawName: item.program_name,
            platform_count: total || item.platform_count || 0,
            badge: unseen ? ('+' + unseen + ' 新增') : '',
            when: day ? day + ' 解锁' : ''
          }
        })
      })
    }, function () {})
    return Promise.all([home, cards])
  },
  loadNotice: function () {
    var self = this
    if (this._shotQuiet || this._shotNotice) return
    api.announcementCurrent().then(function (body) {
      var row = body && body.announcement
      if (!row || !row.id) {
        if (self.data.noticeOn) self.cover({ noticeOn: false, notice: null })
        return
      }
      if (!guard.loggedIn()) {
        var seen = ''
        try { seen = wx.getStorageSync('nadou.annSeen') || '' } catch (err) { seen = '' }
        if (seen === row.id) return
      }
      self.cover({
        notice: {
          id: row.id,
          title: row.title || '公告',
          body: row.body || '',
          link_text: row.link_text || '',
          jump_path: row.jump_path || '',
          showLink: !!row.link_text,
          image_url: row.image_url || '',
          showImage: !!row.image_url,
          button_text: row.button_text || '知道了'
        },
        noticeOn: true
      })
    }, function () {})
  },
  closeNotice: function () {
    var self = this
    var row = this.data.notice || {}
    if (row.id && guard.loggedIn()) api.announcementSeen(row.id).then(function () {}, function () {})
    else if (row.id) {
      try { wx.setStorageSync('nadou.annSeen', row.id) } catch (err) {}
    }
    this.cover({ noticeOn: false })
    if (this._pendingJob) {
      var job = this._pendingJob
      this._pendingJob = null
      this.showJob(job)
    }
  },
  openNoticeLink: function () {
    var path = (this.data.notice && this.data.notice.jump_path) || ''
    this.closeNotice()
    if (!path) return
    if (TABS[path]) wx.switchTab({ url: path })
    else wx.navigateTo({ url: path })
  },
  onPrivacy: function (e) {
    this.cover({ privacyOn: !!(e.detail && e.detail.show) })
  },
  onInput: function (e) {
    this.setData({ keyword: e.detail.value })
  },
  openSearch: function () {
    this.cover({ searchOn: true })
    this.loadRecent()
  },
  loadRecent: function () {
    var self = this
    if (!guard.loggedIn()) return
    api.searches(8, 0, 0).then(function (body) {
      var recent = []
      ;(body.items || []).forEach(function (item) {
        var names = item.names || []
        if (names.length === 1 && names[0] && recent.indexOf(names[0]) < 0) recent.push(names[0])
      })
      self.setData({ recent: recent.slice(0, 4) })
    }, function () {})
  },
  useRecent: function (e) {
    var name = e.currentTarget.dataset.name || ''
    if (!name) return
    this.setData({ keyword: name })
    this.go()
  },
  closeSearch: function () {
    this.cover({ searchOn: false })
  },
  clearRecent: function () {
    this.setData({ recent: [] })
  },
  go: function () {
    var name = (this.data.keyword || '').trim()
    if (!name) {
      ui.tell('请输入节目名')
      return
    }
    this.cover({ searchOn: false })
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
  openReport: function (e) {
    var id = e.currentTarget.dataset.id
    var name = e.currentTarget.dataset.name || ''
    wx.navigateTo({
      url: '/pages/result/index?id=' + id + '&history=1&program=' + encodeURIComponent(name)
    })
  },
  openOrders: function (e) {
    var kind = (e.detail && e.detail.mark) || ''
    if (kind) {
      try { wx.setStorageSync('nadou.ordersKind', kind) } catch (err) {}
    }
    this.dismissOverlay()
    wx.switchTab({ url: '/pages/orders/index' })
  },
  openUnlocked: function () {
    try { wx.setStorageSync('nadou.searchesFilter', 'unlocked') } catch (err) {}
    this.dismissOverlay()
    wx.switchTab({ url: '/pages/searches/index' })
  },
  openSheet: function () {
    this.cover({ sheet: true, searchOn: false })
  },
  closeSheet: function () {
    this.cover({ sheet: false })
  },
  askService: function () {
    this.closeSheet()
    wx.navigateTo({ url: '/pages/service/index' })
  },
  noop: function () {},
  onPaste: function (e) {
    var text = e.detail.value || ''
    var count = splitTitles(text).length
    this.setData({
      paste: text,
      recognized: count,
      parsed: null,
      invalidCount: 0,
      fileName: '',
      batchLabel: count ? ('检索 ' + count + ' 个节目') : '开始检索'
    })
  },
  submitJob: function (names) {
    var self = this
    ui.loading(true)
    api.createSearchJob(names, api.requestId()).then(function () {
      ui.loading(false)
      self.cover({ sheet: false })
      ui.tell('已提交')
      self.watchJobs()
    }, function (error) {
      ui.loading(false)
      ui.fail(error)
    })
  },
  afterParse: function (body) {
    var titles = body.titles || []
    this.setData({
      parsed: titles,
      recognized: titles.length,
      invalidCount: (body.invalid_rows || []).length,
      batchLabel: titles.length ? ('检索 ' + titles.length + ' 个节目') : '开始检索'
    })
    if (!titles.length) {
      ui.tell('没有识别到节目名')
      return
    }
    if (body.truncated) ui.tell('已按前 200 个节目检索')
    this.submitJob(titles)
  },
  startBatch: function () {
    var self = this
    if (self.data.parsed && self.data.parsed.length) {
      if (!guard.loggedIn()) {
        self.closeSheet()
        self.run(self.data.parsed)
        return
      }
      self.submitJob(self.data.parsed)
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
  },
  stopJobs: function () {
    if (this._jobTimer) {
      clearTimeout(this._jobTimer)
      this._jobTimer = 0
    }
  },
  watchJobs: function () {
    var self = this
    self.stopJobs()
    if (!guard.loggedIn()) return
    api.listSearchJobs(1).then(function (body) {
      var items = (body && body.items) || []
      var running = false
      var done = null
      var failed = null
      items.forEach(function (job) {
        if (job.status === 'queued' || job.status === 'running') running = true
        else if (!done && job.status === 'done') done = job
        else if (!failed && job.status === 'failed') failed = job
      })
      if (running) self._jobTimer = setTimeout(function () { self.watchJobs() }, 2000)
      var quiet = self.data.noticeOn || self.data.searchOn || self.data.sheet || self.data.privacyShot || (self._shotQuiet && self._shotMode !== 'toast')
      if (done) {
        if (quiet) self._pendingJob = done
        else self.showJob(done)
      } else if (failed) {
        if (quiet) self._pendingJob = failed
        else self.showJob(failed)
      } else if (!running) {
        self.setData({ jobBar: '', jobId: '', jobSearchId: '' })
      }
    }, function () {})
  },
  showJob: function (job) {
    var failed = job.status === 'failed'
    this.setData({
      jobBar: failed ? 'error' : 'success',
      jobId: job.job_id,
      jobSearchId: job.search_id || '',
      jobMessage: failed ? ((job.error && job.error.message) || '批量检索没有完成') : '批量检索已完成'
    })
  },
  prepareShot: function (mode) {
    this._shotMode = mode
    this._shotQuiet = mode !== 'notice'
    if (mode === 'notice') {
      this._pendingJob = null
      this._shotNotice = true
      this._shotQuiet = true
      this.cover({
        noticeOn: true,
        searchOn: false,
        sheet: false,
        privacyShot: false,
        jobBar: '',
        notice: {
          kicker: '示例公告',
          title: '新增平台数据',
          title2: '已上线',
          body: '本周新增 3 个平台的上架记录，检索结果里可以直接查看。\n如有疑问，请联系客服。',
          link_text: '了解详情 ›',
          showLink: true,
          button_text: '知道了',
          image_url: '/assets/design/icon3d-batch.webp'
        }
      })
      return
    }
    if (mode === 'privacy') {
      this.cover({ privacyShot: true, noticeOn: false, searchOn: false, sheet: false, jobBar: '' })
      return
    }
    this.ackNotice()
    if (mode === 'search') {
      this.cover({
        searchOn: true,
        sheet: false,
        noticeOn: false,
        privacyShot: false,
        jobBar: '',
        keyword: '小当家',
        recent: ['小当家', '批量 · 6 个节目', '不存在的片名', '中华一番']
      })
      return
    }
    if (mode === 'batch') {
      var sample = '小当家\n中华小当家 第二季，中华一番\n神厨小福贵、不存在的片名'
      var sampleCount = splitTitles(sample).length
      this.cover({
        sheet: true,
        searchOn: false,
        noticeOn: false,
        privacyShot: false,
        jobBar: '',
        paste: sample,
        recognized: sampleCount,
        batchLabel: '检索 ' + sampleCount + ' 个节目',
        invalidCount: 0
      })
      return
    }
    this._shotMode = mode
    this.cover({ searchOn: false, sheet: false, noticeOn: false, privacyShot: false, jobBar: mode === 'toast' ? this.data.jobBar : '' })
    if (mode === 'toast') this.watchJobs()
  },
  ackNotice: function () {
    var self = this
    api.announcementCurrent().then(function (body) {
      var row = body && body.announcement
      if (!row || !row.id) return
      if (guard.loggedIn()) api.announcementSeen(row.id).then(function () {}, function () {})
      else {
        try { wx.setStorageSync('nadou.annSeen', row.id) } catch (err) {}
      }
      if (self._shotQuiet) self.cover({ noticeOn: false })
    }, function () {})
  },
  openJob: function () {
    var id = this.data.jobSearchId
    var jobId = this.data.jobId
    if (jobId) api.notifySearchJob(jobId).then(function () {}, function () {})
    this.setData({ jobBar: '', jobId: '', jobSearchId: '' })
    if (id) wx.navigateTo({ url: '/pages/result/index?id=' + id + '&history=1' })
  },
  closeJob: function () {
    var jobId = this.data.jobId
    if (jobId) api.notifySearchJob(jobId).then(function () {}, function () {})
    this.setData({ jobBar: '', jobId: '', jobSearchId: '' })
  }
})
