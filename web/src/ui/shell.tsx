// L'involucro: sull'iPhone la barra di vetro in basso e i fogli, sul PC il menu a sinistra e il dettaglio a destra.
import { useEffect, useRef, type PointerEvent, type ReactNode } from 'react';
import { Badge } from '../affectui/badge-clean';
import { Dialog } from '../affectui/dialog-clean';
import { IconButton } from '../affectui/icon-button-clean';
import { Kbd } from '../affectui/kbd-clean';
import { S, health, linked, useDesk } from '../core/desk';
import { pct, usd } from '../core/format';
import { F, filter } from '../core/prefs';
import { unread } from '../core/read';
import { R, TITLES, back, close, go, open, type Page } from '../core/route';
import { detail, type Detail } from './details';
import { Icon, type IconName } from './icons';
import { Act, Inside, List, More, Pick, State, Wide, useMedia } from './kit';
import { Find, Urgent, VIEWS } from './pages';
import { Choice, latest } from './rows';
import { Invite, Start } from './start';
import { Stop, stopTitle } from './stop';

type Tab = [Page, IconName];
const MAIN: Tab[] = [['oggi', 'oggi'], ['strategie', 'strategie'], ['posizioni', 'posizioni'], ['registro', 'registro']], MORE: Tab[] = [['ricerca', 'ricerca'], ['avvisi', 'bell'], ['impostazioni', 'gear']];

/** Quello che si apre sempre in una finestra, anche sul PC. */
const WINDOWS: Record<string, () => Detail> = {
  stop: () => ({ ...stopTitle(), body: <Stop /> }),
  invito: () => ({ title: 'Collega un altro dispositivo', body: <Invite /> }),
  guida: () => ({ title: 'Come funziona', body: <Guide /> }),
  tasti: () => ({ title: 'Scorciatoie', body: <Keys /> }),
};
/** Tutto il sito, spiegato a chi non ha mai fatto trading. */
function Guide() {
  const rows: [string, string][] = [['Cos\'è', 'Un programma che compra e vende da solo, giorno e notte. Adesso usa soldi finti e prezzi veri: serve a capire se guadagna prima di rischiare soldi tuoi.'],
    ['Oggi', 'Il numero grande è quanto vale adesso il capitale finto. Verde vuol dire guadagno, rosso perdita.'],
    ['Strategie', 'I modi diversi con cui prova a guadagnare. Chi va bene riceve più soldi, chi va male si ferma.'],
    ['Investimenti', 'Quello che tiene in questo momento. «Punta al rialzo» guadagna se il prezzo sale, «punta al ribasso» se scende.'],
    ['Attività', 'Tutto quello che ha fatto. Tocca una riga per sapere perché.'],
    ['Protezioni', 'Se perde troppo in un giorno vende tutto e si ferma da solo, senza chiederti niente.'],
    ['Ferma tutto', 'Il pulsante rosso. Usalo solo se vuoi chiudere tutto subito: per ripartire serve il computer dove gira il desk.']];
  return <dl className="guide">{rows.map(([t, d]) => <div key={t}><dt>{t}</dt><dd>{d}</dd></div>)}</dl>;
}
function Keys() {
  const rows: [string[], string][] = [[['1', '7'], 'Dalla prima all\'ultima pagina'], [['/'], 'Cerca nella pagina'], [['up', 'down'], 'Scorrono la tabella'], [['enter'], 'Apre la riga'], [['esc'], 'Chiude il dettaglio'], [['?'], 'Mostra queste scorciatoie']];
  return <dl className="keys">{rows.map(([k, t]) => <div key={t}><dt>{k.map((x, i) => <span key={x}>{i > 0 && x === '7' && 'a '}<Kbd keys={x} size="md" /></span>)}</dt><dd>{t}</dd></div>)}</dl>;
}

