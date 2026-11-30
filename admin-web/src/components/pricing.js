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
export function packageTitle(id) {
  const p = ((pricing.value && pricing.value.packages) || []).find((x) => x.id === id);
  if (!p) return '充值套餐';
  return (p.beans ? p.beans + ' 豆' : p.title || '') + '套餐';
}
