// I dettagli: gli stessi sull'iPhone (un foglio dal basso) e sul PC (il pannello a destra).
import type { ReactNode } from 'react';
import { Badge } from '../affectui/badge-clean';
import { S } from '../core/desk';
import { cap, clock, day, label, many, market, moment, now, num, pct, price, qty, seconds, span, tone, usd, where } from '../core/format';
import { P, prefer } from '../core/prefs';
import { ABOUT, SORTS, because, reword, standing } from '../core/plain';
import { LAST, N, RANGES, hue, journal, netbps, paper, pid, series, since, stage, strat, plain, telling, told, venue, what, who } from '../core/read';
import type { Item } from '../core/route';
import { Chart } from './chart';
import { Fact, Facts, List, Mark, Money, Notice, Pick, Row, Swatch, Tech, useOpen } from './kit';
import { Choice, Holding, Limits, service, side, state, waiting } from './rows';

export type Detail = { title: string; sub?: ReactNode; body: ReactNode };
type Maker = (id: string) => Detail | null;

export const Range = () => <Pick name="Intervallo" options={RANGES.map(([value, label]) => ({ value, label }))} value={P.range} onChange={range => prefer({ range })} full />;
const Big = ({ children, note }: { children: ReactNode; note?: ReactNode }) => <div className="figure"><b>{children}</b>{note && <span>{note}</span>}</div>;
const Say = ({ children }: { children: ReactNode }) => <p className="say">{children}</p>;
const bps = (x: number | null | undefined) => x == null ? null : `${num(x, 1, true)} punti base`;

function Course({ s }: { s: string }) {
  const g = series(P.range), v = g?.s[s];
  if (!g || !v || v.length < 3) return null;
  return <div className="block"><Chart t={g.t} lines={[{ id: s, v, c: hue(s) }]} height={150} fmt={(x, d = 0) => usd(x, d, true)} name={`Guadagno di ${strat(s)}`} note={i => <Money x={v[i]} />} /><Range /></div>;
}
/** Come ritrovarlo fuori da qui: il nome da cercare, cos'è, e la pagina giusta. Un nome non verificato si dice, non si indovina. */
function Search({ iid }: { iid: string }) {
  const m = market(iid), to = where(iid, m), sure = m.long || m.sort;
  return <><h3>Come cercarlo</h3>
    <Facts><Fact of={m.long ? 'Domanda' : sure ? 'Nome' : 'Sigla'} wide>{m.full}</Fact><Fact of="Cos'è">{m.long ? 'Scommessa su Polymarket' : m.sort && SORTS[m.sort]}</Fact><Fact of="Risposta scelta">{m.side}</Fact></Facts>
    {!sure && <Say>Il nome completo non è verificato: cose diverse possono avere la stessa sigla.</Say>}
    {m.side && <Say>Se sul sito al posto di Sì e No ci sono due nomi, Sì è il primo e No il secondo.</Say>}
    {/^k[A-Z]+$/.test(m.coin) && <Say>Qui il prezzo è di mille monete insieme: altrove lo trovi mille volte più piccolo.</Say>}
    {to && <p className="say"><a className="out" href={to[1]} target="_blank" rel="noopener noreferrer">Apri su {to[0]}</a></p>}
    {paper() && <Say>Qui i soldi sono finti: un risultato buono in simulazione non garantisce che vada bene con soldi veri.</Say>}</>;
}
function Services() {
  const ns = S.D.ora!.nodes, open = useOpen(), all = S.D.ora!.services || [], on = all.filter(x => x.pid).length, wait = waiting().length;
  return <><h3>Mercati collegati</h3><List>{ns.map(n => <Row key={n.name} mark={<i className={'dot ' + (n.age > 15 ? 'crit' : n.blind ? 'warn' : 'good')} aria-hidden="true" />} title={cap(n.name)} sub={n.age > 15 ? `fermo da ${span(n.age)}` : n.blind ? `senza prezzi da ${span(n.blind)}` : 'funziona'} value={usd(n.equity)} go={() => open('mercato', n.name)} />)}</List>
    <Say>{on} programmi accesi. Se uno si spegne riparte da solo.{wait > 0 && ` ${many(wait, 'altro mercato è spento', 'altri mercati sono spenti')} perché non è ancora collegato un conto.`}</Say>
    <Tech><List>{all.map(x => <Row key={x.name} mark={<i className={'dot ' + (x.pid ? 'good' : x.missing?.length ? '' : 'warn')} aria-hidden="true" />} title={service(x.name)}
      sub={x.missing?.length ? 'aspetta le chiavi' : x.pid ? `acceso da ${span(x.up || 0)}` : 'sta ripartendo'} note={(x.starts || 0) > 1 ? `${x.starts} avvii` : null} />)}</List></Tech></>;
}
function Runs({ s }: { s: string }) {
  const open = useOpen(), ps = S.D.ora!.positions.filter(p => p.strategy === s).sort((a, b) => Math.abs(b.notional) - Math.abs(a.notional)), ev = journal(e => e.strategy === s && told(e)).slice(0, 4);
  return <>{ps.length > 0 && <><h3>{many(ps.length, 'investimento aperto', 'investimenti aperti')}</h3><List>{ps.map(p => <Holding key={pid(p)} p={p} own />)}</List></>}
    {ev.length > 0 && <><h3>Ultime attività</h3><List>{ev.map(e => <Choice key={e.id} e={e} />)}</List></>}
    {s === 'poly_lp' && S.D.ora!.rewards && <List className="gap"><Row title="I premi di oggi" sub="Quanti sono e da dove vengono" go={() => open('premi')} /></List>}
    {s === 'fabbrica' && S.D.ricerca?.factory && <List className="gap"><Row title="Come nascono le formule" sub="Quante ne prova e quante ne scarta" go={() => open('fabbrica')} /></List>}</>;
}

