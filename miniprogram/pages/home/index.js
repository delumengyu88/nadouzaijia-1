var api = require('../../api/v3')
var guard = require('../../utils/guard')
var nav = require('../../utils/nav')
var titles = require('../../utils/titles')
var ui = require('../../utils/ui')
var view = require('../../utils/view')
var templateXlsx = require('../../utils/template-xlsx')
var kb = require('../../utils/keyboard-sheet')

var TABS = {
  '/pages/home/index': 1,
  '/pages/searches/index': 1,
  '/pages/orders/index': 1,
  '/pages/shop/index': 1,
  '/pages/me/index': 1
}

function splitTitles(text) {
  return titles.splitTitles(text)
}

function overlayOf(data) {
  return !!(data.sheet || data.searchOn || data.noticeOn || data.privacyOn || data.privacyShot)
}

var TEMPLATE_NAME = '飞刀帮-节目名模板.xlsx'

function platform() {
  try {
    var info = wx.getDeviceInfo ? wx.getDeviceInfo() : wx.getSystemInfoSync()
    return String((info && info.platform) || '').toLowerCase()
  } catch (e) {
    return ''
  }
}

function isPc() {
  var p = platform()
  return p === 'windows' || p === 'mac'
}

// 文件选择/保存/打开失败时的中文提示；用户主动取消不提示。
function fileFailMessage(err, action) {
  var msg = String((err && err.errMsg) || '').toLowerCase()
  var errno = Number(err && err.errno)
  if (msg.indexOf('cancel') >= 0) return ''
  if (errno === 103 || errno === 104 || errno === 112 || errno === 101100 || errno === 101102 || msg.indexOf('privacy') >= 0) {
    return '未获得隐私授权，无法' + action + '。可在小程序右上角「···」-「设置」中查看隐私授权'
  }
  if (isPc() && action === '选择文件') return '电脑端请在输入框粘贴节目名，或在手机上传表格'
  return action + '失败，请稍后再试'
}

