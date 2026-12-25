// I grafici. Uno solo, con assi veri.
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react';
import { clock, date, daynum, moment, usd } from '../core/format';
import { hue, lately } from '../core/read';
import { css } from './kit';

export type Line = { id: string; v: (number | null)[]; c?: string; away?: boolean };

function useWidth() {
  const ref = useRef<HTMLDivElement>(null), [w, set] = useState(0);
  useLayoutEffect(() => {
    const n = ref.current!, o = new ResizeObserver(([e]) => set(Math.round(e.contentRect.width)));
    set(Math.round(n.clientWidth)); o.observe(n); return () => o.disconnect();
  }, []);
  return [ref, w] as const;
}
/** Tacche a numeri tondi: il passo più largo che ne lascia almeno n. */
function ticks(lo: number, hi: number, n: number) {
  const first = 10 ** Math.floor(Math.log10(hi - lo || 1));
  for (let e = first; ; e /= 10) for (const k of [5, 2.5, 2, 1]) {
    const step = k * e, a = Math.ceil(lo / step - 1e-9), b = Math.floor(hi / step + 1e-9);
    if (b - a + 1 >= n) return { step, out: Array.from({ length: b - a + 1 }, (_, i) => +((a + i) * step).toPrecision(12)) };
  }
}
const STEPS = [300, 600, 900, 1800, 3600, 7200, 10800, 14400, 21600, 43200, 86400, 172800];
/** Tacche del tempo a ore tonde, nell'ora di chi legge. */
function hours(a: number, b: number, n: number) {
  const step = STEPS.find(s => (b - a) / s <= n) ?? 172800, d = date(a), midnight = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() / 1000, out: [number, string][] = [];
  for (let t = midnight + Math.ceil((a - midnight) / step) * step; t <= b; t += step) {
    const day = step >= 86400 || date(t).getHours() + date(t).getMinutes() === 0;
    out.push([t, day ? date(t).toLocaleDateString('it-IT', { weekday: 'short', day: 'numeric' }) : clock(t)]);
  }
  return out;
}

