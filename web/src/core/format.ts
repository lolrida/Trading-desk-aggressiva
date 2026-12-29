// Numeri, date e nomi come li scrive chi legge in italiano.
import { S } from './desk';

const fix = (x: number, d = 0) => { const [a, b] = Math.abs(x).toFixed(d).split('.'); return a.replace(/\B(?=(\d{3})+$)/g, '.') + (b ? ',' + b : ''); };
const sign = (x: number, d: number, plus: boolean) => (+Math.abs(x).toFixed(d) === 0 ? '' : x < 0 ? '−' : plus ? '+' : '');
type N = number | null | undefined;
export const usd = (x: N, d = 0, plus = false) => x == null ? '–' : sign(x, d, plus) + '$' + fix(x, d);
export const num = (x: N, d = 0, plus = false) => x == null ? '–' : sign(x, d, plus) + fix(x, d);
export const pct = (x: N, d = 2, plus = false) => x == null ? '–' : sign(x * 100, d, plus) + fix(x * 100, d) + '%';
export const price = (x: number) => { const a = Math.abs(x); return fix(x, a >= 1000 ? 1 : a >= 10 ? 2 : a >= 1 ? 3 : a >= .01 ? 4 : 7); };
export const qty = (x: number) => num(x, Math.abs(x) < 10 ? 4 : 0);
export type Tone = 'good' | 'bad' | 'flat';
export const tone = (x: N, d = 2): Tone => (+Math.abs(x || 0).toFixed(d) === 0 ? 'flat' : x! > 0 ? 'good' : 'bad');
export const cap = (s?: string | null) => s ? s[0].toUpperCase() + s.slice(1) : '';

// ------------------------------------------------------------------ tempo. L'ora giusta è quella del ponte: l'orologio del dispositivo può sbagliare
export const clockwork = { skew: 0 };
export const now = () => Date.now() / 1000 + clockwork.skew;
export const date = (t: number) => new Date(t * 1000);
export const clock = (t: number) => date(t).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' });
export const seconds = (t: number) => date(t).toLocaleTimeString('it-IT');
export const daynum = (t: number) => Math.floor((t - date(t).getTimezoneOffset() * 60) / 86400);
export function day(t: number) {
  const d = daynum(now()) - daynum(t);
  return d === 0 ? 'Oggi' : d === 1 ? 'Ieri' : cap(date(t).toLocaleDateString('it-IT', d < 7 && d > 0 ? { weekday: 'long' } : { day: 'numeric', month: 'long' }));
}
export const moment = (t: number) => (daynum(t) === daynum(now()) ? 'alle ' : day(t).toLowerCase() + ' alle ') + clock(t);
export const stampOf = (t: number) => daynum(t) === daynum(now()) ? clock(t) : `${date(t).toLocaleDateString('it-IT', { day: 'numeric', month: 'short' })}, ${clock(t)}`;
export function span(s: number) {
  const m = Math.max(1, Math.round(s / 60)), o = Math.floor(m / 60), g = Math.floor(o / 24);
  return m < 60 ? `${m} min` : o < 24 ? `${o} h` + (m % 60 ? ` ${m % 60} min` : '') : `${g} giorn${g === 1 ? 'o' : 'i'}` + (o % 24 ? ` ${o % 24} h` : '');
}
export const many = (n: number, one: string, more: string) => `${num(n)} ${n === 1 ? one : more}`;

// ------------------------------------------------------------------ mercati
/** `xyz:NVDA-USD-PERP.HYPERLIQUID` è Nvidia, sigla NVDA. Di un mercato di previsione restano la domanda e il lato. */
export function market(iid: string): Market {
  const cut = iid.lastIndexOf('.'), s = cut < 0 ? iid : iid.slice(0, cut), at = iid.slice(cut + 1);
  if (at !== 'POLYMARKET') {
    const [, dex, t] = s.split('-USD-PERP')[0].match(/^(.*:)?(.*)$/s)!, known = S.D.nomi?.markets || {}, k = (dex || at === 'ALPACA' ? ':' : '') + t, m = Object.hasOwn(known, k) ? known[k] : null;
    if (!m) return { name: t, full: t, coin: s.split('-USD-PERP')[0] };
    const [name, tick, sort, page] = m;
    return { name, full: tick && tick !== name ? `${name} (${tick})` : name, sort, page, coin: s.split('-USD-PERP')[0] };
  }
  const [, q, side] = s.match(/^(.*?)(?::(YES|NO))?$/s)!, name = cap(q.replaceAll('-', ' '));
  return { name, full: name, side: side === 'YES' ? 'Sì' : side === 'NO' ? 'No' : null, long: true, coin: q };
}
export type Market = { name: string; /** Nome e sigla: quello che si scrive in una ricerca */ full: string; side?: string | null; long?: boolean; /** Solo se il nome è verificato */ sort?: string; page?: string; /** Come lo chiama la borsa */ coin: string };
export const label = (iid: string) => { const m = market(iid); return m.full + (m.side ? ` (${m.side.toLowerCase()})` : ''); };
/** Dove se ne legge di più. I nomi dei mercati li scrivono gli altri: ne esce un indirizzo solo se hanno la forma giusta. */
export function where(iid: string, m = market(iid)): [string, string] | null {
  if (m.long) return /^[a-z0-9-]+$/i.test(m.coin) ? ['Polymarket', `https://polymarket.com/market/${m.coin}`] : null;
  if (m.page) return m.sort === 'crypto' ? ['CoinGecko', `https://www.coingecko.com/it/coins/${encodeURIComponent(m.page)}`] : ['Yahoo Finance', `https://finance.yahoo.com/quote/${encodeURIComponent(m.page)}`];
  return iid.endsWith('.HYPERLIQUID') && /^[a-z0-9:]+$/i.test(m.coin) ? ['Hyperliquid', `https://app.hyperliquid.xyz/trade/${m.coin}`] : null;
}
