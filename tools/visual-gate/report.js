#!/usr/bin/env node
const fs = require('fs')
const path = require('path')
const file = path.join(__dirname, 'artifacts', 'local', 'diff-report.json')
if (!fs.existsSync(file)) {
  console.error('还没有 diff-report.json。先截图再比对。')
  process.exit(2)
}
const report = JSON.parse(fs.readFileSync(file, 'utf8'))
const lines = ['| 帧 | 页面 | 状态 | 差异占比 | 结论 |', '|---|---|---|---|---|']
const rows = report.frames.slice().sort((a, b) => (a.status === 'passed') - (b.status === 'passed'))
for (const row of rows) {
  const ratio = row.diffRatio == null ? '—' : (row.diffRatio * 100).toFixed(2) + '%'
  lines.push(`| ${row.frame} | ${row.route} | ${row.state} | ${ratio} | ${row.status} |`)
}
lines.push('')
lines.push(`合计 ${report.summary.total}，通过 ${report.summary.passed}，失败 ${report.summary.failed}，缺图 ${report.summary.missing}。`)
const md = path.join(__dirname, 'artifacts', 'local', 'diff-report.md')
fs.writeFileSync(md, lines.join('\n') + '\n')
console.log(lines[lines.length - 1])
