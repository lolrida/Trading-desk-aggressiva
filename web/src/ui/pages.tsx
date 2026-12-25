// Le pagine. Il contenuto è lo stesso; sul PC gli elenchi diventano tabelle e i dettagli si aprono accanto.
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Badge } from '../affectui/badge-clean';
import { AlertDialog } from '../affectui/dialog-clean';
import { EmptyState } from '../affectui/empty-state-clean';
import { Skeleton } from '../affectui/skeleton-clean';
import { Switch } from '../affectui/switch-clean';
import { TextField } from '../affectui/text-field-clean';
import { NATIVE, S, beat, blocked, canPush, device, forget, health, iOS, install, mute, pushOn, pushing, readAll, test, topic, wants, type Entry, type Position, type Strategy } from '../core/desk';
import { cap, clock, day, daynum, many, market, moment, num, stampOf, tone, usd } from '../core/format';
import { LS } from '../core/memory';
import { F, P, filter, prefer } from '../core/prefs';
import { ABOUT, calm, reword } from '../core/plain';
import { GROUPS, N, inside, journal, lately, notes, paper, pid, series, since, strat, telling, totals, who, type Decision } from '../core/read';
import { R, go, open, type Page } from '../core/route';
import { Chart, Spark, type Line } from './chart';
import { Range, Verdict, dayname } from './details';
import { Icon } from './icons';
import { Act, Digits, List, Mark, Money, More, Notice, Pick, Row, Section, Swatch, Tech, css, useOpen, useWide } from './kit';
import { Choice, Days, Holding, Runner, latest, look, nearest, side } from './rows';
import { Table, type Col } from './table';

const picked = (kind: string, id: string) => R.item?.kind === kind && R.item.id === id;
const alike = (find: string) => { const w = find.trim().toLowerCase().split(/\s+/).filter(Boolean); return (s: string) => { const t = s.toLowerCase(); return w.every(x => t.includes(x)); }; };
/** Il campo di ricerca di una pagina. Sul PC ci si arriva con «/». */
const Find = ({ value, onChange, what }: { value: string; onChange: (v: string) => void; what: string }) => <TextField className="find" type="search" prefix={<Icon name="search" />} placeholder={what} aria-label={what} value={value} onChange={e => onChange(e.target.value)} clearable data-search autoComplete="off" spellCheck={false} />;

// ------------------------------------------------------------------ quello che va detto prima di tutto il resto
export function Urgent() {
  const o = S.D.ora, h = health(), n = o?.positions.length ?? 0, [later, setLater] = useState(!!LS.get('later'));
  return <>
    {o?.kill && <Notice tone="crit" icon="lock" title="Il desk è bloccato" actions={<Act onClick={() => open('stop')}>Vedi come ripartire</Act>}>{cap(reword(o.kill.detail || o.kill.code))}. {n ? `Restano ${n} investimenti da chiudere.` : 'Tutto è stato chiuso.'}</Notice>}
    {h.silent && <Notice tone="warn" icon="warn" title="Il desk non dà segni di vita">Ultimo contatto {moment(S.link!.beat)}. Finché non riparte, le protezioni non possono agire. I numeri qui sotto sono di allora.</Notice>}
    {S.locked && <Notice tone="warn" icon="lock" title="Non riesco ad aprire i dati" actions={<Act onClick={() => forget()}>Scollega il dispositivo</Act>}>Il desk ha cambiato chiave: scollega questo dispositivo e usa un invito nuovo.</Notice>}
    {S.me && !S.me.on && canPush && !later && !blocked() && <Notice icon="bell" title="Vuoi le notifiche?" actions={<><Act variant="primary" onClick={pushOn}>Attiva le notifiche</Act><Act variant="ghost" onClick={() => { LS.set('later', 1); setLater(true); }}>Non ora</Act></>}>Acquisti e vendite, problemi e il riassunto della notte. Scegli tu quali.</Notice>}
  </>;
}

