// Letture ricavate dai dati del desk: nomi, colori, serie nel tempo, decisioni raccontate, cosa è cambiato. Qui non si disegna niente.
import { S, type Entry, type Names, type Position, type Strategy } from './desk';
import { cap, daynum, label, many, moment, pct, usd } from './format';
import { LS } from './memory';
import { HEAD, because, planned, reword, spent } from './plain';

const NONE: Names = { strategies: {}, stages: {}, kinds: {}, agents: {}, verdicts: {}, factory: [], topics: {}, services: {}, limits: {} };
export const N = () => S.D.nomi || NONE;
export const strat = (s?: string) => N().strategies[s || ''] || cap(s || 'desk');
export const stage = (s?: string) => N().stages[s || ''] || cap((s || '').toLowerCase());
/** Il colore segue la strategia, mai la classifica: l'ordine è quello di names.py. */
export const hue = (s: string) => { const i = Object.keys(N().strategies).indexOf(s); return i < 0 ? 'var(--ink3)' : `var(--s${i % 8 + 1})`; };
export const venue = (n?: string) => ({ desk: 'Hyperliquid', hl: 'Hyperliquid', poly: 'Polymarket' } as Record<string, string>)[n || ''] || cap(n);
export const paper = () => (S.D.ora?.nodes || []).every(n => n.mode === 'paper');      // lo dice il desk: se un giorno non fosse più vero, qui si deve vedere

// ------------------------------------------------------------------ serie nel tempo
export const RANGES = [['1', '1 h'], ['6', '6 h'], ['24', '24 h'], ['168', '7 giorni']] as const;
export const AGO: Record<string, string> = { 1: 'un\'ora fa', 6: 'sei ore fa', 24: 'ieri a quest\'ora', 168: 'una settimana fa' };
export const LAST: Record<string, string> = { 1: 'Ultima ora', 6: 'Ultime 6 ore', 24: 'Ultime 24 ore', 168: 'Ultimi 7 giorni' };
export type Series = { t: number[]; e: number[]; s: Record<string, (number | null)[]> };
/** I punti di un intervallo, con in coda il valore di adesso. */
export function series(r: string): Series | null {
  const g = S.D.grafico?.[r], o = S.D.ora;
  if (!g) return null;
  const t = g.t.map(x => x + g.t0), e = [...g.e], s = Object.fromEntries(Object.entries(g.s).map(([k, v]) => [k, [...v]]));
  if (o && o.ts > t.at(-1)! + 1) {
    t.push(o.ts); e.push(o.equity);
    for (const k in s) { const p = o.strategies.find(x => x.name === k)?.pnl; s[k].push(p == null ? s[k].at(-1)! : p + (k === 'poly_lp' ? o.rewards?.accrued_ok || 0 : 0)); }
  }
  return { t, e, s };
}
/** Da quando si conta. Se il desk era spento i dati cominciano più tardi, e va detto. */
export const since = (g: Series | null, r: string) => g && g.t.at(-1)! - g.t[0] < +r * 3600 * .8 ? moment(g.t[0]).replace(/^alle /, 'le ') : AGO[r];
/** Quanto ha fatto una strategia nell'intervallo, e la sua curva. */
export function lately(name: string, r = '24'): { v: (number | null)[]; gain: number } | null {
  const v = series(r)?.s[name];
  return v && v.length > 2 ? { v, gain: (v.at(-1) ?? 0) - (v.find(x => x != null) ?? 0) } : null;
}
/** Quello che è costato lavorare, in punti base sullo scambiato. */
export const netbps = (s: Strategy) => s.net_bps == null ? null : s.net_bps;

// ------------------------------------------------------------------ posizioni
export const pid = (p: Position) => `${p.strategy}|${p.instrument}|${p.node}`;
export function totals(ps: Position[]) {
  const long = ps.reduce((a, p) => a + Math.max(0, p.notional), 0), short = ps.reduce((a, p) => a - Math.min(0, p.notional), 0);
  return { long, short, net: long - short, gross: long + short, open: ps.reduce((a, p) => a + p.unreal, 0) };
}

