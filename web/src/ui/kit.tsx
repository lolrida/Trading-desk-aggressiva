// I pezzi con cui sono fatte le pagine. Pulsanti, interruttori, finestre e segnali di stato sono di affectUI; il resto è qui.
import { Children, createContext, useContext, useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { Badge } from '../affectui/badge-clean';
import { Button, type ButtonProps } from '../affectui/button-clean';
import { SegmentedControl, type SegmentOption } from '../affectui/segmented-control-clean';
import { health } from '../core/desk';
import { tone, usd } from '../core/format';
import { hue, paper } from '../core/read';
import { open } from '../core/route';
import { Icon, type IconName } from './icons';

export const css = (x: Record<string, string | number>) => x as CSSProperties;

/** Vero sul PC, dove c'è posto per l'elenco e il dettaglio insieme. */
export const Wide = createContext(false);
export const useWide = () => useContext(Wide);
/** Vero dentro un dettaglio: quello che si apre da lì ci si mette sopra, e si può tornare indietro. */
export const Inside = createContext(false);
export const useOpen = () => { const inside = useContext(Inside); return (kind: string, id = '') => open(kind, id, inside); };

export function useMedia(q: string) {
  const [on, set] = useState(() => matchMedia(q).matches);
  useEffect(() => { const m = matchMedia(q), f = () => set(m.matches); f(); m.addEventListener('change', f); return () => m.removeEventListener('change', f); }, [q]);
  return on;
}

// ------------------------------------------------------------------ testo
export const Money = ({ x, d = 2, plus = true, className = '' }: { x: number | null | undefined; d?: number; plus?: boolean; className?: string }) => <span className={`${tone(x, d)} ${className}`}>{usd(x, d, plus)}</span>;
export const Swatch = ({ s, line }: { s: string; line?: boolean }) => <i className="swatch" data-line={line || undefined} style={css({ '--c': hue(s) })} aria-hidden="true" />;

/** Il capitale: le cifre che cambiano si vedono cambiare. */
export function Digits({ text, still }: { text: string; still: boolean }) {
  const was = useRef(text), old = was.current;
  useEffect(() => { was.current = text; });
  const cut = text.lastIndexOf(','), put = (ch: string, i: number) => { const p = text.length - i, fresh = !still && old[old.length - p] !== ch; return <span key={fresh || !still ? `${p}:${ch}` : p} className={fresh ? 'fresh' : undefined}>{ch}</span>; };
  return <><span aria-hidden="true">{[...text.slice(0, cut)].map(put)}</span><small aria-hidden="true">{[...text.slice(cut)].map((ch, i) => put(ch, i + cut))}</small></>;
}

// ------------------------------------------------------------------ sezioni e righe
export function Section({ title, side, children, className = '' }: { title: ReactNode; side?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={'sect ' + className}><header><h2>{title}</h2>{side}</header>{children}</section>;
}
export const More = ({ onClick, children }: { onClick: () => void; children: ReactNode }) => <button type="button" className="more" onClick={onClick}>{children}</button>;
export function List({ children, empty, className = '' }: { children: ReactNode; empty?: ReactNode; className?: string }) {
  const all = Children.toArray(children);
  return all.length ? <ul className={'list ' + className}>{all.map((x, i) => <li key={(x as any).key ?? i}>{x}</li>)}</ul> : empty ? <p className="empty">{empty}</p> : null;
}
export type RowProps = {
  mark?: ReactNode; title: ReactNode; sub?: ReactNode; chart?: ReactNode; value?: ReactNode; note?: ReactNode; go?: () => void; wrap?: boolean; end?: ReactNode; on?: boolean;
};
/** Una riga: segno, titolo e spiegazione a sinistra, valore a destra. Se porta da qualche parte è un pulsante. */
export function Row({ mark, title, sub, chart, value, note, go, wrap, end, on }: RowProps) {
  const inner = <>
    {mark}
    <span className="what" data-wrap={wrap || undefined}><b>{title}</b>{sub && <span>{sub}</span>}</span>
    {chart}
    {(value != null || note != null) && <span className="end">{value != null && <b>{value}</b>}{note != null && <span>{note}</span>}</span>}
    {end}
  </>;
  return go ? <button type="button" className="row" onClick={go} aria-current={on || undefined}>{inner}</button> : <div className="row">{inner}</div>;
}
export const Mark = ({ icon, tone = '' }: { icon: IconName; tone?: string }) => <span className={'mark ' + tone}><Icon name={icon} /></span>;

export const Facts = ({ children }: { children: ReactNode }) => <dl className="facts">{children}</dl>;
export const Fact = ({ of, children, wide }: { of: string; children: ReactNode; wide?: boolean }) => children == null || children === '' || children === false ? null : <div data-wide={wide || undefined}><dt>{of}</dt><dd>{children}</dd></div>;

/** Quello che serve solo a chi conosce il mestiere: resta chiuso finché non lo si chiede. */
export const Tech = ({ children }: { children: ReactNode }) => <details className="tech"><summary><Icon name="next" />Dettagli tecnici</summary><div>{children}</div></details>;

/** Quanto manca a un limite. Il numero è sempre scritto accanto: il colore da solo non dice niente. */
export function Meter({ v, max, name, text }: { v: number; max: number; name: string; text: string }) {
  const r = Math.max(0, Math.min(1, v / (max || 1)));
  return <div className="meter" role="meter" aria-label={name} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(r * 100)} aria-valuetext={text} data-tone={r > .75 ? 'bad' : r > .5 ? 'warn' : undefined}><i style={css({ '--v': r })} /></div>;
}

export function Notice({ tone = '', icon, title, children, actions }: { tone?: '' | 'warn' | 'crit'; icon: IconName; title: string; children?: ReactNode; actions?: ReactNode }) {
  return <section className={'notice ' + tone}><Mark icon={icon} tone={tone} /><div><h2>{title}</h2>{children && <p>{children}</p>}{actions && <div className="acts">{actions}</div>}</div></section>;
}

// ------------------------------------------------------------------ comandi
/** I pulsanti di affectUI, della misura che serve al dito o al mouse (vedi pezzi.css). */
export const Act = ({ className = '', variant = 'secondary', ...x }: ButtonProps & { 'data-wide'?: boolean }) => <Button className={'act ' + className} variant={variant} size="lg" {...x} />;
export function Pick<T extends string>({ options, value, onChange, name, full, chips }: { options: readonly SegmentOption<T>[]; value: T; onChange: (v: T) => void; name: string; full?: boolean; chips?: boolean }) {
  return <SegmentedControl options={options as SegmentOption<T>[]} value={value} onChange={onChange} aria-label={name} fullWidth={full} variant={chips ? 'buttons' : 'tray'} className={chips ? 'chips' : 'pick'} />;
}

/** Come sta il desk, in una riga. «Soldi finti» lo dice il desk: se un giorno non fosse più vero, qui si deve vedere. */
export function State() {
  const h = health(), sim = paper();
  return <p className="state" role="status"><i className={`dot ${h.c}`} data-live={h.live || undefined} aria-hidden="true" /><span>{h.t}</span><Badge tone={sim ? 'neutral' : 'danger'} size="md">{sim ? 'Soldi finti' : 'Soldi veri'}</Badge></p>;
}
