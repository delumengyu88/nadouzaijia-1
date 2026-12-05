import { reactive } from 'vue';
import { call } from '../api.js';

// Shared read of the pricing config (staff can read it; only admins can save).
export const pricing = reactive({ value: null, history: [] });
export async function loadPricing(force) {
  if (pricing.value && !force) return pricing.value;
  const r = await call('/config/pricing');
  pricing.value = r.value;
  pricing.history = r.history || [];
  return r.value;
}
export function packageTitle(id, order) {
  const item = (order && order.items && order.items[0]) || {};
  if (id === 'member') return (item.title || '会员') + (item.days ? ` · ${item.days} 天` : '');
  if (id === 'gem') return `灵石 × ${item.qty || (order && order.beans) || 1}`;
  const p = ((pricing.value && pricing.value.packages) || []).find((x) => x.id === id);
  if (!p) return '充值套餐';
  return (p.beans ? p.beans + ' 灵石' : p.title || '') + '套餐';
}