// ------------------------------------------------------------------ oggi
/** Il numero che conta e la sua curva. */
function Capital() {
  const o = S.D.ora!, wide = useWide(), show = useOpen(), [at, setAt] = useState<number | null>(null), g = useMemo(() => series(P.range), [P.range, S.D.grafico, S.D.ora]);
  const lines = useMemo<Line[]>(() => g ? [{ id: 'capitale', v: g.e }] : [], [g]);
  const i = at == null || !g ? null : Math.min(at, g.t.length - 1), shown = i == null ? o.equity : g!.e[i], from = g?.e[0] ?? shown, all = o.equity - o.capital, moved = shown - from;
  return <section className="capital" aria-label="Capitale">
    <div className="hero">
      <h1 aria-label={`Capitale ${usd(shown, 2)}`}><Digits text={usd(shown, 2)} still={i != null} /></h1>
      {i == null ? <><p><Earned x={o.day_pnl} /> oggi</p><p>Partito da {usd(o.capital)}: <Earned x={all} /> in tutto</p></> : <><p><Earned x={moved} /> da {since(g, P.range)}</p><p>{cap(moment(g!.t[i]))}</p></>}
    </div>
    <Chart t={g?.t || []} lines={lines} base={g ? from : null} area height={wide ? 300 : 190} live={health().live} name="Capitale" onAt={setAt} />
    <div className="chartbar"><Range /><Act variant="ghost" icon={<Icon name="table" />} aria-label="Vedi i numeri in tabella" onClick={() => show('tabella')} /></div>
  </section>;
}
const Earned = ({ x }: { x: number }) => <span className={tone(x)}>{Math.abs(x) < .005 ? 'in pari' : `${usd(Math.abs(x), 2)} ${x > 0 ? 'guadagnati' : 'persi'}`}</span>;

/** Due risposte: sta rischiando troppo? funziona tutto? */
function Health() {
  const o = S.D.ora!, show = useOpen(), l = nearest(), [c, t] = calm(l ? l[1] / (l[2] || 1) : 0), sick = o.nodes.filter(n => n.age > 15 || n.blind), off = health().old;
  return <Section title="Come sta il desk"><List>
    <Row key="rischio" mark={<Mark icon="shield" tone={c === 'good' ? 'ok' : c === 'bad' ? 'crit' : 'warn'} />} title={`Rischio: ${t.toLowerCase()}`} sub="Se perde troppo si ferma da solo" wrap end={<Icon name="next" className="go" />} go={() => show('rischio')} on={picked('rischio', '')} />
    <Row key="sistema" mark={<Mark icon="cog" tone={sick.length || off ? 'warn' : 'ok'} />} title={off ? 'Sistema: non risponde' : sick.length ? `Sistema: ${sick.map(n => cap(n.name)).join(' e ')} non risponde` : 'Sistema: funziona tutto'} sub="I programmi accesi e i mercati collegati" wrap end={<Icon name="next" className="go" />} go={() => show('processi')} on={picked('processi', '')} />
  </List></Section>;
}

/** Il guadagno di ogni giorno. Manca finché il desk non ne ha chiusi almeno due. */
function Daily() {
  const all = S.D.grafico?.giorni, wide = useWide(), show = useOpen(), [at, setAt] = useState<number | null>(null);
  if (!all || all.length < 2) return null;
  const rows = all.slice(wide ? -30 : -14), hi = Math.max(0, ...rows.map(d => d[1])), lo = Math.max(0, ...rows.map(d => -d[1])), sum = rows.reduce((a, d) => a + d[1], 0), up = rows.filter(d => d[1] > 0).length, d = rows.find(x => x[0] === at);
  return <Section title="Giorno per giorno"><div className="days">
    <ol style={css({ '--n': rows.length, '--z': lo / (hi + lo || 1) })} onPointerLeave={() => setAt(null)}>{rows.map(d => <li key={d[0]}><button type="button" data-tone={tone(d[1])} style={css({ '--v': Math.abs(d[1]) / (hi + lo || 1) })} aria-label={`${dayname(d[0])}: ${usd(d[1], 2, true)}`} onPointerEnter={() => setAt(d[0])} onFocus={() => setAt(d[0])} onBlur={() => setAt(null)} onClick={() => show('giorno', String(d[0]))}><i aria-hidden="true" /></button></li>)}</ol>
    <p>{d ? <>{dayname(d[0])}: <Earned x={d[1]} /></> : <>{many(up, 'giorno', 'giorni')} in guadagno su {rows.length}. In tutto <Earned x={sum} />.</>}</p></div></Section>;
}