export function Chart({ t, lines, base = null, area, fmt = usd, height, live, name, note, onAt }: {
  t: number[]; lines: Line[]; base?: number | null; area?: boolean; fmt?: (v: number, d?: number) => string; height: number; live?: boolean; name: string;
  /** Cosa scrivere nel riquadro quando si indica un momento, oltre all'ora */ note?: (i: number) => ReactNode; onAt?: (i: number | null) => void;
}) {
  const [ref, w] = useWidth(), [at, setAt] = useState<number | null>(null), [said, say] = useState(''), clip = useId(), held = useRef(false);
  const i = at == null ? null : Math.min(at, t.length - 1);
  const point = (k: number | null) => { if (k !== i) { setAt(k); onAt?.(k); } };
  useEffect(() => { const off = (e: Event) => { if (!ref.current?.contains(e.target as Node)) point(null); }; document.addEventListener('pointerdown', off); return () => document.removeEventListener('pointerdown', off); });

  const a = t[0] ?? 0, b = t.at(-1) ?? 1, span = b - a || 1;
  const dom = useMemo(() => {
    let lo = base ?? Infinity, hi = base ?? -Infinity;
    for (const l of lines) for (const v of l.v) if (v != null) { if (v < lo) lo = v; if (v > hi) hi = v; }
    if (!isFinite(lo)) { lo = 0; hi = 1; }
    const pad = (hi - lo) * .09 || Math.max(1, Math.abs(hi) * .0005);
    return { lo: lo - pad, hi: hi + pad, low: lo, top: hi };
  }, [t, lines, base]);
  const axis = ticks(dom.lo, dom.hi, height > 240 ? 4 : 3), dec = axis.step % 1 ? 2 : 0, tags = axis.out.map(v => fmt(v, dec)), gutter = Math.max(...tags.map(s => s.length), 4) * 6.7 + 12;
  const W = Math.max(0, w - gutter), top = 10, H = height - top, foot = 24, all = height + foot;
  const X = (x: number) => (x - a) / span * W, Y = (v: number) => top + H - (v - dom.lo) / (dom.hi - dom.lo) * H, y0 = base == null ? null : Y(base);

  const draw = useMemo(() => {
    if (!W) return [];
    const gap = Math.max(300, 3 * span / t.length);
    return lines.map(l => {
      const runs: number[][] = [], holes: string[] = []; let run: number[] = [];
      l.v.forEach((v, j) => {
        if (v == null) return;
        const z = run.at(-1);
        if (z != null && t[j] - t[z] > gap) { holes.push(`M${X(t[z]).toFixed(1)} ${Y(l.v[z]!).toFixed(1)}L${X(t[j]).toFixed(1)} ${Y(v).toFixed(1)}`); runs.push(run); run = []; }
        run.push(j);
      });
      if (run.length) runs.push(run);
      const pts = (r: number[]) => r.map(j => `${X(t[j]).toFixed(1)} ${Y(l.v[j]!).toFixed(1)}`).join('L');
      return { ...l, d: runs.map(r => 'M' + pts(r) + (r.length === 1 ? 'h.1' : '')).join(''), holes: holes.join(''),
        fill: area && y0 != null ? runs.filter(r => r.length > 1).map(r => `M${X(t[r[0]]).toFixed(1)} ${y0}L${pts(r)}L${X(t[r.at(-1)!]).toFixed(1)} ${y0}Z`).join('') : '' };
    });
  }, [t, lines, W, height, base, area]);

  const find = (e: PointerEvent<HTMLDivElement>) => {
    const r = ref.current!.getBoundingClientRect(), x = a + Math.min(1, Math.max(0, (e.clientX - r.left) / (W || 1))) * span;
    let k = t.findIndex(v => v >= x); if (k > 0 && x - t[k - 1] < t[k] - x) k--;
    point(k < 0 ? t.length - 1 : k);
  };
  const key = (e: KeyboardEvent) => {
    const step = e.shiftKey ? 10 : 1, k = e.key === 'ArrowLeft' ? Math.max(0, (i ?? t.length - 1) - step) : e.key === 'ArrowRight' ? Math.min(t.length - 1, (i ?? t.length - 1) + step) : e.key === 'Home' ? 0 : e.key === 'End' ? t.length - 1 : null;
    if (e.key === 'Escape' && i != null) { point(null); e.stopPropagation(); } else if (k != null && t.length) { e.preventDefault(); e.stopPropagation(); point(k); say(`${moment(t[k])}: ${lines.length === 1 && lines[0].v[k] != null ? fmt(lines[0].v[k]!, 2) : ''}`); }
  };
  const x = i == null ? 0 : X(t[i]), end = lines.length === 1 && t.length > 0 ? lines[0].v.at(-1) : null;

  return <div ref={ref} className="chart" role="group" tabIndex={t.length ? 0 : undefined} style={{ height: all }} aria-label={t.length ? `${name}, da ${moment(a)} a ${moment(b)}: minimo ${fmt(dom.low, dec)}, massimo ${fmt(dom.top, dec)}. Con le frecce si scorre nel tempo` : name}
    onPointerDown={e => { if (e.pointerType !== 'mouse') held.current = true; find(e); }} onPointerMove={e => { if (e.pointerType === 'mouse' || held.current) find(e); }}
    onPointerUp={e => { if (e.pointerType !== 'mouse') { held.current = false; point(null); } }} onPointerCancel={() => { held.current = false; point(null); }} onPointerLeave={e => { if (e.pointerType === 'mouse') point(null); }}
    onBlur={() => point(null)} onKeyDown={key}>
    {W > 0 && <svg width={w} height={all} aria-hidden="true">
      {area && y0 != null && <defs><clipPath id={clip + 'a'}><rect width={W} height={Math.max(0, y0)} /></clipPath><clipPath id={clip + 'b'}><rect y={y0} width={W} height={Math.max(0, height - y0)} /></clipPath></defs>}
      {axis.out.map((v, k) => <g key={v} className="grid"><path d={`M0 ${Y(v).toFixed(1)}H${W}`} /><text x={W + 8} y={Y(v) + 4}>{tags[k]}</text></g>)}
      {t.length > 1 && hours(a, b, Math.max(2, Math.floor(W / 66))).map(([s, l]) => { const p = X(s); return p < 14 || p > W - 14 ? null : <text key={s} className="hour" x={p} y={all - 5}>{l}</text>; })}
      {draw.map(l => l.fill && <g key={l.id}><path className="up" d={l.fill} clipPath={`url(#${clip}a)`} /><path className="down" d={l.fill} clipPath={`url(#${clip}b)`} /></g>)}
      {y0 != null && t.length > 0 && <path className="base" d={`M0 ${y0.toFixed(1)}H${W}`} />}
      {draw.map(l => <g key={l.id} className="line" data-away={l.away || undefined} style={l.c ? css({ '--c': l.c }) : undefined}>{l.holes && <path className="hole" d={l.holes} />}<path d={l.d} /></g>)}
      {i != null && <path className="hair" d={`M${x.toFixed(1)} 0V${height}`} />}
      {lines.map(l => { const v = i == null ? l.id === lines[0].id ? end : null : l.v[i]; return !l.away && v != null && (i != null || lines.length === 1) && <circle key={l.id} className="tip" data-live={live && i == null || undefined} cx={i == null ? X(b) : x} cy={Y(v)} r={4.5} style={l.c ? css({ '--c': l.c }) : undefined} />; })}
    </svg>}
    {i != null && W > 0 && <div className="bubble" style={{ left: Math.min(Math.max(0, x - 88), Math.max(0, W - 176)) }}><b>{span > 80000 && daynum(t[i]) !== daynum(b) ? date(t[i]).toLocaleDateString('it-IT', { weekday: 'short', day: 'numeric', month: 'short' }) + ', ' : ''}{clock(t[i])}</b>{note?.(i)}</div>}
    <span className="hush" aria-live="polite">{said}</span>
  </div>;
}

/** Le ultime 24 ore di una strategia, in piccolo. */
export function Spark({ s, w = 72, h = 26 }: { s: string; w?: number; h?: number }) {
  const v = lately(s)?.v.filter(x => x != null) as number[] | undefined;
  if (!v || v.length < 3) return <svg className="spark" width={w} height={h} aria-hidden="true" />;
  const lo = Math.min(...v), hi = Math.max(...v) - lo;
  return <svg className="spark" width={w} height={h} viewBox={`0 0 ${w} ${h}`} style={css({ '--c': hue(s) })} aria-hidden="true"><path d={'M' + v.map((y, i) => `${(1 + i / (v.length - 1) * (w - 2)).toFixed(1)} ${(hi ? h - 3 - (y - lo) / hi * (h - 6) : h / 2).toFixed(1)}`).join('L')} /></svg>;
}
