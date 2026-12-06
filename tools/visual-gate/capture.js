#!/usr/bin/env node
/* 卡口二截图。需要本机安装微信开发者工具，并把工具路径放在环境变量 WECHAT_DEVTOOLS。
 * 工程目录用 MINIPROGRAM_DIR，不要写进仓库。没有工具时退出码 2，不假装截过图。
 * 滚动用 MiniProgram.pageScrollTo。automator 的 Page 没有 scrollTo。 */
const fs = require('fs')
const path = require('path')

const root = path.join(__dirname)
const states = JSON.parse(fs.readFileSync(path.join(root, 'states.json'), 'utf8'))
const { spawn } = require('child_process')
const outDir = process.env.VISUAL_OUT || path.join(root, 'artifacts', 'local', 'shots', 'ip17')
const project = process.env.MINIPROGRAM_DIR
const cli = process.env.WECHAT_DEVTOOLS
const PERSONA = { A: 'luming', B: 'fresh', C: 'fresh', O: 'lin', '游客': '' }
const EXPECT_UID = { luming: 'SENH10001', fresh: 'SENH10002', lin: 'SENH10003' }
const TAB_ROUTES = {
  'pages/home/index': true,
  'pages/searches/index': true,
  'pages/orders/index': true,
  'pages/shop/index': true,
  'pages/me/index': true
}

function fail(code, message) {
  console.error(message)
  process.exit(code)
}