Page({
  data: {
    keyword: '',
    keywordInit: '',
    unlocked: [],
    sheet: false,
    searchOn: false,
    pasteInit: '',
    recognized: 0,
    invalidCount: 0,
    fileName: '',
    parsed: null,
    batchLabel: '开始检索',
    notice: null,
    noticeOn: false,
    privacyOn: false,
    privacyShot: false,
    liveJob: null,
    keyboardHeight: 0,
    searchFocus: false,
    batchFocus: false,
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
      var text = String(draft)
      this._pendingDraft = text
      this._keyword = text
      this.setData({ keyword: text })
    }
    this.preloadRecent()
    this.load()
    this.watchJobs()
    this.loadNotice()
    this.paintDot()
    if (guard.loggedIn()) this.remindMember()
  },
  dismissOverlay: function () {
    this._dropKeyboard()
    if (this.data.searchOn || this.data.sheet) {
      var patch = { searchOn: false, sheet: false, searchFocus: false, batchFocus: false, keyboardHeight: 0 }
      if (this.data.searchOn) patch.keyword = String(this._keyword || '')
      this.setData(patch)
    }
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
    // 和批量框一样不受控：文字只记在实例上，不把 value 写回去。
    this._keyword = e.detail.value || ''
  },
  openSearch: function () {
    this._dropKeyboard()
    var init = this._pendingDraft ? String(this._pendingDraft) : String(this._keyword || '')
    if (this._pendingDraft) this._pendingDraft = ''
    this._keyword = init
    var recent = this._recentReady ? (this._recent || []) : (this.data.recent || [])
    this.cover({
      searchOn: true,
      searchFocus: false,
      keyboardHeight: 0,
      keywordInit: init,
      recent: recent
    })
  },
  onSearchOpened: function () {
    this.setData({ searchFocus: true })
  },
  onBatchOpened: function () {
    this.setData({ batchFocus: true })
  },
  _dropKeyboard: function () {
    if (this._kbTimer) {
      clearTimeout(this._kbTimer)
      this._kbTimer = 0
    }
    this._kbSamples = []
    this._kb = 0
  },
  onKeyboard: function (e) {
    // 检索节目和批量检索共用这一套。动画和拼音候选栏会连发高度，先合并再决定要不要动弹层。
    var height = Math.round(Number(e.detail && e.detail.height) || 0)
    if (height < 0) height = 0
    if (!this._kbSamples) this._kbSamples = []
    this._kbSamples.push(height)
    var self = this
    if (this._kbTimer) clearTimeout(this._kbTimer)
    this._kbTimer = setTimeout(function () {
      self._kbTimer = 0
      var samples = self._kbSamples || []
      self._kbSamples = []
      var next = kb.settle(self._kb || 0, samples)
      if (next === (self._kb || 0)) return
      self._kb = next
      var lifted = kb.lift(next)
      if (lifted !== self.data.keyboardHeight) self.setData({ keyboardHeight: lifted })
    }, kb.DEBOUNCE_MS)
  },
  preloadRecent: function () {
    var self = this
    if (!guard.loggedIn()) {
      self._recent = []
      self._recentReady = true
      if (!self.data.searchOn && self.data.recent.length) self.setData({ recent: [] })
      return
    }
    var seq = (self._recentSeq || 0) + 1
    self._recentSeq = seq
    api.searches(8, 0, 0).then(function (body) {
      if (self._recentSeq !== seq) return
      var recent = []
      ;(body.items || []).forEach(function (item) {
        var names = item.names || []
        if (names.length === 1 && names[0] && recent.indexOf(names[0]) < 0) recent.push(names[0])
      })
      recent = recent.slice(0, 4)
      self._recent = recent
      self._recentReady = true
      // 弹层已经打开就不要再改高度，等下次打开再用这份缓存。
      if (self.data.searchOn) return
      var cur = self.data.recent || []
      var same = cur.length === recent.length && cur.every(function (name, i) { return name === recent[i] })
      if (!same) self.setData({ recent: recent })
    }, function () {})
  },
  useRecent: function (e) {
    var name = e.currentTarget.dataset.name || ''
    if (!name) return
    this._keyword = name
    this.go()
  },
  closeSearch: function () {
    this._dropKeyboard()
    this.cover({
      searchOn: false,
      searchFocus: false,
      keyboardHeight: 0,
      keyword: String(this._keyword || '')
    })
  },
  clearRecent: function () {
    this.setData({ recent: [] })
  },
  go: function () {
    var raw = String(this._keyword || '')
    var name = raw.trim()
    if (!name) {
      ui.tell('请输入节目名')
      return
    }
    this._dropKeyboard()
    this.cover({ searchOn: false, searchFocus: false, keyboardHeight: 0, keyword: raw })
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
    this._dropKeyboard()
    this.cover({ sheet: true, searchOn: false, searchFocus: false, batchFocus: false, keyboardHeight: 0 })
  },
  closeSheet: function () {
    this._dropKeyboard()
    this.cover({ sheet: false, batchFocus: false, keyboardHeight: 0 })
  },
  noop: function () {},
  onPaste: function (e) {
    // 输入框不受控：文字只记在实例上，不回写 value，避免每敲一个字就重设输入框、光标乱跳。
    var text = e.detail.value || ''
    this._paste = text
    var count = splitTitles(text).length
    var label = count ? ('检索 ' + count + ' 个节目') : '开始检索'
    var d = this.data
    var patch = {}
    if (d.recognized !== count) patch.recognized = count
    if (d.batchLabel !== label) patch.batchLabel = label
    if (d.parsed) patch.parsed = null
    if (d.invalidCount) patch.invalidCount = 0
    if (d.fileName) patch.fileName = ''
    if (Object.keys(patch).length) this.setData(patch)
  },
  submitJob: function (names) {
    var self = this
    ui.loading(true)
    api.createSearchJob(names, api.requestId()).then(function (body) {
      ui.loading(false)
      self._dropKeyboard()
      self.cover({ sheet: false, batchFocus: false, keyboardHeight: 0, liveJob: null })
      wx.navigateTo({ url: '/pages/result/index?job=' + body.job_id })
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
    var text = (self._paste || '').trim()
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
    if (isPc()) {
      // PC 微信不支持 wx.chooseMessageFile（点了没有反应），直接提示改用粘贴或手机上传。
      ui.tell('电脑端请在输入框粘贴节目名，或在手机上传表格')
      return
    }
    wx.chooseMessageFile({
      count: 1,
      type: 'file',
      extension: ['xlsx', 'csv', 'txt'],
      success: function (res) {
        var file = (res.tempFiles || [])[0]
        if (!file) {
          ui.tell('没有选到文件，请重新选择')
          return
        }
        var name = String(file.name || '').toLowerCase()
        if (/\.xls$/.test(name)) {
          ui.tell('请另存为 xlsx 后上传')
          return
        }
        self.setData({ fileName: file.name || '已选择文件' })
        var fs = wx.getFileSystemManager()
        fs.readFile({
          filePath: file.path,
          success: function (read) {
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
          fail: function () { ui.tell('文件读取失败，请重新选择') }
        })
      },
      fail: function (err) { var m = fileFailMessage(err, '选择文件'); if (m) ui.tell(m) }
    })
  },
  template: function () {
    var fs = wx.getFileSystemManager()
    var path = wx.env.USER_DATA_PATH + '/' + TEMPLATE_NAME
    var data
    try {
      data = wx.base64ToArrayBuffer(templateXlsx.base64)
    } catch (e) {
      ui.tell('模板暂时无法准备，请稍后再试')
      return
    }
    fs.writeFile({
      filePath: path,
      data: data,
      success: function () {
        if (isPc()) {
          if (typeof wx.saveFileToDisk !== 'function') {
            ui.tell('当前微信版本不支持保存文件，请升级微信后重试')
            return
          }
          wx.saveFileToDisk({
            filePath: path,
            fail: function (err) { var m = fileFailMessage(err, '保存模板'); if (m) ui.tell(m) }
          })
          return
        }
        wx.openDocument({
          filePath: path,
          fileType: 'xlsx',
          showMenu: true,
          fail: function (err) { var m = fileFailMessage(err, '打开模板'); if (m) ui.tell(m) }
        })
      },
      fail: function () { ui.tell('模板暂时无法准备，请稍后再试') }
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
    if (!guard.loggedIn()) {
      if (self.data.liveJob) self.setData({ liveJob: null })
      return
    }
    api.listSearchJobs(0, 20).then(function (body) {
      var items = (body && body.items) || []
      var live = null
      items.forEach(function (job) {
        if (!live && (job.status === 'queued' || job.status === 'running')) live = job
      })
      var next = live ? {
        id: live.job_id,
        done: Number(live.done_count) || 0,
        total: Number(live.name_count) || 0
      } : null
      var cur = self.data.liveJob
      var same = (!cur && !next) || (cur && next && cur.id === next.id && cur.done === next.done && cur.total === next.total)
      if (!same) self.setData({ liveJob: next })
      if (live) self._jobTimer = setTimeout(function () { self.watchJobs() }, 2000)
    }, function () {})
  },
  openLive: function () {
    var live = this.data.liveJob
    if (!live || !live.id) return
    wx.navigateTo({ url: '/pages/result/index?job=' + live.id })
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
        notice: {
          kicker: '示例公告',
          title: '新增平台数据',
          title2: '已上线',
          body: '本周新增 3 个平台的上架记录，检索结果里可以直接查看。\n如有疑问，请联系客服。',
          link_text: '了解详情 ›',
          showLink: true,
          button_text: '知道了',
          image_url: '/assets/design/icon3d-batch.png'
        }
      })
      return
    }
    if (mode === 'privacy') {
      this.cover({ privacyShot: true, noticeOn: false, searchOn: false, sheet: false })
      return
    }
    this.ackNotice()
    if (mode === 'search') {
      this._keyword = '小当家'
      this.cover({
        searchOn: true,
        sheet: false,
        noticeOn: false,
        privacyShot: false,
        searchFocus: false,
        keyword: '小当家',
        keywordInit: '小当家',
        recent: ['小当家', '批量 · 6 个节目', '不存在的片名', '中华一番']
      })
      return
    }
    if (mode === 'batch') {
      var sample = '小当家\n中华小当家 第二季，中华一番\n神厨小福贵、不存在的片名'
      var sampleCount = splitTitles(sample).length
      this._paste = sample
      this.cover({
        sheet: true,
        searchOn: false,
        noticeOn: false,
        privacyShot: false,
        batchFocus: false,
        pasteInit: sample,
        recognized: sampleCount,
        batchLabel: '检索 ' + sampleCount + ' 个节目',
        invalidCount: 0
      })
      return
    }
    this._shotMode = mode
    this.cover({ searchOn: false, sheet: false, noticeOn: false, privacyShot: false })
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
})
