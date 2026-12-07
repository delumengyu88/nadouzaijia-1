#!/usr/bin/env node
/* 把截图缩到宽 750，盖住状态栏、胶囊和 Home Indicator，再和设计基线叠图。
 * 阈值：差异占比 ≤ 0.5%，单块连通区 ≤ 3000 px²。 */
const fs = require('fs')
const path = require('path')

const root = path.join(__dirname)
const config = JSON.parse(fs.readFileSync(path.join(root, 'config.json'), 'utf8'))
const states = JSON.parse(fs.readFileSync(path.join(root, 'states.json'), 'utf8'))
const baseline = process.env.VISUAL_BASELINE || path.join(root, '..', '..', 'tests', 'visual', 'baseline')
const shots = process.env.VISUAL_SHOTS || path.join(root, 'artifacts', 'local', 'shots', 'ip17')
const outDir = process.env.VISUAL_DIFF || path.join(root, 'artifacts', 'local', 'diff', 'ip17')

function fail(message) {
  console.error(message)
  process.exit(1)
}

let PNG
let pixelmatch
try {
  PNG = require('pngjs').PNG
  pixelmatch = require('pixelmatch')
} catch (err) {
  fail('缺少 pngjs / pixelmatch。请在 tools/visual-gate 执行 npm install。')
}

function readPng(file) {
  return PNG.sync.read(fs.readFileSync(file))
}

function fitHeight(img, height) {
  if (img.height === height) return img
  const out = new PNG({ width: img.width, height })
  for (let i = 0; i < out.data.length; i += 4) {
    out.data[i] = out.data[i + 1] = out.data[i + 2] = 255
    out.data[i + 3] = 255
  }
  const copyH = Math.min(img.height, height)
  img.data.copy(out.data, 0, 0, copyH * img.width * 4)
  return out
}

function scaleToWidth(src, width) {
  const height = Math.max(1, Math.round(src.height * width / src.width))
  const dst = new PNG({ width, height })
  for (let y = 0; y < height; y++) {
    const sy = Math.min(src.height - 1, Math.floor(y * src.height / height))
    for (let x = 0; x < width; x++) {
      const sx = Math.min(src.width - 1, Math.floor(x * src.width / width))
      const si = (sy * src.width + sx) * 4
      const di = (y * width + x) * 4
      dst.data[di] = src.data[si]
      dst.data[di + 1] = src.data[si + 1]
      dst.data[di + 2] = src.data[si + 2]
      dst.data[di + 3] = 255
    }
  }
  return dst
}

function paint(img, x, y, w, h) {
  const x0 = Math.max(0, x)
  const y0 = Math.max(0, y)
  const x1 = Math.min(img.width, x + w)
  const y1 = Math.min(img.height, y + h)
  for (let yy = y0; yy < y1; yy++) {
    for (let xx = x0; xx < x1; xx++) {
      const i = (yy * img.width + xx) * 4
      img.data[i] = img.data[i + 1] = img.data[i + 2] = 255
      img.data[i + 3] = 255
    }
  }
}

function mask(img, frameHeight) {
  const m = config.masks
  paint(img, 0, m.statusBar.y, img.width, m.statusBar.h)
  paint(img, m.capsule.x, m.capsule.y, m.capsule.w, m.capsule.h)
  paint(img, 0, frameHeight - m.homeIndicator, img.width, m.homeIndicator)
}

function regions(diff, width, height) {
  const seen = new Uint8Array(width * height)
  const found = []
  const stack = []
  for (let i = 0; i < width * height; i++) {
    if (!diff[i] || seen[i]) continue
    let minX = width
    let minY = height
    let maxX = 0
    let maxY = 0
    let area = 0
    stack.push(i)
    seen[i] = 1
    while (stack.length) {
      const cur = stack.pop()
      const x = cur % width
      const y = (cur / width) | 0
      area++
      if (x < minX) minX = x
      if (y < minY) minY = y
      if (x > maxX) maxX = x
      if (y > maxY) maxY = y
      const near = [cur - 1, cur + 1, cur - width, cur + width]
      for (const n of near) {
        if (n < 0 || n >= width * height || seen[n] || !diff[n]) continue
        const nx = n % width
        if (Math.abs(nx - x) > 1) continue
        seen[n] = 1
        stack.push(n)
      }
    }
    found.push({ x: minX, y: minY, w: maxX - minX + 1, h: maxY - minY + 1, area })
  }
  return found
}