export function Oggi({ feed }: { feed: boolean }) {
  const wide = useWide();
  if (!S.D.ora) return <Waiting />;
  const last = <Section title="Ultime operazioni" side={<More onClick={() => { filter({ log: '' }); go('registro'); }}>Vedi tutte</More>}><List empty="Ancora nessuna operazione">{latest(4).map(e => <Choice key={e.id} e={e} on={picked('decisione', e.id)} />)}</List></Section>;
  return <><Capital />{wide ? <div className="columns"><div><Health /></div><div>{feed ? <Daily /> : last}</div></div> : <div className="columns"><div><Health />{last}</div><div><Daily /></div></div>}{wide && !feed && <Daily />}
    <p className="hint">{paper() ? 'Il desk si allena con soldi finti e prezzi veri. ' : ''}<button type="button" className="link" onClick={() => open('guida')}>Come funziona, in parole semplici</button></p></>;
}
export function Waiting() {
  return <div className="waiting" role="status" aria-label="Aspetto i dati del desk"><Skeleton width={230} height={44} /><Skeleton width={170} line /><Skeleton height={220} /><Skeleton height={64} /><Skeleton height={64} /><Skeleton height={64} /></div>;
}

// ------------------------------------------------------------------ strategie
const STAGE = ['BENCHED', 'INCUBATION', 'PROBATION', 'CONFIRMED', 'SCALED'];
export function Strategie() {
  const o = S.D.ora, wide = useWide();
  if (!o) return <Waiting />;
  const all = o.strategies, tot = all.reduce((a, x) => a + x.pnl, 0), day = (s: Strategy) => s.fills ? lately(s.name)?.gain ?? null : null;
  const lead = <p className="lead">Ogni strategia è un modo diverso di guadagnare. Insieme, dall'inizio: <Earned x={tot} />, costi compresi.</p>;
  if (!wide) return <>{lead}<List empty="Nessuna strategia in uso">{[...all].sort((a, b) => b.pnl - a.pnl).map(s => <Runner key={s.name} s={s} on={picked('strategia', s.name)} />)}</List></>;
  const cols: Col<Strategy>[] = [
    { id: 'nome', head: 'Strategia', cell: s => <span className="named"><Swatch s={s.name} /><span><b>{strat(s.name)}</b><small>{ABOUT[s.name]?.line}</small></span></span>, by: s => strat(s.name), foot: 'Tutte insieme' },
    { id: 'stato', head: 'A che punto è', cell: s => s.disabled ? <Badge tone="warning" size="md">Ferma fino a domani</Badge> : <span className="soft">{s.fills ? N().stages[s.stage] || s.stage : 'In attesa'}</span>, by: s => s.disabled ? -1 : STAGE.indexOf(s.stage), drop: 3 },
    { id: 'curva', head: 'Ultime 24 ore', cell: s => <span className="trend">{s.fills > 0 && <Spark s={s.name} w={64} h={22} />}<Money x={day(s)} /></span>, by: day, num: true, foot: <Money x={all.reduce((a, s) => a + (day(s) || 0), 0)} />, drop: 2 },
    { id: 'guadagno', head: 'Dall\'inizio', cell: s => <b><Money x={s.pnl} /></b>, by: s => s.pnl, num: true, foot: <Money x={tot} /> },
  ];
  return <>{lead}<Table id="strategie" name="Le strategie in uso" cols={cols} rows={all} keyOf={s => s.name} open={s => open('strategia', s.name)} on={s => picked('strategia', s.name)} start={['guadagno', -1]} empty="Nessuna strategia in uso" /></>;
}

