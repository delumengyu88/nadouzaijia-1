// 灵石红包分享卡片（v3 定稿，tokens v1.0.6）：1000×800 离屏 canvas，背景是打包的 bg.png
// （红底、翻盖、铆钉、徽章、宝石、标题都已烘焙），程序只画金额 N + 「灵石」和底部「先领先得」。
// 画不出来时返回空，微信用默认截图。
//
// canvas 取不到 wxss 变量，下面的色值写成常量（见设计稿 spec §6.2），token 改了要同步改这里。
var GOLD_STOPS = [
  [0, '#FFF8DC'], // color/share-card/gold-light
  [0.3, '#FFEBB0'], // color/share-card/gold-sheen
  [0.55, '#FFDD85'], // color/share-card/gold
  [0.78, '#FFF0BE'], // color/share-card/gold-sheen-2
  [1, '#F8CE6A'] // color/share-card/gold-deep
]
var OUTLINE = '#4A0609' // color/share-card/outline：金额、单位的描边和投影
var FOOT_COLOR = '#FFF3D6' // color/share-card/champagne-light：底部「先领先得」
var GOLD_FALLBACK = '#FFF8DC' // color/share-card/gold-light：不支持渐变时的纯色

var W = 1000
var H = 800
var CENTER_X = 500
var BASELINE = 688
var MAX_WIDTH = 680
var MIN_SIZE = 64
var GAP = 18
var FOOT_TEXT = '先领先得'
var FOOT_SIZE = 36
var FOOT_BASELINE = 772
var BG = '/assets/share-card-bg.png'

// 起始字号按位数：1–2 位 196，3 位 180，4 位 156，5 位 134
function startSize(digits) {
  if (digits <= 2) return 196
  if (digits === 3) return 180
  if (digits === 4) return 156
  return 134
}

function unitSize(numSize) {
  return Math.max(40, Math.round(numSize * 0.34))
}

function amountText(amount) {
  var n = Math.floor(Number(amount) || 0)
  if (n < 1) n = 1
  if (n > 99999) n = 99999
  return String(n)
}

// measure(text, px) → 宽度。总宽超过 680 时数字字号每次减 2，最小 64。
function layout(amount, measure) {
  var num = amountText(amount)
  var size = startSize(num.length)
  var unit
  var numW
  var unitW
  while (true) {
    unit = unitSize(size)
    numW = measure(num, size)
    unitW = measure('灵石', unit)
    if (numW + GAP + unitW <= MAX_WIDTH || size <= MIN_SIZE) break
    size = Math.max(MIN_SIZE, size - 2)
  }
  var total = numW + GAP + unitW
  var left = CENTER_X - total / 2
  return {
    text: num,
    numSize: size,
    unitSize: unit,
    numX: left,
    unitX: left + numW + GAP,
    total: total,
    baseline: BASELINE
  }
}

function loadImage(canvas, src) {
  return new Promise(function (resolve) {
    var img = canvas.createImage()
    img.onload = function () { resolve(img) }
    img.onerror = function () { resolve(null) }
    img.src = src
  })
}

function goldFill(ctx, size) {
  try {
    var g = ctx.createLinearGradient(0, BASELINE - size * 0.73, 0, BASELINE)
    GOLD_STOPS.forEach(function (s) { g.addColorStop(s[0], s[1]) })
    return g
  } catch (err) {
    return GOLD_FALLBACK
  }
}

function goldText(ctx, text, x, size, stroke) {
  ctx.font = 'bold ' + size + 'px sans-serif'
  ctx.lineJoin = 'round'
  ctx.strokeStyle = OUTLINE
  ctx.lineWidth = stroke * 2
  ctx.shadowColor = 'rgba(74,6,9,0.55)'
  ctx.shadowOffsetY = 4
  ctx.shadowBlur = 3
  ctx.strokeText(text, x, BASELINE)
  ctx.shadowColor = 'rgba(0,0,0,0)'
  ctx.shadowOffsetY = 0
  ctx.shadowBlur = 0
  ctx.fillStyle = goldFill(ctx, size)
  ctx.fillText(text, x, BASELINE)
}

function paint(ctx, bg, amount) {
  if (bg) ctx.drawImage(bg, 0, 0, W, H)
  ctx.textBaseline = 'alphabetic'
  ctx.textAlign = 'left'
  var box = layout(amount, function (text, px) {
    ctx.font = 'bold ' + px + 'px sans-serif'
    return ctx.measureText(text).width
  })
  goldText(ctx, box.text, box.numX, box.numSize, 3)
  goldText(ctx, '灵石', box.unitX, box.unitSize, 1.8)
  ctx.font = 'bold ' + FOOT_SIZE + 'px sans-serif'
  ctx.textAlign = 'center'
  ctx.fillStyle = FOOT_COLOR
  ctx.fillText(FOOT_TEXT, CENTER_X, FOOT_BASELINE)
  ctx.textAlign = 'left'
  return box
}

function draw(amount) {
  if (typeof wx.createOffscreenCanvas !== 'function') return Promise.resolve('')
  var canvas
  try { canvas = wx.createOffscreenCanvas({ type: '2d', width: W, height: H }) } catch (err) { return Promise.resolve('') }
  if (!canvas || !canvas.getContext) return Promise.resolve('')
  var ctx = canvas.getContext('2d')
  return loadImage(canvas, BG).then(function (bg) {
    if (!bg) return ''
    paint(ctx, bg, amount)
    return new Promise(function (resolve) {
      wx.canvasToTempFilePath({
        canvas: canvas,
        fileType: 'jpg',
        quality: 0.9,
        success: function (res) { resolve(res.tempFilePath || '') },
        fail: function () { resolve('') }
      })
    })
  }, function () { return '' })
}

module.exports = { draw: draw, layout: layout, paint: paint, startSize: startSize, unitSize: unitSize }
