export const fen2yuan = (fen) => (Number(fen) || 0) / 100;
export const yuan = (fen, digits = 2) => '¥' + fen2yuan(fen).toFixed(digits);
// 整元不带 .00（¥200）；有角分才保留两位（¥298.50）。
export function yuanTrim(fen) {
  const value = (Number(fen) || 0) / 100;
  return '¥' + (Number.isInteger(value) ? String(value) : value.toFixed(2));
}

export function time(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  const p = (n) => String(n).padStart(2, '0');
  const s = new Date(d.getTime() + (8 * 60 + d.getTimezoneOffset()) * 60000);
  return `${s.getFullYear()}-${p(s.getMonth() + 1)}-${p(s.getDate())} ${p(s.getHours())}:${p(s.getMinutes())}`;
}

export const maskPhone = (p) => (p && p.length >= 7 ? p.slice(0, 3) + '****' + p.slice(-4) : p || '');

// A short, stable number for a user without a nickname. Never shows the raw id.
export const userNo = (id) => (id ? String(id).replace(/-/g, '').slice(0, 6).toUpperCase() : '');

export function userLabel(u) {
  if (!u) return '—';
  const name = u.display_name;
  if (name) return name;
  if (u.phone) return '用户 ' + maskPhone(u.phone);
  return '微信用户 #' + userNo(u.id || u.user_id);
}

// V3202611300718460001F3422D -> V320…F3422D
export const shortNo = (no) => (no && no.length > 14 ? no.slice(0, 4) + '…' + no.slice(-8) : no || '');

export function copy(text, ok) {
  const done = () => ok && ok();
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(done, () => fallback(text, done));
  } else fallback(text, done);
}
function fallback(text, done) {
  const ta = document.createElement('textarea');
  ta.value = text;
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand('copy'); done(); } catch { /* ignore */ }
  ta.remove();
}
