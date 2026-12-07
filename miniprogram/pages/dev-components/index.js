var dev = require('../../utils/dev-only')

var ICONS = ['search', 'right', 'left', 'down', 'close', 'check', 'download', 'gem', 'gift', 'headset', 'list', 'receipt', 'user', 'zoom', 'lock', 'copy', 'clock', 'file', 'shield', 'phone', 'wechat', 'plus', 'minus', 'home']

var ALIAS = {
  icon: 'icon',
  button: 'button',
  chip: 'chip',
  tag: 'tag',
  nav: 'nav',
  'nav-back-home': 'nav',
  'nav-bar': 'nav',
  search: 'search',
  'search-bar': 'search',
  field: 'field',
  tile: 'tile',
  'feature-tile': 'tile',
  list: 'list',
  'list-row': 'list',
  vip: 'vip',
  'vip-card': 'vip',
  tier: 'tier',
  'tier-option': 'tier',
  service: 'service',
  'service-card': 'service',
  topbar: 'topbar',
  'top-bar': 'topbar',
  notice: 'notice',
  'notice-card': 'notice',
  empty: 'empty',
  'empty-state': 'empty',
  dialog: 'dialog',
  sheet: 'sheet',
  'bottom-sheet': 'sheet',
  tab: 'tab',
  'tab-bar': 'tab'
}

var NAMES = ['icon', 'button', 'chip', 'tag', 'nav', 'search', 'field', 'tile', 'list', 'vip', 'tier', 'service', 'topbar', 'notice', 'empty', 'dialog', 'sheet', 'tab']

function visibility(only) {
  var visible = {}
  NAMES.forEach(function (name) {
    visible[name] = !only || only === name
  })
  if (!only) {
    visible.dialog = false
    visible.sheet = false
  }
  return visible
}

Page({
  data: {
    allowed: false,
    unknown: false,
    only: '',
    icons: ICONS,
    tabs: ['clue', 'orders', 'search', 'gem', 'me'],
    visible: visibility('')
  },
  onLoad: function (query) {
    if (!dev.isDevelop()) {
      wx.switchTab({ url: '/pages/home/index' })
      return
    }
    var raw = query && query.only ? String(query.only) : ''
    var only = raw ? (ALIAS[raw] || '') : ''
    var unknown = !!raw && !only
    this.setData({
      allowed: true,
      only: unknown ? raw : only,
      unknown: unknown,
      visible: unknown ? visibility('__none__') : visibility(only)
    })
  },
  noop: function () {}
})
