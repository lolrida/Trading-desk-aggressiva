// Dove si è: una pagina e, se c'è, il dettaglio aperto. Sta nell'indirizzo, così «Indietro» funziona e un collegamento porta al punto giusto.
import { changed, linked } from './desk';

export const TITLES = { oggi: 'Oggi', strategie: 'Strategie', posizioni: 'Investimenti', registro: 'Attività', ricerca: 'Idee provate', avvisi: 'Avvisi', impostazioni: 'Impostazioni' };
export type Page = keyof typeof TITLES;
export type Item = { kind: string; id: string };
export const R = { page: 'oggi' as Page, item: null as Item | null, depth: 0, from: 'oggi' as Page };      // depth: quanti dettagli si sono aperti uno dall'altro. from: l'ultima delle quattro pagine principali

const MAIN = new Set<Page>(['oggi', 'strategie', 'posizioni', 'registro']);
const scroll: Partial<Record<Page, number>> = {};
const hash = (p: Page, i: Item | null) => location.pathname + location.search + (p === 'oggi' && !i ? '' : `#${p}${i ? `/${i.kind}${i.id ? ':' + encodeURIComponent(i.id) : ''}` : ''}`);
function read(): { page: Page; item: Item | null } {
  const [p, ...rest] = location.hash.slice(1).split('/'), s = rest.join('/'), cut = s.indexOf(':'), page = Object.hasOwn(TITLES, p) ? p as Page : 'oggi';
  if (p === 'stop') return { page: R.page, item: { kind: 'stop', id: '' } };
  try { return { page, item: s ? { kind: cut < 0 ? s : s.slice(0, cut), id: cut < 0 ? '' : decodeURIComponent(s.slice(cut + 1)) } : null }; } catch { return { page, item: null }; }      // un indirizzo scritto a mano, male
}
function set(page: Page, item: Item | null, depth: number) {
  const moved = page !== R.page;
  if (moved) scroll[R.page] = scrollY;
  R.page = page; R.item = item; R.depth = item ? depth : 0; if (MAIN.has(page)) R.from = page;
  changed();
  if (moved) requestAnimationFrame(() => scrollTo(0, scroll[page] || 0));
}
export function go(page: Page) {
  if (page === R.page && !R.item) { scrollTo({ top: 0, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }); return; }
  history.pushState({ depth: 0 }, '', hash(page, null)); set(page, null, 0);
}
/** Apre un dettaglio. Dalla pagina prende il posto di quello aperto; da dentro un dettaglio (`inside`) ci si mette sopra, e «Indietro» torna al precedente. */
export function open(kind: string, id = '', inside = false) {
  const item = { kind, id }, depth = !R.item ? 1 : inside ? R.depth + 1 : R.depth;
  if (R.item && !inside) history.replaceState({ depth }, '', hash(R.page, item)); else history.pushState({ depth }, '', hash(R.page, item));
  set(R.page, item, depth);
}
export const back = () => history.back();
let closing: ReturnType<typeof setTimeout> | 0 = 0;
/** Chiude tutto quello che è aperto sopra la pagina. */
export function close() {
  if (!R.item || closing) return;
  const n = history.state?.depth || 0, shut = () => { closing = 0; if (R.item) { history.replaceState({ depth: 0 }, '', hash(R.page, null)); set(R.page, null, 0); } };
  if (!n) { shut(); return; }
  closing = setTimeout(shut, 600);                             // se il browser non risponde, si chiude lo stesso
  history.go(-n);
}
/** Il tocco su una notifica, o un indirizzo con una pagina dentro. */
export function follow(a?: string) {
  if (!a || !linked()) return;
  history.pushState({ depth: 0 }, '', '#' + a); start();
}
export function start() {
  const r = read();
  history.replaceState({ depth: 0 }, '', hash(r.page, r.item)); set(r.page, r.item, 0);
}
addEventListener('popstate', () => { clearTimeout(closing); closing = 0; const r = read(); set(r.page, r.item, history.state?.depth || 0); });
