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
  if (id === 'gem' || !id) return '灵石按量';
  const packs = (pricing.value && pricing.value.gem_packages) || [];
  const p = packs.find((x) => x.id === id);
  if (p) return p.title || (p.beans + ' 灵石');
  return id === 'basic' ? '基础套餐' : id === 'luxury' ? '豪华套餐' : '灵石套餐';
}
