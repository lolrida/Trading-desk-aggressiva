// «Ferma tutto». È l'unico comando che da qui si può dare al desk: si scorre fino in fondo, un tocco non basta.
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { S, cancel, halt, health } from '../core/desk';
import { moment, now } from '../core/format';
import { reword } from '../core/plain';
import { Icon } from './icons';
import { Act, Notice, css } from './kit';

/** Vero mentre il desk si sta fermando, o è già fermo. */
export function stopping() { const c = S.stop; return !!(S.halt || c && !c.taken || S.D.ora?.kill || c?.taken && now() - c.taken < 60); }
export function stopTitle() {
  const k = S.D.ora?.kill, n = S.D.ora?.positions.length ?? 0;
  return !stopping() ? { title: 'Ferma tutto' } : k && !n ? { title: 'Tutto chiuso', sub: `Bloccato ${moment(k.ts || now())}` } : { title: 'Sto fermando il desk' };
}

function Slide() {
  const [v, set] = useState(0), last = useRef(0), keys = useRef(false), box = useRef<HTMLInputElement>(null);
  const put = (x: number) => { last.current = x; set(x); };
  const change = (x: number) => { if (!keys.current && x - last.current > 45) put(0); else put(x); };      // vale solo se lo si accompagna: un tocco sulla destra lo rimanda all'inizio
  const release = () => {
    const from = last.current;
    if (from >= 96) { halt(); return; }
    if (keys.current || !from) return;
    const t0 = performance.now(), back = (t: number) => { const k = Math.min(1, (t - t0) / 240); put(from * (1 - k) ** 3); if (k < 1) requestAnimationFrame(back); };
    requestAnimationFrame(back);
  };
  useEffect(() => { const n = box.current!; n.addEventListener('change', release); return () => n.removeEventListener('change', release); });      // «change» del browser: quando il dito si stacca, non a ogni passo
  return <div className="slide" style={css({ '--v': v / 100 })}><span aria-hidden="true">Scorri per fermare</span>
    <input ref={box} type="range" min={0} max={100} step={1} value={v} aria-label="Scorri fino in fondo per fermare tutto" onPointerDown={() => { keys.current = false; last.current = 0; }} onKeyDown={() => { keys.current = true; }} onChange={e => change(+e.target.value)} />
    <Icon name="next" /></div>;
}

const Step = ({ ok, cur, children, sub }: { ok: boolean; cur: boolean; children: ReactNode; sub?: ReactNode }) => <li data-state={ok ? 'ok' : cur ? 'now' : undefined}><i aria-hidden="true">{ok && <Icon name="check" />}</i><span>{children}{sub && <small>{sub}</small>}</span></li>;

export function Stop() {
  const o = S.D.ora, k = o?.kill, n = o?.positions.length ?? 0, h = health(), c = S.stop;
  if (!stopping()) {
    const lost = c?.taken && now() - c.taken < 900 && !(S.D.registro || []).some(e => e.kind === 'KILL' && e.ts >= c.at - 5);
    return <>
      {lost && <Notice tone="crit" icon="warn" title="Il blocco non è scattato">Il desk ha ricevuto il comando {moment(c.taken!)} ma non risulta fermo. Riprova, o fermalo dal terminale: <code>desk kill</code></Notice>}
      <p className="say">Il desk {n > 1 ? `vende i ${n} investimenti aperti, ` : n ? 'vende l\'investimento aperto, ' : ''}cancella gli ordini e resta fermo. Da qui non si può far ripartire: serve il computer dove gira il desk.</p>
      {h.old && <Notice tone="warn" icon="warn" title={S.link?.bye ? 'Il desk è spento' : 'Il desk non risponde'}>Il comando resta in attesa e viene eseguito appena torna.</Notice>}
      <Slide />
    </>;
  }
  const sent = !!(c || S.halt?.sent || k), got = !!(c?.taken || k), done = !!k && !n;
  return <>
    <ol className="steps" role="status">
      {(S.halt || c) && <Step ok={sent} cur={!sent} sub={S.halt?.err && !sent ? `${S.halt.err}. Riprovo da solo: tieni aperta questa pagina` : c && `da ${c.name}, ${moment(c.at)}`}>Comando inviato</Step>}
      {(S.halt || c) && <Step ok={got} cur={sent && !got} sub={c?.taken ? moment(c.taken) : sent && !got && h.old ? 'Il desk non risponde: lo eseguirà appena torna' : null}>Ricevuto dal desk</Step>}
      <Step ok={done} cur={got && !done} sub={done ? 'non resta niente di aperto' : k ? n === 1 ? 'ne resta uno' : `ne restano ${n}` : null}>Investimenti chiusi</Step>
    </ol>
    {k && <p className="say">Motivo: {reword(k.detail || k.code)}.</p>}
    {k && <p className="say">Per ripartire, nel terminale del server: <code>desk rearm --motivo "…"</code> e poi <code>desk down</code> e <code>desk up</code>.</p>}
    {c && !c.taken && !k ? <Act data-wide onClick={cancel}>Ritira il comando</Act> : S.halt && !sent ? <Act data-wide onClick={cancel}>Annulla il blocco</Act> : null}
  </>;
}
