#!/usr/bin/env node
/* 卡口二截图。需要本机安装微信开发者工具，并把工具路径放在环境变量 WECHAT_DEVTOOLS。
 * 工程目录用 MINIPROGRAM_DIR，不要写进仓库。没有工具时退出码 2，不假装截过图。 */
const fs = require('fs')
const path = require('path')

const root = path.join(__dirname)
const states = JSON.parse(fs.readFileSync(path.join(root, 'states.json'), 'utf8'))
const outDir = process.env.VISUAL_OUT || path.join(root, 'artifacts', 'local', 'shots', 'ip17')
const project = process.env.MINIPROGRAM_DIR
const cli = process.env.WECHAT_DEVTOOLS

function fail(code, message) {
  console.error(message)
  process.exit(code)
}

if (!project || !cli) {
  fail(2, '未设置 MINIPROGRAM_DIR 或 WECHAT_DEVTOOLS，跳过截图。本环境没有微信开发者工具。')
}

let automator
try {
  automator = require('miniprogram-automator')
} catch (err) {
  fail(2, '未安装 miniprogram-automator。在 tools/visual-gate 执行 npm install 后再试。')
}

async function main() {
  fs.mkdirSync(outDir, { recursive: true })
  const mini = await automator.launch({ cliPath: cli, projectPath: project })
  const system = await mini.systemInfo()
  if (system.windowWidth !== 402) {
    await mini.close()
    fail(1, '模拟器宽度不是 402，当前 ' + system.windowWidth)
  }
  for (const state of states) {
    const page = await mini.reLaunch('/' + state.route)
    await page.waitFor(state.settle || 400)
    const file = path.join(outDir, state.frame + '.png')
    await mini.screenshot({ path: file })
    console.log('shot', state.frame)
  }
  await mini.close()
}

main().catch((err) => fail(1, err && err.message ? err.message : String(err)))
