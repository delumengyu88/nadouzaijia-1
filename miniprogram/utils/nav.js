function layout() {
  var info = { statusBarHeight: 20 }
  try {
    if (typeof wx.getWindowInfo === 'function') info = wx.getWindowInfo() || info
    else if (typeof wx.getSystemInfoSync === 'function') info = wx.getSystemInfoSync() || info
  } catch (err) {
    info = { statusBarHeight: 20 }
  }
  var status = info.statusBarHeight || 20
  return { statusBarHeight: status, navHeight: status + 44 }
}

function syncTab(page, index) {
  if (page && typeof page.getTabBar === 'function' && page.getTabBar()) {
    page.getTabBar().setData({ selected: index })
  }
}

function back(fallback) {
  if (getCurrentPages().length > 1) wx.navigateBack()
  else wx.switchTab({ url: fallback || '/pages/home/index' })
}

module.exports = { layout: layout, syncTab: syncTab, back: back }