function compareAll() {
if (require.main !== module) return
fs.mkdirSync(outDir, { recursive: true })
const frames = []
for (const state of states) {
  if (state.gate === false) continue
  const designFile = path.join(baseline, state.frame + '.png')
  const shotFile = path.join(shots, state.frame + '.png')
  if (!fs.existsSync(shotFile)) {
    frames.push({
      frame: state.frame,
      route: state.route,
      state: state.state,
      status: 'missing',
      diffRatio: null,
      limit: config.diffRatio,
      regions: [],
      diffImage: null
    })
    continue
  }
  const design = readPng(designFile)
  let shot = readPng(shotFile)
  const sourceWidth = shot.width
  if (shot.width !== config.designWidth) shot = scaleToWidth(shot, config.designWidth)
  const slack = 4
  let padded = false
  if (Math.abs(shot.height - design.height) <= slack && shot.height !== design.height) {
    shot = fitHeight(shot, design.height)
    padded = true
  }
  const height = Math.min(design.height, shot.height)
  const designView = fitHeight(design, height)
  const shotView = fitHeight(shot, height)
  const width = config.designWidth
  mask(designView, design.height)
  mask(shotView, shot.height)
  const diffPng = new PNG({ width, height })
  const count = pixelmatch(designView.data, shotView.data, diffPng.data, width, height, {
    threshold: config.pixelmatchThreshold,
    includeAA: config.includeAA
  })
  const maskPixels = config.masks.statusBar.h * width
    + config.masks.capsule.w * config.masks.capsule.h
    + config.masks.homeIndicator * width
  const compared = Math.max(1, width * height - maskPixels)
  const ratio = count / compared
  const bits = new Uint8Array(width * height)
  for (let i = 0; i < width * height; i++) {
    const o = i * 4
    bits[i] = diffPng.data[o] > 0 || diffPng.data[o + 1] > 0 || diffPng.data[o + 2] > 0 ? 1 : 0
  }
  const boxes = regions(bits, width, height).filter((box) => box.area > config.regionArea)
  const diffFile = path.join(outDir, state.frame + '.diff.png')
  fs.writeFileSync(diffFile, PNG.sync.write(diffPng))
  const heightMatch = design.height === shot.height
  const failed = ratio > config.diffRatio || boxes.length > 0 || !heightMatch
  frames.push({
    frame: state.frame,
    route: state.route,
    state: state.state,
    status: state.gate === false ? 'extra' : (failed ? 'failed' : 'passed'),
    diffRatio: Number(ratio.toFixed(4)),
    limit: config.diffRatio,
    sourceWidth,
    padded,
    heightMatch,
    regions: boxes,
    diffImage: diffFile
  })
  console.log(state.frame, failed ? 'failed' : 'passed', ratio.toFixed(4))
}

const summary = {
  total: frames.length,
  passed: frames.filter((row) => row.status === 'passed').length,
  failed: frames.filter((row) => row.status === 'failed').length,
  missing: frames.filter((row) => row.status === 'missing').length
}
const report = { device: config.device, summary, frames }
const reportFile = path.join(path.dirname(outDir), '..', 'diff-report.json')
fs.mkdirSync(path.dirname(reportFile), { recursive: true })
fs.writeFileSync(path.join(root, 'artifacts', 'local', 'diff-report.json'), JSON.stringify(report, null, 1))
require('./report')
if (summary.failed || summary.missing) process.exit(1)
}

compareAll()
module.exports = { fitHeight, scaleToWidth }
