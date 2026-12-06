#!/usr/bin/env node
/* 小律飞刀 tokens 检查：wxss 和 wxml 内联 style 里写死的颜色、字号、间距、圆角一律报错。
 * 用法：node lint-tokens.js <miniprogram 目录> [--glob pages] [--json]
 * 允许：0、100%、auto、inherit、none、var(...)、env(...)、wxml 里 {{ }} 动态值。
 * 退出码：有错误时为 1（可直接接 CI）。 */
const fs = require('fs'); const path = require('path');
const args = process.argv.slice(2);
const root = path.resolve(args.find(a => !a.startsWith('--')) || '.');
const onlyPages = !args.includes('--all');
const asJson = args.includes('--json');

const COLOR_PROPS = /^(color|background|background-color|background-image|border|border-(top|right|bottom|left)|border-color|border-(top|right|bottom|left)-color|outline|outline-color|box-shadow|text-shadow|fill|stroke|caret-color)$/;
const SIZE_PROPS = { 'font-size': '字号', 'border-radius': '圆角' };
const SPACE_PROPS = /^(margin|padding)(-(top|right|bottom|left))?$|^(gap|row-gap|column-gap)$/;
const RADIUS_PROPS = /^border(-(top|bottom)-(left|right))?-radius$/;
const COLOR_RE = /#[0-9a-fA-F]{3,8}\b|\b(rgba?|hsla?)\s*\(|\b(white|black|red|blue|green|gray|grey|orange|pink|purple|yellow)\b/;
const LEN_RE = /(^|[^\w.-])(-?\d*\.?\d+)(rpx|px|em|rem|vw|vh|%)?(?![\w-])/g;

function strip(v) {
  // 去掉 var()/env()/动态表达式，再看剩下是否有写死的值
  let s = v.replace(/\{\{[^}]*\}\}/g, ' ');
  let prev;
  do { prev = s; s = s.replace(/\b(var|env|constant)\([^()]*\)/g, ' '); } while (s !== prev);
  return s.replace(/!important/, '');
}
function badLength(v) {
  const s = strip(v); const hits = [];
  let m; LEN_RE.lastIndex = 0;
  while ((m = LEN_RE.exec(s))) {
    const n = parseFloat(m[2]); const unit = m[3] || '';
    if (n === 0) continue;
    if (unit === '%' && n === 100) continue;
    if (!unit) continue; // 无单位数字（如 calc 里的倍数、line-height）不算
    hits.push(m[2] + unit);
  }
  return hits;
}
function check(prop, value) {
  prop = prop.trim().toLowerCase(); const errs = [];
  if (prop.startsWith('--')) return errs; // 变量定义本身
  if (COLOR_PROPS.test(prop) && COLOR_RE.test(strip(value))) errs.push(['color', '颜色']);
  if (prop === 'font-size' && badLength(value).length) errs.push(['font-size', '字号']);
  if (SPACE_PROPS.test(prop) && badLength(value).length) errs.push(['space', '间距']);
  if (RADIUS_PROPS.test(prop) && badLength(value).length) errs.push(['radius', '圆角']);
  return errs;
}
function walk(dir, out) {
  for (const f of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, f.name);
    if (f.isDirectory()) { if (!['node_modules', 'miniprogram_npm'].includes(f.name)) walk(p, out); }
    else if (/\.(wxss|wxml)$/.test(f.name)) out.push(p);
  }
  return out;
}
const scanRoot = onlyPages ? path.join(root, 'pages') : root;
const files = walk(scanRoot, []);
const results = [];
for (const file of files) {
  const text = fs.readFileSync(file, 'utf8'); const rel = path.relative(root, file);
  const lineOf = (idx) => text.slice(0, idx).split('\n').length;
  const decls = [];
  if (file.endsWith('.wxss')) {
    const clean = text.replace(/\/\*[\s\S]*?\*\//g, m => m.replace(/[^\n]/g, ' '));
    const re = /([a-zA-Z-]+)\s*:\s*([^;{}]+);?/g; let m;
    // 只取花括号内的声明
    const blocks = /\{([^{}]*)\}/g; let b;
    while ((b = blocks.exec(clean))) {
      const base = b.index + 1; re.lastIndex = 0;
      while ((m = re.exec(b[1]))) decls.push({ prop: m[1], value: m[2], idx: base + m.index, src: 'wxss' });
    }
  } else {
    const re = /\sstyle\s*=\s*"([^"]*)"/g; let m;
    while ((m = re.exec(text))) {
      const style = m[1];
      for (const part of style.split(';')) {
        const i = part.indexOf(':'); if (i < 0) continue;
        decls.push({ prop: part.slice(0, i), value: part.slice(i + 1), idx: m.index, src: 'wxml 内联' });
      }
    }
  }
  for (const d of decls) for (const [rule, label] of check(d.prop, d.value))
    results.push({ file: rel, line: lineOf(d.idx), rule, label, src: d.src, decl: `${d.prop.trim()}: ${d.value.trim()}` });
}
const by = (k) => results.reduce((a, r) => (a[r[k]] = (a[r[k]] || 0) + 1, a), {});
if (asJson) console.log(JSON.stringify({ total: results.length, byRule: by('label'), bySource: by('src'), byFile: by('file'), results }, null, 1));
else {
  for (const r of results) console.log(`${r.file}:${r.line}  [${r.label}] ${r.decl}`);
  console.log(`\n共 ${results.length} 处错误（扫描 ${files.length} 个文件，范围：${onlyPages ? 'pages/' : '全部'}）`);
  console.log('按类型：', by('label')); console.log('按来源：', by('src'));
}
process.exitCode = results.length ? 1 : 0;