/** Una finestra sul PC, un foglio che segue il dito sull'iPhone. */
function Sheet({ d }: { d: Detail | null }) {
  const last = useRef<Detail | null>(null), key = R.item ? `${R.item.kind}:${R.item.id}` : '', was = useRef(''), x = d || last.current;      // mentre esce mostra ancora quello che c'era
  useEffect(() => { if (d) last.current = d; });
  useEffect(() => { if (key && was.current && was.current !== key) { document.querySelector('.ui-dlgc[open] .ui-dlgc__body')?.scrollTo(0, 0); document.querySelector<HTMLElement>('.ui-dlgc[open] [data-autofocus]')?.focus({ preventScroll: true }); } was.current = key; }, [key]);
  const drag = (e: PointerEvent<HTMLElement>) => {
    const t = e.target as Element, panel = t.closest<HTMLElement>('.ui-dlgc__panel');
    if (!panel || !t.closest('.ui-dlgc__head') || t.closest('button') || panel.getBoundingClientRect().bottom < innerHeight - 1) return;
    const y0 = e.clientY; let y = 0, v = 0, at = e.timeStamp;
    const move = (m: globalThis.PointerEvent) => { const n = Math.max(0, m.clientY - y0); v = (n - y) / Math.max(1, m.timeStamp - at); y = n; at = m.timeStamp; panel.style.setProperty('--drag', y + 'px'); };
    const up = () => { delete panel.dataset.held; removeEventListener('pointermove', move); removeEventListener('pointerup', up); removeEventListener('pointercancel', up); if (y > 130 || v > .55) close(); else panel.style.setProperty('--drag', '0px'); };
    panel.dataset.held = ''; addEventListener('pointermove', move); addEventListener('pointerup', up); addEventListener('pointercancel', up);
  };
  return <Dialog open={!!d} onOpenChange={v => { if (!v) close(); }} className="sheet" closeLabel="Chiudi" onPointerDownCapture={drag} description={x?.sub} title={<>
    {R.depth > 1 && <button type="button" className="ui-dlgc__close back" aria-label="Indietro" onClick={back}><Icon name="back" /></button>}<span data-autofocus tabIndex={-1}>{x?.title}</span></>}>
    <Inside value={true}><div className="detail" key={key || 'chiuso'}>{x?.body}</div></Inside></Dialog>;
}

function Bell() {
  const n = unread();
  return <span className="bell"><IconButton icon={<Icon name="bell" />} label={n ? `Avvisi, ${n} da leggere` : 'Avvisi'} onClick={() => go('avvisi')} />{n > 0 && <b aria-hidden="true">{n > 9 ? '9+' : n}</b>}</span>;
}

// ------------------------------------------------------------------ iPhone
function Phone({ view, dialog }: { view: ReactNode; dialog: Detail | null }) {
  const p = R.page, sub = p === 'avvisi' || p === 'impostazioni', at = p === 'ricerca' ? 'strategie' : p;
  return <div className="phone">
    <main id="contenuto" key={p}>
      {sub ? <header className="top"><button type="button" className="return" onClick={() => p === 'impostazioni' && history.state?.depth === 0 && history.length > 1 ? back() : go(R.from)}><Icon name="back" />{p === 'impostazioni' ? 'Avvisi' : TITLES[R.from]}</button>
        {p === 'avvisi' && <IconButton icon={<Icon name="gear" />} label="Impostazioni" onClick={() => go('impostazioni')} />}</header>
        : <header className="top"><State /><Bell /></header>}
      {p !== 'oggi' && <h1 className="title">{p === 'ricerca' ? 'Strategie' : TITLES[p]}</h1>}
      {(p === 'strategie' || p === 'ricerca') && <Pick name="Strategie" full options={[{ value: 'strategie', label: 'In uso' }, { value: 'ricerca', label: 'Idee provate' }]} value={p} onChange={v => go(v as Page)} />}
      {!sub && <Urgent />}
      {view}
    </main>
    <nav className="bar" aria-label="Sezioni">
      <div className="glass tabs">{MAIN.map(([k, icon]) => <button key={k} type="button" aria-current={at === k ? 'page' : undefined} onClick={() => go(k)}><Icon name={icon} />{TITLES[k]}</button>)}</div>
      <button type="button" className="glass halt" aria-label="Ferma tutto" onClick={() => open('stop')}><Icon name="stop" /></button>
    </nav>
    <Sheet d={dialog} />
  </div>;
}

