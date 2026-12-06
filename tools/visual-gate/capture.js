#!/usr/bin/env node
/* 卡口二截图。需要本机安装微信开发者工具，并把工具路径放在环境变量 WECHAT_DEVTOOLS。
 * 工程目录用 MINIPROGRAM_DIR，不要写进仓库。没有工具时退出码 2，不假装截过图。
 * 滚动用 MiniProgram.pageScrollTo。automator 的 Page 没有 scrollTo。 */
const fs = require('fs')
const path = require('path')

const root = path.join(__dirname)
const states = JSON.parse(fs.readFileSync(path.join(root, 'states.json'), 'utf8'))
const outDir = process.env.VISUAL_OUT || path.join(root, 'artifacts', 'local', 'shots', 'ip17')
const project = process.env.MINIPROGRAM_DIR
const cli = process.env.WECHAT_DEVTOOLS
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

async function openPage(mini, state) {
  let url = '/' + state.route
  if (state.only) url += '?only=' + encodeURIComponent(state.only)
  return mini.reLaunch(url)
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
  const page = await openPage(mini, state)
  await page.waitFor(state.settle || 400)
  if (state.long || state.only) await captureLong(mini, page, state, file)
  else await oneShot(mini, file)
}

async function main() {
  if (!project || !cli) {
    fail(2, '未设置 MINIPROGRAM_DIR 或 WECHAT_DEVTOOLS，跳过截图。本环境没有微信开发者工具。')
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
  const mini = await automator.launch({ cliPath: cli, projectPath: project })
  try {
    const system = await mini.systemInfo()
    if (system.windowWidth !== 402) {
      fail(1, '模拟器宽度不是 402，当前 ' + system.windowWidth)
    }
    for (const state of frames) {
      const file = path.join(outDir, state.frame + '.png')
      await captureState(mini, state, file)
      console.log('shot', state.frame)
    }
  } finally {
    await mini.close()
  }
}

if (require.main === module) {
  main().catch((err) => fail(1, err && err.message ? err.message : String(err)))
}

module.exports = { decodeShot, fixedBottomPx, stitchShots, componentArg }