const MAKE: Record<string, Maker> = {
  strategia(name) {
    const s = S.D.ora!.strategies.find(x => x.name === name);
    if (!s) return null;
    const a = ABOUT[name];
    return { title: strat(name), sub: s.disabled ? undefined : state(s), body: <>
      <Big note="dall'inizio, costi compresi"><Money x={s.pnl} /></Big>
      {s.disabled && <Notice tone="warn" icon="warn" title="Ferma fino a domani">{cap(reword(s.disabled))}</Notice>}
      {a && <><h3>Cosa fa</h3><Say>{a.how}</Say><Say>{a.risk}</Say></>}
      <h3>A che punto è</h3><Say>{standing(s)}</Say>
      <Course s={name} />
      <Runs s={name} />
      <Tech><Facts>
        <Fact of="Guadagno aperto"><Money x={s.unreal} /></Fact><Fact of="Taglia">{num(s.mult, 2)}x</Fact><Fact of="Netto per scambiato">{bps(netbps(s)) || '–'}</Fact><Fact of="Scambiato">{usd(s.turnover)}</Fact><Fact of="Eseguiti">{num(s.fills)}</Fact>
        <Fact of="Commissioni">{usd(s.fees, 2)}</Fact><Fact of="Funding">{usd(s.funding, 2, true)}</Fact><Fact of="Premi">{s.rewards ? usd(s.rewards, 2) : null}</Fact><Fact of="Esposizione">{usd(s.gross)}</Fact>
        <Fact of="Prove dal vivo">{num(s.n)}</Fact><Fact of="Statistica t">{s.n < 10 ? 'servono 10 prove' : num(s.t, 2, true)}</Fact>
      </Facts>{s.evidence && <Say>{cap(s.evidence)}</Say>}</Tech>
    </> };
  },
  posizione(id) {
    const p = S.D.ora!.positions.find(x => pid(x) === id);
    if (!p) return { title: 'Investimento chiuso', body: <Say>Il desk l'ha chiuso mentre lo guardavi. Trovi il motivo in Attività.</Say> };
    const why = journal(e => e.instrument === p.instrument && e.strategy === p.strategy && told(e)).slice(0, 4), cost = Math.abs(p.qty * p.avg);
    return { title: market(p.instrument).full, sub: side(p), body: <>
      <Big note={`${p.unreal < 0 ? 'persi' : 'guadagnati'} finora su ${usd(cost)} investiti (${pct(p.unreal / (cost || 1), 2, true)})`}><Money x={p.unreal} /></Big>
      <Say>{market(p.instrument).long ? 'È una scommessa: alla fine paga un dollaro a quota se si avvera, altrimenti niente.' : p.qty > 0 ? 'Guadagna se il prezzo sale, perde se scende.' : 'Guadagna se il prezzo scende, perde se sale.'}</Say>
      <Facts><Fact of="Prezzo all'inizio">{price(p.avg)}</Fact><Fact of="Prezzo adesso">{price(p.mark)}</Fact><Fact of="Da quando">{cap(moment(p.opened))}</Fact><Fact of="Strategia"><Swatch s={p.strategy} /> {strat(p.strategy)}</Fact></Facts>
      <Search iid={p.instrument} />
      {why.length > 0 && <><h3>Cosa ha fatto il desk</h3><List>{why.map(e => <Choice key={e.id} e={e} />)}</List></>}
      <Tech><Facts><Fact of="Quantità">{qty(p.qty)}</Fact><Fact of="Valore">{usd(p.notional)}</Fact><Fact of="Mercato">{cap(p.node)}</Fact><Fact of="Strumento" wide>{p.instrument}</Fact></Facts></Tech>
    </> };
  },
  decisione(id) {
    const e = journal(told).find(x => x.id === id) || journal().find(x => x.id === id);
    if (!e) return { title: 'Attività', body: <Say>Non è più fra le recenti.</Say> };
    const x = telling(e), why = because(e.reason), trade = e.kind === 'fill' || e.kind === 'order';
    return { title: x.title, sub: `${day(e.ts)} alle ${clock(e.ts)}`, body: <>
      {x.net != null && <Big note={x.why}><Money x={x.net} /></Big>}
      {e.kind === 'funding' ? <Say>Chi tiene un investimento aperto paga o riceve ogni ora un piccolo interesse.</Say> : (trade ? why : x.net == null ? x.why : null) && <p className="why">{trade ? why : x.why}</p>}
      <Facts><Fact of="Quanto">{e.qty && e.px ? usd(e.qty * e.px, 2) : null}</Fact><Fact of={e.n > 1 ? 'Prezzo medio' : 'Prezzo'}>{e.px == null ? null : price(e.px)}</Fact><Fact of="Costo">{e.fee == null ? null : usd(e.fee, 2)}</Fact><Fact of="Strategia">{who(e)}</Fact></Facts>
      {!e.parts && what(e) && <Search iid={what(e)} />}
      {e.parts && <><h3>{e.n > 12 ? 'I dodici più grandi' : 'Da dove vengono'}</h3><List>{[...e.parts].sort((a, b) => Math.abs(b.paid || 0) - Math.abs(a.paid || 0)).slice(0, 12).map(x => <Row key={x.instrument} title={label(x.instrument!)} value={<Money x={-(x.paid || 0)} d={3} />} />)}</List></>}
      <Tech>{e.reason && <p>Motivo scritto dal desk: {plain(e.reason)}</p>}<Facts>
        <Fact of="Tipo">{cap(N().kinds[e.kind] || e.kind)}</Fact><Fact of="Ora esatta">{seconds(e.ts)}</Fact><Fact of="Quantità">{e.qty == null ? null : qty(e.qty)}</Fact><Fact of="Eseguiti">{e.n > 1 && !e.parts ? num(e.n) : null}</Fact><Fact of="Rendimento">{bps(e.bps)}</Fact><Fact of="Codice">{e.code ? N().codes?.[e.code] || e.code : null}</Fact>
        <Fact of="Prima e dopo">{e.old && e.new ? `da ${stage(e.old).toLowerCase()} a ${stage(e.new).toLowerCase()}` : null}</Fact><Fact of="Capitale">{e.equity == null ? null : usd(e.equity, 2)}</Fact><Fact of="Mercato">{venue(e.node)}</Fact>
        <Fact of="Strumento" wide>{!e.parts && e.instrument && e.instrument !== '?' ? e.instrument : null}</Fact></Facts></Tech>
    </> };
  },
  rischio: () => ({ title: 'Quanto rischia', sub: 'Le protezioni scattano da sole', body: <><Limits /><Say>Sono scritte nel programma: da qui non si possono cambiare, nemmeno per sbaglio.</Say></> }),
  mercato(name) {
    const n = S.D.ora!.nodes.find(x => x.name === name);
    if (!n) return null;
    const c = n.counts || {}, no = Object.entries(n.denials || {}), k = S.D.ora!.positions.filter(p => p.node === name).length;
    return { title: cap(name), sub: n.mode === 'paper' ? 'Prezzi veri, soldi finti' : 'Prezzi veri, soldi veri', body: <>
      <Big note={many(k, 'investimento aperto', 'investimenti aperti')}>{usd(n.equity, 2)}</Big>
      <Say>Acceso da {span(now() - n.started)}. {n.age > 15 ? 'Adesso non risponde.' : n.blind ? 'Adesso non riceve prezzi.' : 'Riceve i prezzi regolarmente.'}</Say>
      <Tech><Facts>
        <Fact of="Acceso da">{span(now() - n.started)}</Fact><Fact of="Ritardo dei dati">{num(n.latency_ms)} ms</Fact><Fact of="Ordini in attesa">{num(n.orders)}</Fact><Fact of="Ordini mandati">{num(c.orders)}</Fact><Fact of="Eseguiti">{num(c.fills)}</Fact>
        <Fact of="Rifiutati">{num(c.rejects)}</Fact><Fact of="Prezzi ricevuti">{c.quotes == null ? null : num(c.quotes)}</Fact><Fact of="Scambi osservati">{c.trades == null ? null : num(c.trades)}</Fact><Fact of="Errori"><span className={n.errors ? 'bad' : ''}>{num(n.errors)}</span></Fact>
      </Facts>
      {no.length > 0 && <><h3>Fermati dal controllo del rischio</h3><List>{no.map(([k, v]) => <Row key={k} title={cap(N().codes?.[k] || k.toLowerCase().replaceAll('_', ' '))} value={num(v)} />)}</List></>}</Tech>
    </> };
  },
  processi: () => ({ title: 'Il sistema', body: <Services /> }),
  premi() {
    const r = S.D.ora!.rewards;
    if (!r) return null;
    return { title: 'Premi Polymarket', sub: 'Li prende chi tiene sempre offerte aperte', body: <>
      <Big note="guadagnati oggi, stimati">{usd(r.accrued, 2)}</Big>
      <Say>È una stima: con i soldi finti non arriva nessun pagamento vero.</Say>
      {!!r.top?.length && <><h3>Da dove vengono</h3><List>{r.top.map(([q, share, d]) => <Row key={q} title={cap(q.replaceAll('-', ' '))} wrap sub={`${pct(share, 1)} dei premi di quel mercato`} value={usd(d, 2)} note="al giorno" />)}</List></>}
      <Tech><Facts><Fact of="Pagabili">{usd(r.accrued_ok, 2)}</Fact><Fact of="Già pagati">{usd(r.paid, 2)}</Fact><Fact of="Ritmo">{usd(r.rate_day, 2)} al giorno</Fact><Fact of="Atteso">{usd(r.expected_day, 2)} al giorno</Fact><Fact of="Perdita attesa">{usd(r.expected_loss, 2)} al giorno</Fact><Fact of="Mercati scelti">{num(r.markets)}</Fact></Facts></Tech>
    </> };
  },
  fabbrica() {
    const f = S.D.ricerca?.factory, st = f?.stages || {}, all = Object.values(st).reduce((a, b) => a + b, 0);
    if (!f) return null;
    return { title: 'Il programma che inventa formule', sub: `${num(f.last_hour)} provate nell'ultima ora`, body: <>
      <Big note={`promosse su ${num(all)} provate`}>{num(st.PAPER || 0)}</Big>
      <Say>Inventa formule per scegliere cosa comprare, le prova sul passato con i costi veri e butta via quelle che non guadagnano. Più ne prova, più diventa severo: così non promuove chi ha solo avuto fortuna.</Say>
      <Tech><Funnel st={st} all={all} />{!!f.alive?.length && <><h3>Promosse, ora in uso</h3>{f.alive.map(a => <Formula key={a.text} a={a} />)}</>}</Tech>
    </> };
  },
  agenti() {
    const w = S.D.ricerca?.swarm, com = w?.roles || {}, wrong = Object.keys(w?.errors || {}), all = Object.entries(w?.agents || {});
    if (!all.length) return null;
    return { title: 'Gli agenti che votano', body: <>
      <Say>Ognuno guarda una cosa diversa e dice se il prezzo salirà o scenderà. Poi si controlla chi aveva ragione: solo chi indovina abbastanza decide davvero.</Say>
      {wrong.length > 0 && <Notice tone="warn" icon="warn" title="Senza dati, per ora">{wrong.map(k => N().agents[k]?.[0] || k).join(', ')}</Notice>}
      <List className="gap">{all.map(([k, a]) => { const [n, what] = N().agents[k] || [cap(k), '']; return <Row key={k} mark={<Mark icon="wave" />} title={n} sub={what} wrap note={com[k] ? 'decide' : a.promoted ? 'promosso' : 'in prova'} />; })}</List>
      <Tech><table className="plain"><thead><tr><th scope="col">Agente</th><th scope="col">Voti verificati</th><th scope="col">Netto, in pb</th></tr></thead><tbody>{all.map(([k, a]) => <tr key={k}><td>{N().agents[k]?.[0] || cap(k)}</td><td>{num(a.scored)} su {num(a.views)}</td><td>{a.scored ? num(a.net_bps, 1, true) : '–'}</td></tr>)}</tbody></table></Tech>
    </> };
  },
  tabella() {
    const g = series(P.range), n = g ? Math.min(24, g.t.length) : 0, at = [...Array(n)].map((_, i) => Math.round(i * (g!.t.length - 1) / Math.max(1, n - 1))).reverse();
    return { title: 'Capitale nel tempo', sub: LAST[P.range], body: n ? <table className="plain"><thead><tr><th scope="col">Quando</th><th scope="col">Capitale</th><th scope="col">Da {since(g, P.range)}</th></tr></thead>
      <tbody>{at.map(i => <tr key={i}><td>{+P.range > 24 ? day(g!.t[i]) + ', ' : ''}{clock(g!.t[i])}</td><td>{usd(g!.e[i], 2)}</td><td className={tone(g!.e[i] - g!.e[0])}>{usd(g!.e[i] - g!.e[0], 2, true)}</td></tr>)}</tbody></table> : <Say>Ancora niente da mostrare.</Say> };
  },
  giorno(id) {
    const d = S.D.grafico?.giorni?.find(x => String(x[0]) === id);
    if (!d) return null;
    const rows = Object.entries(d[2]).filter(([, v]) => Math.abs(v) >= .005).sort((a, b) => b[1] - a[1]);
    return { title: dayname(d[0]), sub: undefined, body: <><Big note="in questo giorno, costi compresi"><Money x={d[1]} /></Big><List empty="Nessun movimento">{rows.map(([s, v]) => <Row key={s} mark={<Swatch s={s} />} title={strat(s)} value={<Money x={v} />} />)}</List></> };
  },
};
/** I giorni del desk sono quelli UTC: il nome si prende dal mezzogiorno, che cade nello stesso giorno per tutta l'Europa. */
export const dayname = (t: number) => cap(new Date((t + 43200) * 1000).toLocaleDateString('it-IT', { weekday: 'long', day: 'numeric', month: 'long' }));

export function Funnel({ st, all }: { st: Record<string, number>; all: number }) {
  return <table className="plain"><thead><tr><th scope="col">Che fine hanno fatto</th><th scope="col">Formule</th><th scope="col">Su cento</th></tr></thead>
    <tbody>{N().factory.filter(([k]) => st[k]).map(([k, t]) => <tr key={k} data-on={k === 'PAPER' || undefined}><td>{t}</td><td>{num(st[k])}</td><td>{st[k] / all < .0005 ? 'meno di 0,1' : num(st[k] / all * 100, 1)}</td></tr>)}</tbody>
    <tfoot><tr><td>Provate in tutto</td><td>{num(all)}</td><td>100</td></tr></tfoot></table>;
}
export function Formula({ a }: { a: { text: string; sr: number; sr_val: number; sr_hold: number; since: number } }) {
  return <div className="formula"><code>{a.text}</code><Facts><Fact of="Sharpe in ricerca">{num(a.sr, 2)}</Fact><Fact of="Dopo luglio 2025">{num(a.sr_val, 2)}</Fact><Fact of="Sul 2020-2021">{num(a.sr_hold, 2)}</Fact><Fact of="In campo da">{day(a.since).toLowerCase()}</Fact></Facts></div>;
}
export const Verdict = ({ v }: { v: string }) => <Badge tone={v === 'paper' ? 'success' : v === 'chiavi' ? 'warning' : 'neutral'} size="md">{N().verdicts[v]?.[1] || v}</Badge>;

export function detail(item: Item | null): Detail | null {
  return item && S.D.ora && Object.hasOwn(MAKE, item.kind) ? MAKE[item.kind](item.id) : null;
}
