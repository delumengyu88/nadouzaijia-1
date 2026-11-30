// Field definitions and human-readable diffs for the pricing config.
import { EVIDENCE_CHANNELS, RECHARGE_CHANNELS, SOURCE_MODE, UNLOCK_SCOPE, optionLabel } from '../dict.js';

const money = (fen) => (Number(fen) / 100).toFixed(2).replace(/\.00$/, '') + ' 元';
export const FIELDS = {
  bean_price_fen: { label: '豆单价', text: (v) => money(v) + ' / 豆' },
  unlock_beans: { label: '解锁', text: (v) => v + ' 豆 / 节目' },
  source_beans: { label: '获取来源', text: (v) => v + ' 豆 / 条' },
  source_discount_rate: { label: '同平台多节目折扣', text: (v) => (v >= 1 ? '不打折' : Math.round(v * 100) / 10 + ' 折') },
  source_discount_min_programs: { label: '折扣起点', text: (v) => v + ' 个节目' },
  evidence_price_beans: { label: '委托取证（扣豆）', text: (v) => v + ' 豆 / 条' },
  evidence_fen: { label: '委托取证（微信支付）', text: (v) => money(v) + ' / 条' },
  recharge_channel: { label: '充值方式（未识别系统时）', text: (v) => optionLabel(RECHARGE_CHANNELS, v) },
  recharge_channel_ios: { label: '充值方式 · 苹果手机', text: (v) => optionLabel(RECHARGE_CHANNELS, v) },
  recharge_channel_android: { label: '充值方式 · 安卓手机', text: (v) => optionLabel(RECHARGE_CHANNELS, v) },
  evidence_channel: { label: '取证付款方式（未识别系统时）', text: (v) => optionLabel(EVIDENCE_CHANNELS, v) },
  evidence_channel_ios: { label: '取证付款方式 · 苹果手机', text: (v) => optionLabel(EVIDENCE_CHANNELS, v) },
  evidence_channel_android: { label: '取证付款方式 · 安卓手机', text: (v) => optionLabel(EVIDENCE_CHANNELS, v) },
  evidence_auto_refund: { label: '取证超时自动退款', text: (v) => (v ? '开启' : '关闭') },
  evidence_xpay_product_id: { label: '取证虚拟支付道具编号', text: (v) => v || '未填写' },
  unlock_scope: { label: '解锁有效范围', text: (v) => optionLabel(UNLOCK_SCOPE, v) },
  source_mode: { label: '获取来源计价', text: (v) => optionLabel(SOURCE_MODE, v) },
};

export const TIER = 'ABCDEFGH';
export const zheOf = (p, beanFen) => {
  const list = (Number(p.beans) || 0) * (Number(beanFen) || 0);
  // One decimal is enough to read; the stored amount_fen is never derived from this.
  return list ? Math.round((Number(p.amount_fen) / list) * 100) / 10 : 10;
};
export const zheText = (z) => (z === 10 ? '原价' : z > 10 ? '高于原价' : z + ' 折');
const pkgText = (p, beanFen) => `${p.title && p.title !== p.beans + ' 豆' ? '「' + p.title + '」' : ''}${p.beans} 豆，${money(p.amount_fen)}（${zheText(zheOf(p, beanFen))}）${p.xpay_product_id ? '' : '，未填道具编号'}`;

// Diff two full pricing values into [{label, before, after}].
export function diff(before, after) {
  const out = [];
  Object.entries(FIELDS).forEach(([k, f]) => {
    if (JSON.stringify(before[k]) !== JSON.stringify(after[k])) out.push({ label: f.label, before: f.text(before[k]), after: f.text(after[k]) });
  });
  const a = before.packages || [], b = after.packages || [];
  const n = Math.max(a.length, b.length);
  for (let i = 0; i < n; i++) {
    const x = a[i], y = b[i];
    const sx = x ? pkgText(x, before.bean_price_fen) : '无', sy = y ? pkgText(y, after.bean_price_fen) : '删除';
    if (sx !== sy) out.push({ label: `充值套餐 ${TIER[i] || i + 1} 档`, before: sx, after: x ? sy : '新增：' + sy });
  }
  return out;
}
