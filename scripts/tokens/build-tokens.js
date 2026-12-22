#!/usr/bin/env node
// 由 tokens.json 生成 tokens.wxss（rpx）和 tokens.css（px，给效果图渲染用）
// 用法：node build-tokens.js
const fs = require('fs'); const path = require('path');
const src = JSON.parse(fs.readFileSync(path.join(__dirname, 'tokens.json'), 'utf8'));
const flat = []; // [path, token]
(function walk(node, p) {
  for (const [k, v] of Object.entries(node)) {
    if (k.startsWith('$')) continue;
    if (v && typeof v === 'object' && 'value' in v) flat.push([[...p, k].join('/'), v]);
    else if (v && typeof v === 'object') walk(v, [...p, k]);
  }
})(src, []);
const cssName = (p) => '--' + p.replace(/\//g, '-');
const UNITLESS = /^font\/(line-height|weight)\//;
function render(p, t, unit) {
  const v = t.value;
  if (p.startsWith('shadow/')) return v.map(s => {
    const spread = s.spread ? ` ${s.spread}${unit}` : '';
    return `${s.x}${s.x ? unit : ''} ${s.y}${s.y ? unit : ''} ${s.blur}${s.blur ? unit : ''}${spread} ${s.color}`;
  }).join(', ');
  if (typeof v === 'number') return UNITLESS.test(p) ? String(v) : v + unit;
  return String(v).replace(/\{([^}]+)\}/g, (_, ref) => `var(${cssName(ref)})`);
}
function out(selector, unit, header) {
  let s = `/* ${header}\n * 由 build-tokens.js 从 tokens.json 生成，请勿手改。${src.$meta.date} v${src.$meta.version} */\n${selector} {\n`;
  let group = '';
  for (const [p, t] of flat) {
    const g = p.split('/')[0];
    if (g !== group) { s += `\n  /* ${g} */\n`; group = g; }
    s += `  ${cssName(p)}: ${render(p, t, unit)}; /* ${t.desc} */\n`;
  }
  s += `\n  --font-family-base: "PingFang SC", "Noto Sans CJK SC", "Source Han Sans SC", system-ui, sans-serif;\n  --font-family-number: "DIN Alternate", "Roboto", var(--font-family-base);\n}\n`;
  return s;
}
fs.writeFileSync(path.join(__dirname, 'tokens.wxss'), out('page', 'rpx', '小律飞刀设计变量（小程序）'));
fs.writeFileSync(path.join(__dirname, 'tokens.css'), out(':root', 'px', '小律飞刀设计变量（效果图渲染用，1px = 1rpx）'));
fs.writeFileSync(path.join(__dirname, 'tokens.flat.json'), JSON.stringify(flat.map(([p, t]) => ({ name: p, css: cssName(p), value: t.value, desc: t.desc })), null, 1));
console.log(`生成 ${flat.length} 个变量 → tokens.wxss / tokens.css / tokens.flat.json`);