// ------------------------------------------------------------------ posizioni
function Exposure({ all }: { all: Position[] }) {
  const x = totals(all);
  return <section className="exposure" aria-label="In breve">
    <p className="sum">{many(all.length, 'investimento aperto', 'investimenti aperti')}. Se il desk chiudesse tutto adesso: <Earned x={x.open} />.</p>
    <div className="split" aria-hidden="true"><i style={css({ '--v': x.long || .001 })} /><i style={css({ '--v': x.short || .001 })} /></div>
    <p><span>Punta al rialzo <b>{usd(x.long)}</b></span><span>Punta al ribasso <b>{usd(x.short)}</b></span></p>
  </section>;
}
export function Posizioni() {
  const o = S.D.ora, wide = useWide();
  if (!o) return <Waiting />;
  const all = o.positions, here = Object.keys(N().strategies).filter(k => all.some(p => p.strategy === k)), by = wide && here.includes(F.strat) ? F.strat : '', hit = alike(F.find);
  const pick = all.filter(p => (!by || p.strategy === by) && (!wide || !F.side || (F.side === 'long') === (p.qty > 0)) && (!wide || hit(`${market(p.instrument).name} ${strat(p.strategy)} ${side(p)}`)));
  const chips = <Pick chips name="Strategia" options={[{ value: '', label: 'Tutte', count: all.length }, ...here.map(k => ({ value: k, label: <><Swatch s={k} />{strat(k)}</>, count: all.filter(p => p.strategy === k).length }))]} value={by} onChange={strat => filter({ strat })} />;
  if (!all.length) return <EmptyState bare tall title="Nessun investimento aperto" text="Quando il desk compra qualcosa, lo trovi qui con il guadagno del momento." />;
  if (!wide) return <><Exposure all={all} />
    {all.length > 1 && <Pick name="Ordine" options={[{ value: 'valore', label: 'Più grandi' }, { value: 'guadagno', label: 'Guadagnano di più' }]} value={P.sort} onChange={sort => prefer({ sort })} full />}
    <List>{pick.sort(P.sort === 'valore' ? (a, b) => Math.abs(b.notional) - Math.abs(a.notional) : (a, b) => b.unreal - a.unreal).map(p => <Holding key={pid(p)} p={p} />)}</List></>;
  const x = totals(pick);
  const cols: Col<Position>[] = [
    { id: 'mercato', head: 'Cosa', cell: p => <span className="long">{market(p.instrument).name}</span>, by: p => market(p.instrument).name, foot: many(pick.length, 'investimento', 'investimenti') },
    { id: 'lato', head: 'Su cosa punta', cell: side, by: side },
    { id: 'strategia', head: 'Strategia', cell: p => <span className="soft"><Swatch s={p.strategy} />{strat(p.strategy)}</span>, by: p => strat(p.strategy), drop: 2 },
    { id: 'aperta', head: 'Da quando', cell: p => <span className="soft">{stampOf(p.opened)}</span>, by: p => p.opened, num: true, drop: 1 },
    { id: 'valore', head: 'Valore', cell: p => usd(Math.abs(p.notional)), by: p => Math.abs(p.notional), num: true, drop: 3, foot: usd(x.gross) },
    { id: 'guadagno', head: 'Guadagno', cell: p => <b><Money x={p.unreal} /></b>, by: p => p.unreal, num: true, foot: <Money x={x.open} /> },
  ];
  return <><Exposure all={pick} />
    <div className="toolbar">{here.length > 1 && chips}<Pick name="Su cosa punta" options={[{ value: '', label: 'Tutti' }, { value: 'long', label: 'Rialzo' }, { value: 'short', label: 'Ribasso' }]} value={F.side} onChange={side => filter({ side })} /></div>
    <Table id="posizioni" name="Gli investimenti aperti" cols={cols} rows={pick} keyOf={pid} open={p => open('posizione', pid(p))} on={p => picked('posizione', pid(p))} start={['valore', -1]} empty="Nessun investimento con questi filtri" /></>;
}

