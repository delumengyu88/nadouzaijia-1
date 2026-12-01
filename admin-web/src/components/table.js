// 后台表格列规范（所有列表页共用）。
// 1. 每一列都给「基准宽」：表格比基准总宽更宽时，多出的空间按比例分给各列，不会全堆在某一列后面；
//    比基准总宽更窄时（1024 等窄屏）表格横向滚动，列不被挤压。
// 2. 长文本列（节目、平台、昵称、说明）用 <cell-text> 单行省略，悬停看全文。
// 3. 金额、数量右对齐；时间不折行（一行「日期 时间」或两行「日期 / 时间」）；状态、标签不折行。
// 4. 操作列固定在右侧，宽度按按钮文字算出，按钮不被截断。
// 只管样式和宽度，不改任何业务逻辑。

const CELL_PAD = 24; // 单元格左右内边距合计（theme.css 统一为 12px + 12px）
const FONT = { small: 12, medium: 14 }; // 小号 / 中号按钮字号
const BTN_PAD = { small: 16, medium: 32 }; // 按钮左右内边距合计（含边框）
const ICON = 20; // 图标加图标与文字间距
const GAP = 4; // 按钮之间的间距

// 一个按钮的宽度：文字 + 内边距 + 图标（可选）。'更多▾' 写成 { text: '更多', icon: true }。
function btnWidth(b, size) {
  const t = typeof b === 'string' ? { text: b } : b;
  if (t.square) return 24;
  return [...t.text].reduce((w, ch) => w + (/[\x00-\xff]/.test(ch) ? FONT[size] * 0.6 : FONT[size]), 0) + BTN_PAD[size] + (t.icon ? ICON : 0);
}
// 操作列宽：每一种可能出现的按钮组合取最宽的那一组。groups: [['上传交付物', MORE], ['详情']]
export function opsWidth(groups, size = 'small') {
  const w = Math.max(...groups.map((g) => g.reduce((s, b) => s + btnWidth(b, size), 0) + GAP * (g.length - 1)));
  return Math.ceil((w + CELL_PAD + 6) / 4) * 4;
}
export const MORE = { text: '更多', icon: true };

// 基准宽（px）
export const W = {
  orderNo: 152, // V320…0106FBB3 + 复制按钮
  user: 160,
  text: 200,
  money: 108,
  num: 88,
  time: 148, // 2026-11-30 22:55 一行
  time2: 100, // 2026-11-30 / 22:55 两行
  status: 100,
  tag: 88,
};

const col = (colKey, title, width, extra = {}) => ({ colKey, title, width, ...extra, className: ['col-' + (extra.kind || 'base'), extra.className].filter(Boolean).join(' ') });

export const C = {
  orderNo: (title = '订单号', o = {}) => col('order_no', title, W.orderNo, { kind: 'nowrap', ...o }),
  // 长文本：自己用 <cell-text> 渲染的列（可多行，每行单行省略）
  text: (colKey, title, width = W.text, o = {}) => col(colKey, title, width, { kind: 'text', ...o }),
  // 长文本：没有自定义插槽的列，交给 TDesign 省略并悬停提示
  plain: (colKey, title, width = W.text, o = {}) => col(colKey, title, width, { kind: 'text', ellipsis: true, ...o }),
  money: (colKey, title, o = {}) => col(colKey, title, W.money, { kind: 'nowrap', align: 'right', ...o }),
  num: (colKey, title, o = {}) => col(colKey, title, W.num, { kind: 'nowrap', align: 'right', ...o }),
  time: (colKey, title, o = {}) => col(colKey, title, W.time, { kind: 'nowrap', ...o }),
  time2: (colKey, title, o = {}) => col(colKey, title, W.time2, { kind: 'nowrap', ...o }),
  status: (colKey, title = '状态', width = W.status, o = {}) => col(colKey, title, width, { kind: 'status', ...o }),
  tag: (colKey, title, width = W.tag, o = {}) => col(colKey, title, width, { kind: 'nowrap', ...o }),
  // 需要看全的内容（改前改后对比等）：自动换行，不省略
  wrap: (colKey, title, width, o = {}) => col(colKey, title, width, { kind: 'wrap', ...o }),
  fixed: (colKey, title, width, o = {}) => col(colKey, title, width, { kind: 'nowrap', ...o }),
  ops: (title, groups, o = {}) => col('op', title, opsWidth(groups, o.size), { kind: 'ops', fixed: 'right', ...o }),
};

// 窄屏时让某一列（如订单的「实付」）在不横向滚动时也完整可见，不被右侧固定列压住。
// 只在表格放不下、要横向滚动时生效：按需把 shrink 里的长文本列收窄（不低于给定最小宽），
// 收窄量 = 「从第一列到 key 列的宽度 + 右侧固定列宽 + 固定列阴影留白」超出表格可视宽的部分。
// 表格放得下时（1280、1440 等）原样返回，列宽不变。
export const FIXED_SHADOW = 16;
export function keepVisible(cols, boxWidth, key, shrink) {
  if (!boxWidth) return cols;
  const total = cols.reduce((s, c) => s + c.width, 0);
  if (total <= boxWidth) return cols;
  const idx = cols.findIndex((c) => c.colKey === key);
  if (idx < 0) return cols;
  const fixedRight = cols.filter((c) => c.fixed === 'right').reduce((s, c) => s + c.width, 0);
  const need = cols.slice(0, idx + 1).reduce((s, c) => s + c.width, 0) + fixedRight + FIXED_SHADOW - boxWidth;
  if (need <= 0) return cols;
  const slack = cols.map((c) => (shrink[c.colKey] ? Math.max(0, c.width - shrink[c.colKey]) : 0));
  const room = slack.reduce((s, x) => s + x, 0);
  if (!room) return cols;
  const cut = Math.min(need, room);
  let left = cut;
  const out = cols.map((c, i) => {
    if (!slack[i]) return c;
    const d = Math.min(slack[i], Math.ceil((cut * slack[i]) / room), left);
    left -= d;
    return { ...c, width: c.width - d };
  });
  return out;
}
