// Field definitions and human-readable diffs for the pricing config (3.9).
import { RECHARGE_CHANNELS, optionLabel } from '../dict.js';

const money = (fen) => (Number(fen) / 100).toFixed(2).replace(/\.00$/, '') + ' 元';
export const FIELDS = {
  gem_fen: { label: '灵石单价', text: (v) => money(v) + ' / 个' },
  gem_max_qty: { label: '单次最多买', text: (v) => v + ' 个' },
  gem_xpay_product_id: { label: '灵石虚拟支付道具编号', text: (v) => v || '未填写' },
  unlock_beans: { label: '解锁', text: (v) => v + ' 灵石 / 节目' },
  source_unit_fen: { label: '查看来源 · 单条', text: (v) => money(v) + ' / 条' },
  source_bulk_fen: { label: '查看来源 · 同平台多条', text: (v) => money(v) + ' / 条' },
  source_bulk_min: { label: '同平台多条起点', text: (v) => v + ' 条' },
  evidence_default_tier: { label: '取证默认档位', text: (v) => v },
  evidence_fail_fee_fen: { label: '取证失败扣款', text: (v) => money(v) },
  recharge_channel: { label: '购买方式（未识别系统时）', text: (v) => optionLabel(RECHARGE_CHANNELS, v) },
  recharge_channel_ios: { label: '购买方式 · 苹果手机', text: (v) => optionLabel(RECHARGE_CHANNELS, v) },
  recharge_channel_android: { label: '购买方式 · 安卓手机', text: (v) => optionLabel(RECHARGE_CHANNELS, v) },
  member_remind_days: { label: '会员到期提醒', text: (v) => '到期前 ' + v + ' 天' },
};

const tierText = (t) =>
  t
    ? `${t.title}：${money(t.amount_fen)}，${t.days} 天，查看 ${t.view_quota} / 下载 ${t.download_quota}，${t.on_sale === false ? '下架' : '在售'}${t.xpay_product_id ? '' : '，未填道具编号'}`
    : '无';
const evText = (t) => (t ? `${t.title}：${money(t.amount_fen)}，${t.hours} 小时` : '无');

function listDiff(out, label, a = [], b = [], text) {
  const ids = [...new Set([...a.map((x) => x.id), ...b.map((x) => x.id)])];
  ids.forEach((id) => {
    const x = a.find((t) => t.id === id), y = b.find((t) => t.id === id);
    const sx = text(x), sy = y ? text(y) : '删除';
    if (sx !== sy) out.push({ label: `${label} ${id}`, before: sx, after: x ? sy : '新增：' + sy });
  });
}

// Diff two full pricing values into [{label, before, after}].
export function diff(before, after) {
  const out = [];
  Object.entries(FIELDS).forEach(([k, f]) => {
    if (JSON.stringify(before[k]) !== JSON.stringify(after[k])) out.push({ label: f.label, before: f.text(before[k]), after: f.text(after[k]) });
  });
  listDiff(out, '会员档位', before.member_tiers, after.member_tiers, tierText);
  listDiff(out, '取证档位', before.evidence_tiers, after.evidence_tiers, evText);
  return out;
}
