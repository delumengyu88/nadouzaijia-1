#!/usr/bin/env node
/* 卡口一：tokens.wxss 必须由 tokens.json 生成；新组件和改过的目录不许写死颜色/字号/间距/圆角。
 * 旧页面还没改完，错误指纹必须落在 scripts/tokens/lint-baseline.json 里，不能新增。
 * 用法：node scripts/check-tokens.js [--write-baseline]
 */
var fs = require('fs')
var path = require('path')
var cp = require('child_process')

var root = path.join(__dirname, '..')
var mp = path.join(root, 'miniprogram')
var tokensDir = path.join(root, 'scripts', 'tokens')
var writeBaseline = process.argv.indexOf('--write-baseline') !== -1

var strict = [
  /^components\//,
  /^custom-tab-bar\//,
  /^pages\/dev-components\//,
  /^styles\/tokens\.wxss$/,
  /^styles\/token-host\.wxss$/
]

function fail(message) {
  console.error(message)
  process.exitCode = 1
}

var built = cp.spawnSync(process.execPath, [path.join(tokensDir, 'build-tokens.js')], {
  cwd: tokensDir,
  encoding: 'utf8'
})
if (built.status !== 0) {
  console.error(built.stdout || built.stderr)
  process.exit(1)
}
var generated = fs.readFileSync(path.join(tokensDir, 'tokens.wxss'), 'utf8')
var shipped = fs.readFileSync(path.join(mp, 'styles', 'tokens.wxss'), 'utf8')
if (generated !== shipped) fail('miniprogram/styles/tokens.wxss 和 tokens.json 生成结果不一致')
var host = generated.replace('page {', '.token-host {').replace('小程序', '组件根，由 tokens.wxss 生成，请勿手改')
var hostFile = fs.readFileSync(path.join(mp, 'styles', 'token-host.wxss'), 'utf8')
if (host !== hostFile) fail('token-host.wxss 不是由 tokens.wxss 生成的')

var lint = cp.spawnSync(process.execPath, [path.join(tokensDir, 'lint-tokens.js'), mp, '--all', '--json'], {
  encoding: 'utf8',
  maxBuffer: 20 * 1024 * 1024
})
var report
try { report = JSON.parse(lint.stdout) } catch (err) {
  console.error(lint.stderr || lint.stdout)
  process.exit(1)
}

function key(row) {
  return row.file + '\t' + row.rule + '\t' + row.decl
}
function tally(rows) {
  var out = {}
  rows.forEach(function (row) { var k = key(row); out[k] = (out[k] || 0) + 1 })
  return out
}
var strictRows = report.results.filter(function (row) {
  return strict.some(function (re) { return re.test(row.file) })
})
if (strictRows.length) {
  strictRows.slice(0, 40).forEach(function (row) {
    console.error(row.file + ':' + row.line + '  [' + row.label + '] ' + row.decl)
  })
  fail('新组件 / 改过的目录有 ' + strictRows.length + ' 处写死的视觉值')
}
var legacy = tally(report.results.filter(function (row) {
  return !strict.some(function (re) { return re.test(row.file) })
}))
var baselinePath = path.join(tokensDir, 'lint-baseline.json')
if (writeBaseline) {
  fs.writeFileSync(baselinePath, JSON.stringify(legacy, null, 1) + '\n')
  console.log('wrote baseline ' + Object.keys(legacy).length)
}
var baseline = JSON.parse(fs.readFileSync(baselinePath, 'utf8'))
Object.keys(legacy).forEach(function (k) {
  if ((baseline[k] || 0) < legacy[k]) {
    fail('旧页面出现基线之外的写死值：' + k + ' × ' + legacy[k])
  }
})
if (!process.exitCode) console.log('token lint ok（旧页面基线 ' + Object.keys(baseline).length + ' 条）')
