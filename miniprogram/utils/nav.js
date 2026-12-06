function windowInfo() {
  var info = { statusBarHeight: 20, windowWidth: 375 }
  try {
    if (typeof wx.getWindowInfo === 'function') info = wx.getWindowInfo() || info
    else if (typeof wx.getSystemInfoSync === 'function') info = wx.getSystemInfoSync() || info
  } catch (err) {
    info = { statusBarHeight: 20, windowWidth: 375 }
  }
  return info
}

function layout() {
  var info = windowInfo()
  var status = info.statusBarHeight || 20
  var width = info.windowWidth || 375
  var cap = { top: status + 6, bottom: status + 38, height: 32, left: width - 96, right: width - 8 }
  try {
    if (typeof wx.getMenuButtonBoundingClientRect === 'function') {
      var box = wx.getMenuButtonBoundingClientRect()
      if (box && box.top && box.bottom && box.left) cap = box
    }
  } catch (err) {}
  var navHeight = Math.max(status + 44, (cap.bottom || status + 38) + 6)
  var capsuleBottom = cap.bottom || status + 38
  var capsulePad = Math.max(12, width - (cap.left || width - 96) + 10)
  return {
    statusBarHeight: status,
    navHeight: navHeight,
    capsuleTop: cap.top || status + 4,
    capsuleHeight: cap.height || 32,
    capsuleBottom: capsuleBottom,
    capsulePad: capsulePad,
    capsuleStar: capsulePad + 72,
    safeTop: capsuleBottom + 8,
    headerTop: capsuleBottom + 8
  }
}

function syncTab(page, index) {
  if (page && typeof page.getTabBar === 'function' && page.getTabBar()) {
    page.getTabBar().setData({ selected: index })
  }
}

function setDot(page, on) {
  if (page && typeof page.getTabBar === 'function' && page.getTabBar()) {
    page.getTabBar().setData({ showDot: !!on })
  }
}

function home() {
  wx.switchTab({ url: '/pages/home/index' })
}

function setTab(page, hidden) {
  if (page && typeof page.getTabBar === 'function' && page.getTabBar()) {
    page.getTabBar().setData({ hidden: !!hidden })
  }
}

function back(fallback) {
  if (getCurrentPages().length > 1) wx.navigateBack()
  else wx.switchTab({ url: fallback || '/pages/home/index' })
}

module.exports = { layout: layout, syncTab: syncTab, setDot: setDot, setTab: setTab, back: back, home: home }