function componentArg() {
  const index = process.argv.indexOf('--component')
  if (index >= 0 && process.argv[index + 1]) return process.argv[index + 1]
  return process.env.VISUAL_COMPONENT || ''
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function decodeShot(data) {
  if (Buffer.isBuffer(data)) return data
  if (typeof data === 'string') return Buffer.from(data, 'base64')
  throw new Error('截图没有返回图片数据')
}

function fixedBottomPx(route, imageWidth) {
  if (!TAB_ROUTES[route]) return 0
  return Math.round(136 * imageWidth / 750)
}

function stitchShots(pieces, scrollHeight, windowWidth, fixedBottom) {
  const PNG = require('pngjs').PNG
  const first = pieces[0].png
  const ratio = first.width / windowWidth
  const outH = Math.max(first.height, Math.round(scrollHeight * ratio))
  const out = new PNG({ width: first.width, height: outH })
  let written = 0
  pieces.forEach((piece, index) => {
    const last = index === pieces.length - 1
    let srcY = 0
    let copyH = piece.png.height
    if (!last && fixedBottom) copyH = Math.max(0, piece.png.height - fixedBottom)
    const dest = Math.round(piece.offset * ratio)
    if (dest < written) {
      const skip = written - dest
      srcY += skip
      copyH -= skip
    }
    const destY = Math.max(dest, written)
    copyH = Math.min(copyH, piece.png.height - srcY, out.height - destY)
    if (copyH <= 0) return
    for (let y = 0; y < copyH; y++) {
      const si = (srcY + y) * piece.png.width * 4
      const di = (destY + y) * out.width * 4
      piece.png.data.copy(out.data, di, si, si + piece.png.width * 4)
    }
    written = destY + copyH
  })
  return PNG.sync.write(out)
}

async function scrollTo(mini, top) {
  if (typeof mini.pageScrollTo === 'function') {
    await mini.pageScrollTo(top)
    return
  }
  await mini.callWxMethod('pageScrollTo', { scrollTop: top, duration: 0 })
}

function pageUrl(state) {
  let url = state.route.startsWith('/') ? state.route : '/' + state.route
  const extra = []
  if (state.query) {
    Object.keys(state.query).forEach((key) => {
      extra.push(key + '=' + encodeURIComponent(state.query[key]))
    })
  }
  if (state.only) extra.push('only=' + encodeURIComponent(state.only))
  if (!extra.length) return url
  return url + (url.includes('?') ? '&' : '?') + extra.join('&')
}

async function goTo(mini, url) {
  let last = '没有打开'
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      await mini.evaluate(function (target) {
        wx.reLaunch({ url: target })
      }, url)
      await sleep(700 + attempt * 400)
      const page = await mini.currentPage()
      if (page && (!page.path || url.indexOf(page.path) !== -1 || url.indexOf(String(page.path).replace(/^\//, '')) !== -1)) {
        return page
      }
      if (page) return page
      last = 'currentPage 为空'
    } catch (err) {
      last = err && err.message ? err.message : String(err)
      console.error('打开重试', attempt, url, last)
      await sleep(1000)
    }
  }
  throw new Error('打不开 ' + url + '：' + last)
}

async function openPage(mini, state) {
  return goTo(mini, pageUrl(state))
}

function wsEndpoint() {
  if (process.env.VISUAL_WS) return process.env.VISUAL_WS
  if (process.env.VISUAL_AUTO_PORT) return 'ws://127.0.0.1:' + process.env.VISUAL_AUTO_PORT
  return ''
}

function spawnAuto(port) {
  return new Promise((resolve, reject) => {
    const child = spawn(cli, ['auto', '--project', project, '--auto-port', String(port)], {
      stdio: ['ignore', 'pipe', 'pipe']
    })
    let buf = ''
    const take = (chunk) => {
      buf += String(chunk)
      if (buf.length > 4000) buf = buf.slice(-4000)
    }
    child.stdout.on('data', take)
    child.stderr.on('data', take)
    child.on('error', reject)
    setTimeout(() => resolve({ child, log: () => buf }), 1500)
  })
}

async function openMini(automator) {
  const endpoint = wsEndpoint()
  if (endpoint) {
    console.log('连接已有自动化端口', endpoint)
    return { mini: await automator.connect({ wsEndpoint: endpoint }), external: true, child: null }
  }
  if (process.env.VISUAL_SPAWN_AUTO === '1') {
    const port = 9420
    console.log('启动 cli auto --auto-port', port)
    const started = await spawnAuto(port)
    try {
      const mini = await automator.connect({ wsEndpoint: 'ws://127.0.0.1:' + port })
      return { mini, external: false, child: started.child }
    } catch (err) {
      const detail = started.log()
      throw new Error((err && err.message ? err.message : String(err)) + (detail ? '\n' + detail : ''))
    }
  }
  return { mini: await automator.launch({ cliPath: cli, projectPath: project }), external: false, child: null }
}

async function invoke(mini, method, arg) {
  try {
    return await mini.evaluate(function (name, value) {
      var pages = getCurrentPages()
      var page = pages[pages.length - 1]
      var fn = page && page[name]
      if (typeof fn !== 'function') return ''
      var result = fn.call(page, value)
      return result == null ? '1' : String(result)
    }, method, arg == null ? '' : arg)
  } catch (err) {
    console.error(method, err && err.message ? err.message : err)
    return ''
  }
}

async function sessionUid(mini) {
  try {
    return await mini.evaluate(function () {
      var saved = wx.getStorageSync('nadou.session.v1')
      var user = saved && saved.user
      return (user && user.uid) || ''
    })
  } catch (err) {
    return ''
  }
}

async function logout(mini) {
  const page = await goTo(mini, '/pages/me/index')
  await page.waitFor(400)
  const button = await page.$('.shot-logout')
  if (button) await button.tap()
  else await invoke(mini, 'clearTestSession')
  try { await mini.callWxMethod('removeStorageSync', 'nadou.session.v1') } catch (err) {}
  await sleep(400)
}

async function ensurePersona(mini, persona, current) {
  const code = PERSONA[persona]
  const guest = !persona || persona === '-' || persona === '游客' || code === ''
  if (guest) {
    if (current !== '') await logout(mini)
    return ''
  }
  if (code === undefined) return current
  const want = EXPECT_UID[code] || ''
  if (current === code) {
    const uid = await sessionUid(mini)
    if (!want || uid === want) return code
  }
  await logout(mini)
  const page = await goTo(mini, '/pages/login/index')
  await page.waitFor(600)
  const button = await page.$('.shot-' + code)
  if (button) await button.tap()
  else await invoke(mini, 'acceptPersona', code)
  await sleep(1000)
  const uid = await sessionUid(mini)
  if (want && uid !== want) console.error('会话不是预期身份', code, '当前', uid || '空')
  return code
}

async function primeStorage(mini, state) {
  if (!state.storage) return
  await mini.callWxMethod('setStorageSync', state.storage.key, state.storage.value)
}

async function discoverListing(mini) {
  const fixed = await goTo(mini, '/pages/listing/index?id=acc-bj-cable')
  let missing = 'wait'
  for (let i = 0; i < 6 && missing === 'wait'; i++) {
    await fixed.waitFor(400)
    missing = await invoke(mini, 'shotMissing')
  }
  if (!missing) return fixed
  await mini.callWxMethod('setStorageSync', 'nadou.searchesFilter', 'unlocked')
  const page = await goTo(mini, '/pages/searches/index')
  let id = ''
  for (let i = 0; i < 8 && !id; i++) {
    await page.waitFor(500)
    id = await invoke(mini, 'firstListingId')
  }
  if (!id) throw new Error('没有找到可截图的线索详情。新验收库用 acc-bj-cable，旧库请先打开线索页已解锁再截。')
  return goTo(mini, '/pages/listing/index?id=' + id)
}

async function discoverHistory(mini) {
  const page = await goTo(mini, '/pages/searches/index')
  await page.waitFor(1200)
  const id = await invoke(mini, 'firstSearchId')
  if (!id) throw new Error('没有检索记录，历史结果页无法打开')
  return goTo(mini, '/pages/result/index?id=' + id + '&history=1')
}

function cropFrame(img) {
  const w = img.width
  const h = img.height
  const at = (x, y) => {
    const i = (y * w + x) * 4
    return (img.data[i] << 16) | (img.data[i + 1] << 8) | img.data[i + 2]
  }
  const edge = at(1, 1)
  const mid = at(Math.floor(w / 2), Math.floor(h / 2))
  if (edge === mid) return img
  let top = 0
  let left = 0
  let right = w - 1
  let bottom = h - 1
  while (top < h / 6 && at(Math.floor(w / 2), top) === edge) top += 1
  while (bottom > h * 5 / 6 && at(Math.floor(w / 2), bottom) === edge) bottom -= 1
  while (left < w / 6 && at(left, Math.floor(h / 2)) === edge) left += 1
  while (right > w * 5 / 6 && at(right, Math.floor(h / 2)) === edge) right -= 1
  if (top < 8 && left < 8 && h - 1 - bottom < 8 && w - 1 - right < 8) return img
  const PNG = require('pngjs').PNG
  const width = Math.max(1, right - left + 1)
  const height = Math.max(1, bottom - top + 1)
  const out = new PNG({ width, height })
  for (let y = 0; y < height; y++) {
    const si = ((top + y) * w + left) * 4
    const di = y * width * 4
    img.data.copy(out.data, di, si, si + width * 4)
  }
  return out
}

function scaleWidth(img, width) {
  const PNG = require('pngjs').PNG
  const height = Math.max(1, Math.round(img.height * width / img.width))
  const dst = new PNG({ width, height })
  for (let y = 0; y < height; y++) {
    const sy = Math.min(img.height - 1, Math.floor(y * img.height / height))
    for (let x = 0; x < width; x++) {
      const sx = Math.min(img.width - 1, Math.floor(x * img.width / width))
      const si = (sy * img.width + sx) * 4
      const di = (y * width + x) * 4
      dst.data[di] = img.data[si]
      dst.data[di + 1] = img.data[si + 1]
      dst.data[di + 2] = img.data[si + 2]
      dst.data[di + 3] = 255
    }
  }
  return dst
}

function padHeight(img, height) {
  if (img.height === height) return img
  const PNG = require('pngjs').PNG
  const out = new PNG({ width: img.width, height })
  for (let i = 0; i < out.data.length; i += 4) {
    out.data[i] = out.data[i + 1] = out.data[i + 2] = out.data[i + 3] = 255
  }
  const copyH = Math.min(img.height, height)
  img.data.copy(out.data, 0, 0, copyH * img.width * 4)
  return out
}

function paintPathBar(img) {
  const strip = Math.min(34, Math.floor(img.height * 0.04))
  const w = img.width
  const y0 = img.height - strip
  if (y0 < 8) return img
  const sampleY = y0 - 6
  const x1 = Math.floor(w * 0.32)
  const x2 = Math.floor(w * 0.68)
  const buckets = new Map()
  for (let x = x1; x < x2; x += 2) {
    const i = (sampleY * w + x) * 4
    const key = (img.data[i] << 16) | (img.data[i + 1] << 8) | img.data[i + 2]
    buckets.set(key, (buckets.get(key) || 0) + 1)
  }
  let best = 0xf5f7fb
  let count = 0
  buckets.forEach(function (n, key) {
    if (n > count) { count = n; best = key }
  })
  const red = (best >> 16) & 255
  const green = (best >> 8) & 255
  const blue = best & 255
  const left = Math.min(w, 128)
  const right = Math.min(w, 96)
  function fill(x, y) {
    const i = (y * w + x) * 4
    img.data[i] = red
    img.data[i + 1] = green
    img.data[i + 2] = blue
    img.data[i + 3] = 255
  }
  for (let y = y0; y < img.height; y++) {
    for (let x = 0; x < left; x++) fill(x, y)
    for (let x = w - right; x < w; x++) fill(x, y)
  }
  return img
}

function normalizeFile(file, state) {
  const PNG = require('pngjs').PNG
  let img = PNG.sync.read(fs.readFileSync(file))
  const raw = img.width + 'x' + img.height
  img = paintPathBar(img)
  img = cropFrame(img)
  if (img.width !== 750) img = scaleWidth(img, 750)
  if (state && state.height && !state.long) {
    if (img.height < state.height) img = padHeight(img, state.height)
    else if (img.height > state.height) {
      const PNG = require('pngjs').PNG
      const cut = new PNG({ width: img.width, height: state.height })
      img.data.copy(cut.data, 0, 0, state.height * img.width * 4)
      img = cut
    }
  } else if (state && state.height && img.height < state.height) {
    img = padHeight(img, state.height)
  }
  fs.writeFileSync(file, PNG.sync.write(img))
  console.log('norm', raw, '->', img.width + 'x' + img.height)
}

async function oneShot(mini, file) {
  const raw = await mini.screenshot()
  fs.writeFileSync(file, decodeShot(raw))
}

async function captureLong(mini, page, state, file) {
  const PNG = require('pngjs').PNG
  const info = await mini.systemInfo()
  const viewH = info.windowHeight || 874
  const viewW = info.windowWidth || 402
  let scrollH = viewH
  try {
    const size = await page.size()
    if (size && size.height > scrollH) scrollH = size.height
  } catch (err) {
    scrollH = viewH
  }
  if (scrollH <= viewH + 2) {
    await oneShot(mini, file)
    return
  }
  const fixedCss = TAB_ROUTES[state.route] ? (136 * viewW / 750) : 0
  const stepCss = Math.max(1, Math.floor(viewH - fixedCss))
  const pieces = []
  let offset = 0
  while (offset < scrollH - 1 && pieces.length < 16) {
    await scrollTo(mini, offset)
    await sleep(250)
    const raw = await mini.screenshot()
    pieces.push({ offset, png: PNG.sync.read(decodeShot(raw)) })
    if (offset + viewH >= scrollH - 1) break
    const stepped = offset + stepCss
    const next = stepped + viewH > scrollH ? Math.max(0, scrollH - viewH) : stepped
    if (next <= offset) break
    offset = next
  }
  const fixed = fixedBottomPx(state.route, pieces[0].png.width)
  fs.writeFileSync(file, stitchShots(pieces, scrollH, viewW, fixed))
}

async function captureState(mini, state, file) {
  await primeStorage(mini, state)
  let page
  if (state.discover === 'listing') page = await discoverListing(mini)
  else if (state.discover === 'history') page = await discoverHistory(mini)
  else page = await openPage(mini, state)
  await page.waitFor(state.settle || 500)
  if (state.prepare) {
    const called = await invoke(mini, 'prepareShot', state.prepare)
    if (!called) {
      const sel = state.prepare === 'search' ? '.shot-search' : state.prepare === 'batch' ? '.shot-batch' : ''
      if (sel) {
        const el = await page.$(sel)
        if (el) await el.tap()
      }
    }
    await sleep(400)
  }
  if (state.editPhone) {
    await invoke(mini, 'onPhoneEdit')
    await sleep(300)
  }
  if (state.long || state.only) await captureLong(mini, page, state, file)
  else await oneShot(mini, file)
  normalizeFile(file, state)
}

function reportDevice(system) {
  const ratio = system.pixelRatio || 1
  const wide = Math.round((system.windowWidth || 0) * ratio)
  const high = Math.round((system.windowHeight || 0) * ratio)
  console.log(
    '逻辑尺寸 ' + system.windowWidth + '×' + system.windowHeight
    + '，像素比 ' + ratio
    + '。附录 C 期望 402×874、像素比 3（截图像素约 1206×2622）。'
    + '按当前像素比，截图像素约 ' + wide + '×' + high + '。'
  )
  if (system.windowWidth !== 402 || system.windowHeight !== 874) {
    fail(1, '模拟器不是 402×874。请在开发者工具里把设备改成宽 402、高 874 再截。当前 '
      + system.windowWidth + '×' + system.windowHeight)
  }
  if (ratio !== 3) {
    console.error('像素比不是 3。开发者工具有时按屏幕缩放出图（例如宽 684），比对会先缩放到宽 750，高度差 1px 会垫齐。')
  }
}

async function main() {
  if (!wsEndpoint() && (!project || !cli)) {
    fail(2, '未设置 MINIPROGRAM_DIR 或 WECHAT_DEVTOOLS，也没有 VISUAL_AUTO_PORT / VISUAL_WS。跳过截图。')
  }
  let automator
  try {
    automator = require('miniprogram-automator')
  } catch (err) {
    fail(2, '未安装 miniprogram-automator。在 tools/visual-gate 执行 npm install 后再试。')
  }
  fs.mkdirSync(outDir, { recursive: true })
  const only = componentArg()
  const frames = only
    ? [{
      frame: 'components_' + only.replace(/[^a-z0-9-]+/gi, '_'),
      route: 'pages/dev-components/index',
      only: only,
      long: true,
      settle: 400
    }]
    : states
  const opened = await openMini(automator)
  const mini = opened.mini
  let persona = 'unknown'
  try {
    const system = await mini.systemInfo()
    reportDevice(system)
    for (const state of frames) {
      persona = await ensurePersona(mini, state.persona, persona)
      const file = path.join(outDir, state.frame + '.png')
      await captureState(mini, state, file)
      console.log('shot', state.frame)
    }
  } finally {
    if (opened.external) {
      try { await mini.disconnect() } catch (err) {}
    } else {
      try { await mini.close() } catch (err) {}
    }
    if (opened.child) opened.child.kill()
  }
}

if (require.main === module) {
  main().catch((err) => fail(1, err && err.message ? err.message : String(err)))
}

module.exports = { decodeShot, fixedBottomPx, stitchShots, componentArg, pageUrl, wsEndpoint }
