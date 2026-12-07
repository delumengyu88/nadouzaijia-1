import { yuan } from '../format.js';
import { pricing } from './pricing.js';

// "实付" cell: beans orders show beans plus their value; cash orders show yuan with cents.
export function paid(o) {
  if (o.channel === 'beans') {
    const unit = pricing.value ? pricing.value.gem_fen || 9900 : 9900;
    const fen = o.beans * unit;
    return { main: `${o.beans} 灵石`, sub: fen ? `约 ${yuan(fen)}` : '' };
  }
  return { main: yuan(o.amount_fen), sub: o.kind === 'recharge' && o.beans ? `到账 ${o.beans} 灵石` : '' };
}