// ------------------------------------------------------------------ PC
function Menu() {
  const o = S.D.ora, n = unread(), counts: Partial<Record<Page, ReactNode>> = { posizioni: o?.positions.length || null, avvisi: n > 0 ? <Badge tone="danger" count={n} max={99} /> : null };
  const item = ([k, icon]: Tab) => <li key={k}><button type="button" aria-current={R.page === k ? 'page' : undefined} onClick={() => go(k)}><Icon name={icon} /><span>{TITLES[k]}</span>{counts[k] != null && <em>{counts[k]}</em>}</button></li>;
  return <nav className="menu" aria-label="Sezioni">
    <header><img src="icons/192.png" alt="" width={28} height={28} /><b>Desk</b></header><State />
    <ul>{MAIN.map(item)}</ul><ul>{MORE.map(item)}</ul>
    <footer><Act variant="ghost" icon={<Icon name="keys" />} onClick={() => open('tasti')}>Scorciatoie</Act><Act variant="destructive" icon={<Icon name="stop" />} className="halt" onClick={() => open('stop')}>Ferma tutto</Act></footer>
  </nav>;
}
function Inspector({ d, docked }: { d: Detail | null; docked: boolean }) {
  const key = R.item ? `${R.item.kind}:${R.item.id}` : '', body = useRef<HTMLDivElement>(null);
  useEffect(() => { body.current?.scrollTo(0, 0); }, [key]);
  if (!d && !docked) return null;
  return <aside className="inspector" aria-label={d ? 'Dettaglio' : 'Ultime operazioni'}>{d ? <>
    <header>{R.depth > 1 && <IconButton icon={<Icon name="back" />} label="Indietro" onClick={back} />}<div aria-live="polite"><h2>{d.title}</h2>{d.sub && <p>{d.sub}</p>}</div><IconButton icon={<Icon name="close" />} label="Chiudi il dettaglio" onClick={close} /></header>
    <div className="scroll" ref={body} key="dettaglio"><Inside value={true}><div className="detail" key={key}>{d.body}</div></Inside></div></>
    : <><header><div><h2>Ultime operazioni</h2></div><More onClick={() => { filter({ log: '' }); go('registro'); }}>Vedi tutte</More></header><div className="scroll" ref={body} key="ultime"><List empty="Ancora nessuna operazione">{latest(24).map(e => <Choice key={e.id} e={e} />)}</List></div></>}</aside>;
}
function Desktop({ view, dialog, d, docked }: { view: ReactNode; dialog: Detail | null; d: Detail | null; docked: boolean }) {
  const p = R.page, find = p === 'posizioni' ? <Find what="Cerca un investimento" value={F.find} onChange={find => filter({ find })} /> : p === 'registro' ? <Find what="Cerca un'attività" value={F.logFind} onChange={logFind => filter({ logFind, shown: 60 })} /> : null;
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement, typing = t.matches?.('input:not([type=range]), textarea, select');
      if (e.key === 'Escape' && R.item && !e.defaultPrevented && !document.querySelector('dialog[open]') && !(typing && (t as HTMLInputElement).value)) { close(); return; }
      if (typing || e.metaKey || e.ctrlKey || e.altKey || document.querySelector('dialog[open]')) return;
      const n = +e.key - 1, to = [...MAIN, ...MORE][n];
      if (to) go(to[0]); else if (e.key === '?') open('tasti'); else if (e.key === '/') { const f = document.querySelector<HTMLInputElement>('[data-search]'); if (f) { e.preventDefault(); f.focus(); f.select(); } }
    };
    document.addEventListener('keydown', key); return () => document.removeEventListener('keydown', key);
  }, []);
  return <div className="pc" data-docked={docked || undefined} data-open={!!d || undefined}>
    <a className="skip" href="#contenuto" onClick={e => { e.preventDefault(); document.getElementById('contenuto')!.focus(); }}>Vai al contenuto</a>
    <Menu />
    <main id="contenuto" tabIndex={-1} key={p}><header className="head"><h1>{TITLES[p]}</h1>{find}</header><div className="page"><Urgent />{view}</div></main>
    <Inspector d={d} docked={docked} /><Sheet d={dialog} />
  </div>;
}

// ------------------------------------------------------------------ tutto insieme
function Toast() {
  const ref = useRef<HTMLDivElement>(null), t = S.toast;
  useEffect(() => { const n = ref.current; if (!n || !('showPopover' in n)) return; if (n.matches(':popover-open')) n.hidePopover(); if (t) n.showPopover(); }, [t?.id]);      // sopra a tutto, anche a un foglio aperto
  return <div ref={ref} className="toast" popover="manual" role="status" data-on={!!t || undefined}>{t?.text}</div>;
}
export function App() {
  useDesk();
  const wide = useMedia('(min-width: 1000px) and (min-height: 480px)'), docked = useMedia('(min-width: 1280px)') && !(R.page === 'registro' && !R.item), dark = useMedia('(prefers-color-scheme: dark)'), on = linked(), o = S.D.ora, h = on && o ? health() : null;
  useEffect(() => { const d = document.documentElement.dataset; d.theme = dark ? 'dark' : 'light'; d.layout = wide && on ? 'pc' : 'phone'; }, [dark, wide, on]);
  useEffect(() => { document.documentElement.dataset.look = o?.kill ? 'crit' : h?.old ? 'old' : 'live'; });
  useEffect(() => { document.title = !on || !o ? 'Desk' : o.kill ? 'Bloccato, Desk' : h?.old ? `${h.t}, Desk` : `${usd(o.equity)} (${pct(o.day_pnl / (o.equity - o.day_pnl || 1), 2, true)}), Desk`; });
  if (!on) return <><Start /><Toast /></>;
  const it = R.item, own = it && Object.hasOwn(WINDOWS, it.kind) ? WINDOWS[it.kind]() : null, d = own ? null : detail(it), View = VIEWS[R.page], view = <View feed={docked} />;
  return <Wide value={wide}>{wide ? <Desktop view={view} dialog={own} d={d} docked={docked} /> : <Phone view={view} dialog={own || d} />}<Toast /></Wide>;
}
