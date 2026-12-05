import { yuan } from '../format.js';
import { pricing } from './pricing.js';

// "实付" cell: beans orders show beans plus their value; cash orders show yuan with cents.
export function paid(o) {
  if (o.channel === 'beans') {
    const fen = pricing.value ? o.beans * pricing.value.bean_price_fen : 0;
    return { main: `${o.beans} 灵石`, sub: fen ? `约 ${yuan(fen, 0)}` : '' };
  }
  return { main: yuan(o.amount_fen), sub: o.kind === 'recharge' && o.beans ? `到账 ${o.beans} 灵石` : '' };
}