// ------------------------------------------------------------------ decisioni
export type Decision = Entry & { id: string; from: number; n: number; /** Le voci raccolte in questa riga */ parts?: Entry[] };
export const GROUPS = [['', 'Principali'], ['operazioni', 'Acquisti e vendite'], ['rischio', 'Protezioni'], ['segnali', 'Previsioni'], ['altro', 'Altro']] as const;
/** Una strategia ha guardato e resta ferma. Succede ogni dieci minuti, e non cambia niente. */
export const idle = (e: Entry) => e.kind === 'signal' && /: 0 posizioni$/.test(e.reason || '');
/** Quello che fa notizia: acquisti, vendite, protezioni e previsioni nuove. Il resto si vede solo scegliendo «Altro». */
const group = (e: Entry) => idle(e) ? 'altro' : e.kind === 'signal' ? 'segnali' : ['operazioni', 'rischio', 'segnali'].includes(e.g) ? e.g : 'altro';
export const told = (e: Entry) => group(e) !== 'altro';
export const inside = (e: Entry, g: string) => g ? group(e) === g : told(e);
/** Lo strumento di una decisione: quelli di Polymarket a volte arrivano senza il nome del mercato in coda. */
export const what = (e: Entry) => !e.instrument || e.instrument === '?' ? '' : e.node === 'poly' && !e.instrument.endsWith('.POLYMARKET') ? e.instrument + '.POLYMARKET' : e.instrument;
const place = (e: Entry) => what(e) && label(what(e));
/** Una frase del desk con i numeri scritti all'italiana e senza ciò che sa di macchina: il nome interno della strategia in testa, i codici. */
export function plain(t?: string): string {
  const s = (t || '').replace(/^([a-z_]+): /, (m, k) => N().strategies[k] ? '' : m), few = /^NOTIONAL_BELOW_MINIMUM: min=([\d.]+) \w+, notional=([\d.]+)/.exec(s);
  if (few) return `Sotto il minimo del mercato: ${usd(+few[2], 2)} su ${usd(+few[1])}`;
  return cap(reword(s).replace(/\$\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+/g, m => m.replace(/[.,]/g, c => c === ',' ? '.' : ',')).replace(/(\d) bps\b/g, '$1 pb').replace(/\$-/g, '−$').replace(/(^|[\s(])-(?=\d)/g, '$1−'));
}
/** Dentro una frase, dopo i due punti. Una sigla resta com'è. */
export const low = (s: string) => /^\p{Lu}[\p{Ll}\s]/u.test(s) ? s[0].toLowerCase() + s.slice(1) : s;
/** Il registro, dal più recente. Un ordine riempito a pezzi è una riga sola, con quantità e commissioni sommate e il prezzo medio; anche il funding di un'ora, che tocca ogni posizione, è una riga sola, e così un blocco che si ripete uguale. */
export function journal(keep: (e: Entry) => boolean = () => true): Decision[] {
  const out: Decision[] = [];
  for (const e of S.D.registro || []) {
    if (!keep(e)) continue;
    const id = `${e.ts}|${e.kind}|${e.instrument || ''}|${e.side || ''}`, g = out.at(-1);
    if (e.kind === 'fill' && g?.kind === 'fill' && g.instrument === e.instrument && g.side === e.side && g.strategy === e.strategy && g.from - e.ts < 120) {
      Object.assign(g, { id, from: e.ts, n: g.n + 1, px: (g.px! * g.qty! + e.px! * e.qty!) / (g.qty! + e.qty! || 1), qty: g.qty! + e.qty!, fee: (g.fee || 0) + (e.fee || 0) });      // la riga prende il nome dal pezzo più vecchio: non cambia quando ne arrivano altri
    } else if (e.kind === 'funding' && e.instrument && g?.kind === 'funding' && g.parts && g.node === e.node && g.strategy === e.strategy && g.from - e.ts < 120) {
      g.parts.push(e); Object.assign(g, { id: `${e.ts}|funding|${e.strategy || ''}`, from: e.ts, n: g.n + 1, net: g.net! - (e.paid || 0) });
    } else if (e.g === 'rischio' && e.kind !== 'KILL' && g && g.kind === e.kind && g.instrument === e.instrument && g.strategy === e.strategy && because(g.reason) === because(e.reason) && because(e.reason) && g.from - e.ts < 600) {
      Object.assign(g, { id, from: e.ts, n: g.n + 1 });
    } else out.push({ ...e, id, from: e.ts, n: 1, ...(e.kind === 'funding' && e.instrument ? { parts: [e], net: -(e.paid || 0) } : null) });
  }
  return out;
}
export const who = (e: Entry) => e.strategy && e.strategy !== '?' ? strat(e.strategy) : '';
/** Titolo, spiegazione e, se c'è, guadagno di una decisione, con parole di tutti i giorni. */
export function telling(e: Decision): { title: string; why: string; net?: number } {
  const where = place(e), s = who(e), why = because(e.reason);
  if (e.kind === 'fill' && e.px) return { title: `${e.side! > 0 ? 'Comprato' : 'Venduto'} ${where}`, why: spent(e) };
  if (e.kind === 'order' && e.px) return { title: `${e.side! > 0 ? 'Vuole comprare' : 'Vuole vendere'} ${where}`, why: why ?? plain(e.reason) };
  if (e.kind === 'funding') return { title: e.net == null ? 'Interessi' : e.net < 0 ? 'Interessi pagati' : 'Interessi ricevuti', why: e.n > 1 ? `Su ${many(e.n, 'investimento', 'investimenti')}` : where, net: e.net };
  if (e.kind === 'episode') return { title: `Chiuso ${where}`, why: e.bps == null ? '' : `${e.bps < 0 ? 'Perso' : 'Guadagnato'} ${pct(Math.abs(e.bps) / 1e4)} di quanto investito`, net: e.net };
  if (e.kind === 'allocator') return { title: `${s}: ${stage(e.new).toLowerCase() || 'cambia'}`, why: why ?? plain(e.reason) };
  if (e.kind === 'KILL') return { title: 'Blocco totale', why: plain(e.reason) };
  if (e.kind === 'alpha_start') return { title: `${s}: pronta`, why: '' };
  const w = e.kind === 'signal' && /: (\d+) posizioni$/.exec(e.reason || '');
  if (w) return { title: `${s}: nuova previsione`, why: planned(+w[1]) };
  const head = HEAD[e.kind] || cap(N().kinds[e.kind] || e.kind.replaceAll('_', ' '));
  return { title: where ? `${head}: ${where}` : head, why: (why ?? plain(e.reason)) + (e.n > 1 ? ` (${e.n} volte)` : '') };
}

// ------------------------------------------------------------------ avvisi
export type Note = { t: number; bad: '' | 'warn' | 'crit'; title: string; lines: string[]; times: number };
/** Gli avvisi, dal più recente. Lo stesso, più volte in un giorno, si legge una volta: di quelli che contano non importa nemmeno se cambia una cifra. */
export function notes(): Note[] {
  const out: Note[] = [], said = new Map<string, Note>();
  for (const [t, lv, text] of S.D.avvisi || []) {
    const k = `${daynum(t)}${lv}${lv === 'INFO' ? text : text.replace(/[\d.,]+/g, '#')}`, same = said.get(k);
    if (same) { same.times++; continue; }
    const [first, ...lines] = text.split('\n'), [, id, rest] = /^([a-z_]+): (.*)$/.exec(first) || [], all = id && N().strategies[id] ? `${strat(id)}: ${low(because(rest) || plain(rest))}` : cap(first), cut = /^(.{3,60}: \d+ operazion[ei])\. (.*)$/.exec(all);
    const n: Note = { t, bad: lv === 'INFO' ? '' : lv === 'ATTENZIONE' ? 'warn' : 'crit', title: cut ? cut[1] : all, lines: cut ? [cut[2], ...lines] : lines, times: 1 };
    out.push(n); said.set(k, n);
  }
  return out;
}
export const unread = () => notes().filter(n => n.bad && n.t > (LS.get('read') || 0)).length;
