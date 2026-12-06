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

async function openPage(mini, state) {
  return mini.reLaunch(pageUrl(state))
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

async function ensurePersona(mini, persona, current) {
  if (!persona || persona === '-') return current
  const code = PERSONA[persona]
  if (code === undefined) return current
  if (!code) {
    if (current === '') return current
    const page = await mini.reLaunch('/pages/me/index')
    await page.waitFor(400)
    try { await page.callMethod('clearTestSession') } catch (err) {}
    await sleep(400)
    return ''
  }
  if (current === code) return current
  const page = await mini.reLaunch('/pages/login/index')
  await page.waitFor(500)
  await page.callMethod('acceptPersona', code)
  await sleep(900)
  return code
}

async function primeStorage(mini, state) {
  if (!state.storage) return
  await mini.callWxMethod('setStorageSync', state.storage.key, state.storage.value)
}

async function discoverListing(mini) {
  await mini.callWxMethod('setStorageSync', 'nadou.searchesFilter', 'unlocked')
  const page = await mini.reLaunch('/pages/searches/index')
  await page.waitFor(1200)
  const id = await page.callMethod('firstListingId')
  if (!id) throw new Error('没有找到可截图的线索详情，请确认鹿鸣已解锁节目')
  return mini.reLaunch('/pages/listing/index?id=' + id)
}

async function oneShot(mini, file) {
  await mini.screenshot({ path: file })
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
  else page = await openPage(mini, state)
  await page.waitFor(state.settle || 500)
  if (state.prepare) {
    try { await page.callMethod('prepareShot', state.prepare) } catch (err) {}
    await sleep(300)
  }
  if (state.editPhone) {
    try { await page.callMethod('onPhoneEdit') } catch (err) {}
    await sleep(300)
  }
  if (state.long || state.only) await captureLong(mini, page, state, file)
  else await oneShot(mini, file)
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
  let persona = null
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