// ------------------------------------------------------------------ registro
export function Registro() {
  const wide = useWide(), hit = alike(F.logFind), g = F.log;
  if (!S.D.registro) return <Waiting />;
  const keep = (e: Entry) => inside(e, g);
  const all = journal(keep), pick = wide && F.logFind ? all.filter(e => { const x = telling(e); return hit(`${x.title} ${x.why} ${who(e)} ${e.reason || ''}`); }) : all, show = pick.slice(0, F.shown);
  const chips = <Pick chips name="Tipo di attività" options={GROUPS.map(([value, label]) => ({ value, label }))} value={g as typeof GROUPS[number][0]} onChange={log => filter({ log, shown: 60 })} />;
  const none = <EmptyState bare title={F.logFind ? 'Niente con queste parole' : 'Ancora niente, qui'} text={F.logFind ? 'Qui si cerca solo fra le attività recenti.' : undefined} />;
  const rest = pick.length > F.shown && <Act data-wide className="rest" onClick={() => filter({ shown: F.shown + 80 })}>Mostra le precedenti</Act>;
  return <>{wide ? <div className="toolbar">{chips}</div> : chips}
    {!show.length ? none : wide ? <Ledger rows={show} /> : <Days rows={show} at={e => e.ts}>{e => <Choice key={e.id} e={e} />}</Days>}{rest}
    <p className="hint">Tocca una riga per sapere perché il desk l'ha fatto.</p></>;
}
function Ledger({ rows }: { rows: Decision[] }) {
  const at = rows.map((e, i) => i === 0 || daynum(e.ts) !== daynum(rows[i - 1].ts));
  return <div className="sheetwrap"><table className="grid ledger"><caption className="hush">Le attività, dalla più recente</caption>
    <thead><tr><th scope="col">Cosa ha fatto</th><th scope="col" data-drop="3">In breve</th><th scope="col" data-drop="2">Strategia</th><th scope="col" data-num>Guadagno</th><th scope="col" data-num>Ora</th></tr></thead>
    {rows.map((e, i) => { const x = telling(e), on = picked('decisione', e.id); return <tbody key={e.id}>{at[i] && <tr className="day"><th scope="rowgroup" colSpan={5}>{day(e.ts)}</th></tr>}
      <tr data-on={on || undefined} onClick={() => { if (!getSelection()?.toString()) open('decisione', e.id); }}><th scope="row"><button type="button" className="open" aria-current={on || undefined} onClick={v => { v.stopPropagation(); open('decisione', e.id); }}>{look(e)}<span className="long">{x.title}</span></button></th>
        <td data-drop="3" className="soft"><span className="long">{x.why}</span></td><td data-drop="2" className="soft">{who(e)}</td><td data-num>{x.net != null && <Money x={x.net} />}</td><td data-num className="soft">{clock(e.ts)}</td></tr></tbody>; })}</table></div>;
}

// ------------------------------------------------------------------ idee provate
export function Ricerca() {
  const r = S.D.ricerca, show = useOpen(), ideas = r?.ideas || [], [v, setV] = useState(''), of = (k: string) => ideas.filter(x => x.esito === k).length;
  if (!r) return <Waiting />;
  const st = r.factory?.stages, made = st ? Object.values(st).reduce((a, b) => a + b, 0) : 0, agents = Object.keys(r.swarm?.agents || {}).length;
  return <><p className="lead">Prima di usare un'idea il desk la prova sul passato, con i costi veri. Quasi tutte non reggono: è normale, e scartarle evita di perdere soldi.</p>
    {(made > 0 || agents > 0) && <List className="gap">
      {made > 0 && <Row key="fabbrica" mark={<Mark icon="ricerca" />} title="Formule provate in automatico" sub={`${num(made)} provate, ${num(st!.PAPER || 0)} promosse`} end={<Icon name="next" className="go" />} go={() => show('fabbrica')} on={picked('fabbrica', '')} />}
      {agents > 0 && <Row key="agenti" mark={<Mark icon="wave" />} title="Gli agenti che votano" sub={`${agents} in tutto`} end={<Icon name="next" className="go" />} go={() => show('agenti')} on={picked('agenti', '')} />}</List>}
    {ideas.length > 0 && <Section title="Idee provate a mano"><Pick chips name="Esito" options={[{ value: '', label: 'Tutte', count: ideas.length }, ...['paper', 'chiavi', 'no'].map(k => ({ value: k, label: N().verdicts[k]?.[1] || k, count: of(k) })).filter(x => x.count)]} value={v} onChange={setV} />
      <ul className="ideas">{ideas.filter(x => !v || x.esito === v).map(x => <li key={x.idea}><header><h3>{x.idea}</h3><Verdict v={x.esito} /></header><Tech>{x.sharpe && <p>Sharpe {x.sharpe}</p>}<p>{x.nota}</p></Tech></li>)}</ul></Section>}</>;
}

