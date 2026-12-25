// Le tabelle del PC: si ordinano dalle intestazioni, si scorrono con le frecce, e il totale in fondo è sempre quello delle righe che si vedono.
import { useRef, type KeyboardEvent, type ReactNode } from 'react';
import { P, prefer } from '../core/prefs';
import { Icon } from './icons';

export type Col<T> = {
  id: string; head: string; cell: (x: T) => ReactNode; /** Il valore con cui si ordina: senza, la colonna non si ordina */ by?: (x: T) => number | string | null | undefined; num?: boolean; foot?: ReactNode;
  /** Sotto questa larghezza della pagina la colonna si toglie: 1 per prima, 3 per ultima */ drop?: 1 | 2 | 3;
};
export function Table<T>({ id, name, cols, rows, keyOf, open, on, start, empty }: {
  id: string; name: string; cols: Col<T>[]; rows: T[]; keyOf: (x: T) => string; open: (x: T) => void; on?: (x: T) => boolean; start: [string, 1 | -1]; empty: ReactNode;
}) {
  const [col, dir] = P.tables[id] || start, by = cols.find(c => c.id === col)?.by, body = useRef<HTMLTableSectionElement>(null);
  const sorted = by ? [...rows].sort((a, b) => { const x = by(a), y = by(b); return x == null ? 1 : y == null ? -1 : (typeof x === 'string' ? x.localeCompare(y as string, 'it') : x - (y as number)) * dir; }) : rows;
  const sort = (c: Col<T>) => prefer({ tables: { ...P.tables, [id]: [c.id, col === c.id ? -dir as 1 | -1 : c.num ? -1 : 1] } });
  const key = (e: KeyboardEvent) => {
    const step = e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : 0, all = [...body.current!.querySelectorAll<HTMLButtonElement>('button.open')], k = all.indexOf(document.activeElement as HTMLButtonElement);
    if (!step || k < 0) return;
    e.preventDefault(); const n = all[Math.min(all.length - 1, Math.max(0, k + step))]; n.focus(); n.scrollIntoView({ block: 'nearest' }); if (n !== all[k] && sorted.some(x => on?.(x))) n.click();
  };
  if (!rows.length) return <p className="empty">{empty}</p>;
  return <div className="sheetwrap"><table className="grid">
    <caption className="hush">{name}</caption>
    <thead><tr>{cols.map(c => <th key={c.id} scope="col" data-num={c.num || undefined} data-drop={c.drop} aria-sort={c.by && c.id === col ? dir > 0 ? 'ascending' : 'descending' : undefined}>
      {c.by ? <button type="button" onClick={() => sort(c)}>{c.head}<Icon name={c.id === col && dir > 0 ? 'rise' : 'fall'} /></button> : c.head}</th>)}</tr></thead>
    <tbody ref={body} onKeyDown={key}>{sorted.map(x => <tr key={keyOf(x)} data-on={on?.(x) || undefined} onClick={() => { if (!getSelection()?.toString()) open(x); }}>
      {cols.map((c, i) => i ? <td key={c.id} data-num={c.num || undefined} data-drop={c.drop}>{c.cell(x)}</td>
        : <th key={c.id} scope="row"><button type="button" className="open" aria-current={on?.(x) || undefined} onClick={e => { e.stopPropagation(); open(x); }}>{c.cell(x)}</button></th>)}</tr>)}</tbody>
    {cols.some(c => c.foot != null) && <tfoot><tr>{cols.map((c, i) => i ? <td key={c.id} data-num={c.num || undefined} data-drop={c.drop}>{c.foot}</td> : <th key={c.id} scope="row">{c.foot}</th>)}</tr></tfoot>}
  </table></div>;
}
