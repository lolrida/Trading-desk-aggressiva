// Le righe che si ripetono in più pagine: una posizione, una decisione, una strategia, un limite.
import { S, type Position, type Strategy } from '../core/desk';
import { cap, clock, day, daynum, market, num, pct, usd } from '../core/format';
import { ABOUT, GUARDS, calm } from '../core/plain';
import { N, journal, pid, stage, strat, low, telling, told, who, type Decision } from '../core/read';
import type { ReactNode } from 'react';
import type { IconName } from './icons';
import { List, Mark, Meter, Money, Row, Section, Swatch, useOpen } from './kit';

/** Su cosa punta: che il prezzo salga o che scenda; nelle scommesse, che la risposta sia sì o no. */
export const side = (p: Position) => { const s = market(p.instrument).side; return s ? `Punta sul ${s.toLowerCase()}` : p.qty > 0 ? 'Punta al rialzo' : 'Punta al ribasso'; };
export function Holding({ p, on, own }: { p: Position; on?: boolean; /** Dentro la sua strategia il nome non serve */ own?: boolean }) {
  const open = useOpen(), m = market(p.instrument);
  return <Row title={m.name} wrap={m.long} sub={own ? side(p) : `${side(p)}, ${strat(p.strategy)}`} value={<Money x={p.unreal} />} note={`su ${usd(Math.abs(p.notional))}`} go={() => open('posizione', pid(p))} on={on} />;
}

const LOOK: Record<string, IconName> = { operazioni: 'swap', quotazioni: 'quote', routine: 'quote', rischio: 'shield', segnali: 'wave', mercati: 'globe', sistema: 'cog' };
export const LOUD = new Set(['KILL', 'error', 'strategy_stop']);
export function look(e: Decision) {
  const icon: IconName = e.kind === 'allocator' ? 'size' : (e.kind === 'fill' || e.kind === 'order') && e.side ? (e.side > 0 ? 'buy' : 'sell') : LOOK[e.g] || 'cog';
  return <Mark icon={icon} tone={LOUD.has(e.kind) ? 'crit' : e.g === 'rischio' ? 'warn' : ''} />;
}
export function Choice({ e, on }: { e: Decision; on?: boolean }) {
  const open = useOpen(), x = telling(e), s = who(e), sub = x.why && s && !x.title.startsWith(s) ? `${s}: ${low(x.why)}` : x.why || s;
  return <Row mark={look(e)} title={x.title} sub={sub} wrap value={x.net != null ? <Money x={x.net} /> : null} note={clock(e.ts)} go={() => open('decisione', e.id)} on={on} />;
}
/** Un elenco diviso per giorni. */
export function Days<T>({ rows, at, children }: { rows: T[]; at: (x: T) => number; children: (x: T) => ReactNode }) {
  const out: { d: number; t: number; rows: T[] }[] = [];
  for (const x of rows) { const d = daynum(at(x)); if (out.at(-1)?.d !== d) out.push({ d, t: at(x), rows: [] }); out.at(-1)!.rows.push(x); }
  return <>{out.map(g => <Section key={g.d} title={day(g.t)}><List>{g.rows.map(children)}</List></Section>)}</>;
}
/** Gli acquisti e le vendite più recenti. Un ordine già eseguito non si racconta due volte. */
export function latest(n: number) {
  const said = new Set<string>(), out: Decision[] = [];
  for (const e of journal(e => e.g === 'operazioni' && told(e))) {
    const what = `${e.strategy}|${e.instrument || ''}`, k = e.kind === 'fill' || e.kind === 'episode' ? e.id : `${e.kind}|${what}`;
    if (said.has(k) || e.kind === 'order' && said.has(`${what}|${e.side}`)) continue;
    said.add(k); if (e.kind === 'fill') said.add(`${what}|${e.side}`);
    if (out.push(e) >= n) break;
  }
  return out;
}

export const state = (s: Strategy) => s.disabled ? 'Ferma fino a domani' : stage(s.stage);
export function Runner({ s, on }: { s: Strategy; on?: boolean }) {
  const open = useOpen();
  return <Row mark={<Swatch s={s.name} />} title={strat(s.name)} wrap sub={ABOUT[s.name]?.line} value={<Money x={s.pnl} />} note={<span className={s.disabled ? 'warn' : undefined}>{s.disabled ? 'ferma' : s.fills ? stage(s.stage).toLowerCase() : 'in attesa'}</span>} go={() => open('strategia', s.name)} on={on} />;
}

const unit = (u: string) => (x: number, d?: number) => u === '%' ? pct(x, d) : num(x, d ?? 2) + ' volte';
type Limit = [string, number, number, string];
export const nearest = (): Limit | null => [...(S.D.ora?.limits || [])].sort((a, b) => b[1] / (b[2] || 1) - a[1] / (a[2] || 1))[0] || null;
/** Le protezioni: quanto manca prima che il desk si fermi da solo. */
export function Limits() {
  return <ul className="limits">{(S.D.ora?.limits || []).map(([l, v, m, u]) => {
    const f = unit(u), g = GUARDS[l], [c, t] = calm(v / (m || 1));
    return <li key={l}><span className="top"><b>{g?.title || l}</b><span className={c}>{t}</span></span><Meter v={v} max={m} name={g?.title || l} text={`${f(v)} su un massimo di ${f(m, 0)}`} />
      <p><b>{f(v)}</b> su un massimo di {f(m, 0)}. {g ? g.say(u === '%' ? f(m, 0) : num(m)) : N().limits[l]}</p></li>;
  })}</ul>;
}
export { unit };

/** Chi, fra i processi del desk, aspetta delle chiavi per partire. */
export const waiting = () => (S.D.ora?.services || []).filter(x => x.missing?.length && x.name !== 'telefono');
export const service = (n: string) => N().services[n] || cap(n);