// ------------------------------------------------------------------ avvisi
export function Avvisi() {
  const wide = useWide(), rows = notes();
  useEffect(() => { readAll(); }, [S.D.avvisi]);
  return <>
    <Pushing />
    {rows.length ? <Days rows={rows} at={n => n.t}>{n => <Row key={n.t + n.title} mark={<Mark icon={n.bad ? 'warn' : 'bell'} tone={n.bad} />} wrap title={<span className="notice-text">{n.title}</span>} sub={n.lines.length || n.times > 1 ? <>{n.lines.map((x, i) => <span key={i} className={n.bad ? undefined : 'brief'}>{x}</span>)}{n.times > 1 && <span>{n.times} volte in questo giorno</span>}</> : undefined} note={clock(n.t)} />}</Days>
      : <EmptyState bare tall={wide} title="Nessun avviso recente" text="Quando un limite scatta, una strategia cambia o il desk si ferma, lo leggi qui." />}</>;
}
/** Se le notifiche sono spente, cosa fare per riceverle. */
function Pushing() {
  if (!S.me || pushing()) return null;
  return blocked() ? <Notice tone="warn" icon="bell" title="Le notifiche sono bloccate">{iOS ? 'Si riaccendono in Impostazioni › Notifiche › Desk.' : 'Si riaccendono dalle impostazioni del browser, per questo sito.'}</Notice>
    : <Notice icon="bell" title="Notifiche spente" actions={canPush && <Act variant="primary" onClick={pushOn}>Attiva le notifiche</Act>}>{canPush ? 'Acquisti e vendite, problemi e il riassunto della notte.' : iOS ? 'Su iPhone e iPad funzionano dall\'app sulla schermata Home, non da Safari.' : 'Questo browser non riceve notifiche.'}</Notice>;
}

// ------------------------------------------------------------------ impostazioni
export function Impostazioni() {
  const [bye, setBye] = useState<{ id?: string; name: string } | null>(null), me = S.me, others = (S.phones || []).filter(p => p.id !== me?.id), last = bye || { name: '' };
  useEffect(() => { wants.phones++; beat(); return () => { wants.phones--; }; }, []);
  const kind = (n: string) => <Mark icon={/iPhone|Android|iPad/.test(n) ? 'phone' : 'laptop'} />;
  return <>
    <Section title="Notifiche su questo dispositivo">{pushing() ? <>
      <ul className="list switches">{Object.entries(N().topics).map(([k, [t, sub]]) => <li key={k}><Switch placement="end" label={t} description={sub} checked={me!.prefs[k] !== false} onChange={e => topic(k, e.target.checked)} data-topic={k} {...(NATIVE ? { switch: '' } : {})} /></li>)}</ul>
      <div className="acts"><Act onClick={test}>Manda una prova</Act><Act variant="ghost" onClick={mute}>Spegni qui</Act></div></> : <Pushing />}</Section>
    <Section title="Dispositivi collegati">
      <List><Row key="me" mark={kind(me?.name || device())} title={me?.name || device()} sub="questo dispositivo" end={<Act onClick={() => setBye({ name: '' })}>Scollega</Act>} />
        {others.map(p => <Row key={p.id} mark={kind(p.name)} title={p.name} sub={`${p.on ? 'notifiche attive' : 'senza notifiche'}, visto ${moment(p.seen)}`} end={<Act aria-label={`Scollega ${p.name}`} onClick={() => setBye({ id: p.id, name: p.name })}>Scollega</Act>} />)}</List>
      <div className="acts"><Act variant="primary" icon={<Icon name="add" />} onClick={() => open('invito')}>Collega un altro dispositivo</Act></div></Section>
    {S.prompt && <Section title="App"><p className="say">Si apre in una finestra sua, senza le barre del browser.</p><div className="acts"><Act onClick={install}>Installa l'app</Act></div></Section>}
    <AlertDialog open={!!bye} onOpenChange={v => { if (!v) setBye(null); }} danger title={last.id ? `Scollegare ${last.name}?` : 'Scollegare questo dispositivo?'} description={last.id ? 'Non vedrà più niente del desk. Per tornare gli servirà un invito nuovo.' : 'Qui non resterà niente del desk. Per tornare servirà un invito nuovo.'} confirmLabel="Scollega" cancelLabel="Annulla" onConfirm={() => { forget(last.id); }} />
  </>;
}

export const VIEWS: Record<Page, (p: { feed: boolean }) => ReactNode> = { oggi: Oggi, strategie: Strategie, posizioni: Posizioni, registro: Registro, ricerca: Ricerca, avvisi: Avvisi, impostazioni: Impostazioni };
export { Find };
