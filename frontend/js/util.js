// Tiny templating helpers. Every interpolated value is HTML-escaped unless it is wrapped by raw()
// or is itself the result of html``. This is what keeps user-written text (reviews, names,
// support messages) from ever executing as markup (XSS).

const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ESC[c]);
export const raw = (s) => ({ __raw: String(s) });

function part(v) {
  if (v === null || v === undefined || v === false) return '';
  if (Array.isArray(v)) return v.map(part).join('');
  if (typeof v === 'object' && '__raw' in v) return v.__raw;
  return esc(v);
}

export function html(strings, ...vals) {
  let out = strings[0];
  vals.forEach((v, i) => { out += part(v) + strings[i + 1]; });
  return raw(out);
}

export function mount(el, tpl) {
  el.innerHTML = tpl.__raw;
}

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const dayFmt = new Intl.DateTimeFormat(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
const timeFmt = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });
export const fmtDay = (iso) => dayFmt.format(new Date(iso));
export const fmtTime = (iso) => timeFmt.format(new Date(iso));
export const fmtDateTime = (iso) => `${fmtDay(iso)}, ${fmtTime(iso)}`;
export const money = (n) => '₹' + Number(n).toLocaleString('en-IN');
export const dayKey = (iso) => new Date(iso).toDateString();

export function posterStyle(hue) {
  return `background: linear-gradient(160deg, hsl(${hue} 70% 38%), hsl(${(hue + 50) % 360} 65% 16%) 70%, #0b0d12);`;
}

export function stars(avg) {
  const full = Math.round(avg);
  return '★'.repeat(full) + '☆'.repeat(5 - full);
}

export function toast(message, kind = 'info', ms = 4500) {
  const box = document.getElementById('toasts');
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = message;
  box.appendChild(el);
  setTimeout(() => el.remove(), ms);
}

export function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  return 'k' + Math.random().toString(36).slice(2) + Date.now().toString(36);
}

export function debounce(fn, ms) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}
