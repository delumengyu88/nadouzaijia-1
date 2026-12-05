// 红包分享封面（5:4）：离屏 canvas 画出「N 灵石 · 仅 SENHxxxxx 可领」。画不出来时返回空，用默认截图。
function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath()
  ctx.moveTo(x + r, y)
  ctx.arcTo(x + w, y, x + w, y + h, r)
  ctx.arcTo(x + w, y + h, x, y + h, r)
  ctx.arcTo(x, y + h, x, y, r)
  ctx.arcTo(x, y, x + w, y, r)
  ctx.closePath()
}

function loadImage(canvas, src) {
  return new Promise(function (resolve) {
    var img = canvas.createImage()
    img.onload = function () { resolve(img) }
    img.onerror = function () { resolve(null) }
    img.src = src
  })
}

function draw(amount, toUid) {
  if (typeof wx.createOffscreenCanvas !== 'function') return Promise.resolve('')
  var W = 500
  var H = 400
  var canvas
  try { canvas = wx.createOffscreenCanvas({ type: '2d', width: W, height: H }) } catch (err) { return Promise.resolve('') }
  if (!canvas || !canvas.getContext) return Promise.resolve('')
  var ctx = canvas.getContext('2d')
  return Promise.all([
    loadImage(canvas, '/assets/gem-lg.png'),
    loadImage(canvas, '/assets/star.png'),
    loadImage(canvas, '/assets/spark.png')
  ]).then(function (imgs) {
    var g = ctx.createLinearGradient(0, 0, W, H)
    g.addColorStop(0, '#7AF5FE')
    g.addColorStop(0.55, '#A6F4EB')
    g.addColorStop(1, '#E9FBF8')
    ctx.fillStyle = g
    ctx.fillRect(0, 0, W, H)
    if (imgs[1]) ctx.drawImage(imgs[1], W - 190, 30, 48, 48)
    if (imgs[2]) ctx.drawImage(imgs[2], W - 70, 56, 30, 30)
    ctx.fillStyle = '#2F2F2F'
    roundRect(ctx, 34, 34, 124, 40, 20)
    ctx.fill()
    ctx.fillStyle = '#7AF5FE'
    ctx.font = 'bold 22px sans-serif'
    ctx.textBaseline = 'middle'
    ctx.fillText('灵石红包', 52, 54)
    ctx.fillStyle = '#2F2F2F'
    ctx.textBaseline = 'alphabetic'
    ctx.font = 'italic 900 120px sans-serif'
    var num = String(amount)
    ctx.fillText(num, 34, 220)
    var w = ctx.measureText(num).width
    ctx.font = 'bold 36px sans-serif'
    ctx.fillText(' 灵石', 34 + w, 220)
    if (imgs[0]) {
      ctx.save()
      ctx.translate(W - 120, H - 180)
      ctx.rotate(-8 * Math.PI / 180)
      ctx.drawImage(imgs[0], -95, -95, 190, 190)
      ctx.restore()
    }
    ctx.fillStyle = '#0A7F96'
    ctx.font = 'bold 26px sans-serif'
    ctx.fillText('仅 ' + toUid + ' 可领 · 24 小时内有效', 34, H - 36)
    return new Promise(function (resolve) {
      wx.canvasToTempFilePath({
        canvas: canvas,
        fileType: 'png',
        success: function (res) { resolve(res.tempFilePath || '') },
        fail: function () { resolve('') }
      })
    })
  }, function () { return '' })
}

module.exports = { draw: draw }
