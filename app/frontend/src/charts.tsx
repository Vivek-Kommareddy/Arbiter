import { ReactNode, useId, useLayoutEffect, useRef, useState } from "react";
import { VERDICTS, VERDICT_ORDER, pct } from "./api";

/* Charts are plain SVG. One axis each; text wears text ink; every mark has a hover tooltip;
   fills are separated by a 2px gap; data ends are rounded.
   The liquid look: areas and bars are filled with a gradient of their own colour, lines glow and are wiped in
   from the left on mount, bars rise from the baseline, and the newest point of a line carries a soft halo.
   All of it is transform and opacity, and stands still under prefers-reduced-motion. */

/* a bar with a rounded top and a square foot */
const topRound = (x: number, y: number, w: number, h: number, r: number) => {
  const q = Math.max(0, Math.min(r, w / 2, h));
  return `M${x},${y + h}V${y + q}Q${x},${y} ${x + q},${y}H${x + w - q}Q${x + w},${y} ${x + w},${y + q}V${y + h}Z`;
};
/* a smooth line through the points that never overshoots them (monotone cubic) */
function smooth(p: { x: number; y: number }[]) {
  const n = p.length;
  if (n < 3) return p.map((q, i) => `${i ? "L" : "M"}${q.x.toFixed(1)},${q.y.toFixed(1)}`).join(" ");
  const dx: number[] = [], m: number[] = [], t: number[] = new Array(n);
  for (let i = 0; i < n - 1; i++) { dx.push(p[i + 1].x - p[i].x); m.push((p[i + 1].y - p[i].y) / (dx[i] || 1)); }
  t[0] = m[0]; t[n - 1] = m[n - 2];
  for (let i = 1; i < n - 1; i++) t[i] = m[i - 1] * m[i] <= 0 ? 0 : (3 * (dx[i - 1] + dx[i])) / ((2 * dx[i] + dx[i - 1]) / m[i - 1] + (dx[i] + 2 * dx[i - 1]) / m[i]);
  let d = `M${p[0].x.toFixed(1)},${p[0].y.toFixed(1)}`;
  for (let i = 0; i < n - 1; i++) d += ` C${(p[i].x + dx[i] / 3).toFixed(1)},${(p[i].y + (t[i] * dx[i]) / 3).toFixed(1)} ${(p[i + 1].x - dx[i] / 3).toFixed(1)},${(p[i + 1].y - (t[i + 1] * dx[i]) / 3).toFixed(1)} ${p[i + 1].x.toFixed(1)},${p[i + 1].y.toFixed(1)}`;
  return d;
}
/* gradient for a vertical bar of one colour: bright at the top, thinning toward the foot */
const BarFill = ({ id, color }: { id: string; color: string }) => (
  <linearGradient id={id} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={color} /><stop offset="1" stopColor={color} stopOpacity="0.5" /></linearGradient>
);
/* the newest point of a line: a halo that breathes, a ring, a bright core */
const Head = ({ x, y, color }: { x: number; y: number; color: string }) => (
  <g className="late" style={{ "--gc": color } as any}><circle className="head-halo" cx={x} cy={y} r="5" fill={color} /><circle className="glow" cx={x} cy={y} r="4.5" fill={color} stroke="var(--knock)" strokeWidth="1.5" /><circle cx={x} cy={y} r="1.6" fill="#fff" /></g>
);

/* Charts are drawn at the real pixel width of their container, so axis text stays one size wherever the chart
   sits. Below `floor` the drawing is scaled down instead, so marks never collide in a narrow card. */
function useTip(floor = 460) {
  const [tip, setTip] = useState<{ x: number; y: number; body: ReactNode } | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(720);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const read = () => { const n = Math.round(el.clientWidth); if (n > 0) setW((o) => (Math.abs(o - n) > 1 ? n : o)); };
    read();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(read) : null;
    ro?.observe(el);
    return () => ro?.disconnect();
  }, [ref.current]);   // eslint-disable-line
  const show = (e: React.MouseEvent, body: ReactNode) => {
    const r = ref.current!.getBoundingClientRect();
    setTip({ x: Math.max(70, Math.min(r.width - 70, e.clientX - r.left)), y: e.clientY - r.top, body });
  };
  return { tip, ref, show, hide: () => setTip(null), w: Math.max(floor, w) };
}
const Tip = ({ tip }: { tip: any }) => (tip ? <div className="tip" style={{ left: tip.x, top: tip.y }}>{tip.body}</div> : null);
const shortDate = (d: string) => new Date(d + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });

/* Change over time: a single line with a soft area and a crosshair. */
export function TrendLine({ data, height = 220 }: { data: { date: string; satisfaction: number | null; turns: number; up: number; down: number }[]; height?: number }) {
  const { tip, ref, show, hide, w: CW } = useTip();
  const [hover, setHover] = useState<number | null>(null);
  const id = useId();
  const W = CW, H = height, L = 40, R = 14, T = 12, B = 26;
  const pts = data.map((d, i) => ({ ...d, i })).filter((d) => d.satisfaction != null);
  if (pts.length < 2) return <div className="empty">Not enough scored turns yet.</div>;
  const x = (i: number) => L + (i / (data.length - 1)) * (W - L - R);
  const y = (v: number) => T + (1 - v) * (H - T - B);
  const line = smooth(pts.map((p) => ({ x: x(p.i), y: y(p.satisfaction!) })));
  const area = `${line} L${x(pts[pts.length - 1].i)},${H - B} L${x(pts[0].i)},${H - B} Z`;
  const end = pts[pts.length - 1];
  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const i = Math.round((((e.clientX - r.left) / r.width) * W - L) / ((W - L - R) / (data.length - 1)));
    const near = pts.reduce((a, b) => (Math.abs(b.i - i) < Math.abs(a.i - i) ? b : a));
    setHover(near.i);
    show(e, <div><b>{shortDate(near.date)}</b><div className="k"><i className="sw" style={{ background: "var(--s1)" }} />Satisfaction {pct(near.satisfaction, 0)}</div><div className="faint">{near.turns} turns · {near.up} up · {near.down} down</div></div>);
  };
  const h = hover != null ? data[hover] : null;
  return (
    <div className="chart" ref={ref}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Satisfaction estimate per day over the last thirty days" onMouseMove={onMove} onMouseLeave={() => { hide(); setHover(null); }}>
        <defs>
          <linearGradient id={id} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="var(--s1)" stopOpacity="0.5" /><stop offset="0.55" stopColor="var(--s1)" stopOpacity="0.14" /><stop offset="1" stopColor="var(--s1)" stopOpacity="0" /></linearGradient>
          <linearGradient id={id + "l"} x1="0" y1="0" x2="1" y2="0"><stop offset="0" stopColor="var(--s1)" stopOpacity="0.55" /><stop offset="0.5" stopColor="var(--s1)" /><stop offset="1" stopColor="var(--accent-2)" /></linearGradient>
          <clipPath id={id + "c"}><rect className="wipe" x="0" y={-20} width={W + 20} height={H + 40} /></clipPath>
        </defs>
        {[0, 0.25, 0.5, 0.75, 1].map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={y(g)} y2={y(g)} /><text x={L - 8} y={y(g) + 4} textAnchor="end">{g * 100}%</text></g>))}
        {data.map((d, i) => ((i % 7 === 0 && x(data.length - 1) - x(i) > 70) || i === data.length - 1 ? <text key={d.date} x={x(i)} y={H - 6} textAnchor={i === data.length - 1 ? "end" : "middle"}>{shortDate(d.date)}</text> : null))}
        <g clipPath={`url(#${id}c)`}>
          <path d={area} fill={`url(#${id})`} />
          <path className="glow" d={line} fill="none" stroke={`url(#${id}l)`} strokeWidth="2.4" strokeLinejoin="round" strokeLinecap="round" />
        </g>
        <Head x={x(end.i)} y={y(end.satisfaction!)} color="var(--accent-2)" />
        {h && h.satisfaction != null && (<g><line x1={x(hover!)} x2={x(hover!)} y1={T} y2={H - B} stroke="var(--ink3)" strokeDasharray="3 4" /><circle cx={x(hover!)} cy={y(h.satisfaction)} r="5" fill="var(--s1)" stroke="var(--knock)" strokeWidth="2" /></g>)}
        <text className="label-strong late" x={x(end.i) - 8} y={y(end.satisfaction!) - 12} textAnchor="end">{pct(end.satisfaction, 0)}</text>
      </svg>
      <Tip tip={tip} />
    </div>
  );
}

/* Part-to-whole over time: verdicts per week, stacked. Colour follows the verdict, never its rank. */
export function VerdictBars({ data, height = 220 }: { data: any[]; height?: number }) {
  const { tip, ref, show, hide, w: CW } = useTip();
  const id = useId();
  if (!data.length) return <div className="empty">No verdicts yet.</div>;
  const W = CW, H = height, L = 34, R = 10, T = 12, B = 26;
  const totals = data.map((d) => VERDICT_ORDER.reduce((s, k) => s + (d[k] || 0), 0));
  const max = Math.max(...totals, 1);
  const step = Math.ceil(max / 4) || 1;
  const band = (W - L - R) / data.length, bw = Math.min(46, band * 0.56);
  const y = (v: number) => T + (1 - v / (step * 4)) * (H - T - B);
  return (
    <div className="chart" ref={ref}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Verdicts issued per week, by verdict">
        <defs><linearGradient id={id} x1="0" y1="0" x2="1" y2="0"><stop offset="0" stopColor="#fff" stopOpacity="0.34" /><stop offset="0.35" stopColor="#fff" stopOpacity="0.06" /><stop offset="1" stopColor="#000" stopOpacity="0.16" /></linearGradient></defs>
        {[0, 1, 2, 3, 4].map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={y(g * step)} y2={y(g * step)} /><text x={L - 8} y={y(g * step) + 4} textAnchor="end">{g * step}</text></g>))}
        {data.map((d, i) => {
          const cx = L + band * i + band / 2;
          let acc = 0;
          const present = VERDICT_ORDER.filter((k) => d[k]);
          return (
            <g key={d.week} onMouseMove={(e) => show(e, <div><b>Week of {shortDate(d.week)}</b>{present.map((k) => <div className="k" key={k}><i className="sw" style={{ background: VERDICTS[k].color }} />{VERDICTS[k].label}: {d[k]}</div>)}</div>)} onMouseLeave={hide}>
              <rect x={cx - band / 2} y={T} width={band} height={H - T - B} fill="transparent" />
              <g className="rise-y bar" style={{ "--n": i * 2 } as any}>
                {present.map((k, n) => {
                  const y1 = y(acc + d[k]), y0 = y(acc);
                  acc += d[k];
                  const top = n === present.length - 1;
                  const hgt = Math.max(1, y0 - y1 - (top ? 0 : 2));
                  return top ? <path key={k} d={topRound(cx - bw / 2, y1, bw, hgt, Math.min(9, bw / 2))} fill={VERDICTS[k].color} /> : <rect key={k} x={cx - bw / 2} y={y1 + 2} width={bw} height={hgt} rx="1.5" fill={VERDICTS[k].color} />;
                })}
                {totals[i] > 0 && <path d={topRound(cx - bw / 2, y(totals[i]), bw, y(0) - y(totals[i]), Math.min(9, bw / 2))} fill={`url(#${id})`} pointerEvents="none" />}
              </g>
              <text className="label-strong late" x={cx} y={y(totals[i]) - 6} textAnchor="middle">{totals[i]}</text>
              <text x={cx} y={H - 6} textAnchor="middle">{shortDate(d.week)}</text>
            </g>
          );
        })}
      </svg>
      <Tip tip={tip} />
      <div className="legend" style={{ marginTop: 8 }}>{VERDICT_ORDER.map((k) => <span key={k}><i style={{ background: VERDICTS[k].color }} />{VERDICTS[k].label}</span>)}</div>
    </div>
  );
}

/* The trust map: domains by demand and trust. One series, named directly on each mark. */
export function TrustMap({ data, height = 300 }: { data: any[]; height?: number }) {
  const { tip, ref, show, hide, w: CW } = useTip();
  if (!data.length) return <div className="empty">No domain has enough people to be shown.</div>;
  const W = CW, H = height, L = 44, R = 26, T = 16, B = 34;
  const maxD = Math.max(...data.map((d) => d.demand)) * 1.12;
  const lo = Math.max(0, Math.floor((Math.min(...data.map((d) => d.low)) - 0.05) * 10) / 10);
  const x = (v: number) => L + (v / maxD) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo) / (1 - lo)) * (H - T - B);
  const ticks = [lo, lo + (1 - lo) / 2, 1];
  // Name every point. Try above its range, below it, then beside it; take the first place that hits no other name or mark.
  const placed: { x: number; y: number }[] = [];
  const label: Record<string, { x: number; y: number; anchor: "middle" | "start" | "end" }> = {};
  [...data].sort((p, q) => q.demand - p.demand).forEach((d) => {
    const px = x(d.demand), r = 10 + Math.min(14, d.open_cases * 1.6);
    const clash = (lx: number, ly: number) => ly < T + 8 || ly > H - B - 2 || placed.some((p) => Math.abs(p.x - lx) < 76 && Math.abs(p.y - ly) < 14) ||
      data.some((o) => o !== d && Math.abs(x(o.demand) - lx) < 44 && ly > y(o.high) - 6 && ly < y(o.low) + 14);
    const options = [{ x: px, y: y(d.high) - 8, anchor: "middle" as const }, { x: px, y: y(d.low) + 16, anchor: "middle" as const },
      { x: px + r + 6, y: y(d.trust) + 4, anchor: "start" as const }, { x: px - r - 6, y: y(d.trust) + 4, anchor: "end" as const }];
    const pick = options.find((o) => !clash(o.anchor === "middle" ? o.x : o.anchor === "start" ? o.x + 30 : o.x - 30, o.y)) || options[0];
    placed.push({ x: pick.anchor === "middle" ? pick.x : pick.anchor === "start" ? pick.x + 30 : pick.x - 30, y: pick.y }); label[d.domain] = pick;
  });
  return (
    <div className="chart" ref={ref}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Domains by demand and trust">
        <rect x={x(maxD / 2)} y={y(0.7)} width={W - R - x(maxD / 2)} height={H - B - y(0.7)} fill="var(--critical)" opacity="0.09" rx="12" />
        <rect x={x(maxD / 2) + 0.5} y={y(0.7) + 0.5} width={W - R - x(maxD / 2) - 1} height={H - B - y(0.7) - 1} fill="none" stroke="var(--critical)" strokeOpacity="0.3" strokeDasharray="3 5" rx="12" />
        <text x={W - R - 8} y={H - B - 8} textAnchor="end" className="label-strong">busy and low trust</text>
        {ticks.map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={y(g)} y2={y(g)} /><text x={L - 8} y={y(g) + 4} textAnchor="end">{Math.round(g * 100)}%</text></g>))}
        <text x={L} y={H - 8}>fewer questions</text><text x={W - R} y={H - 8} textAnchor="end">more questions →</text>
        {data.map((d, n) => (
          <g key={d.domain} onMouseMove={(e) => show(e, <div><b>{d.domain}</b><div>Trust {pct(d.trust, 0)} <span className="faint">({pct(d.low, 0)}–{pct(d.high, 0)})</span></div><div className="faint">{d.demand} questions · {d.unanswered} unanswered · {d.open_cases} open cases</div></div>)} onMouseLeave={hide}>
            <line x1={x(d.demand)} x2={x(d.demand)} y1={y(d.high)} y2={y(d.low)} stroke="var(--s1)" strokeWidth="2" strokeLinecap="round" opacity="0.5" />
            <g className="pop" style={{ "--n": n } as any}>
              <circle cx={x(d.demand)} cy={y(d.trust)} r={8 + Math.min(14, d.open_cases * 1.6)} fill="var(--s1)" fillOpacity="0.24" stroke="var(--s1)" strokeOpacity="0.55" strokeWidth="1" />
              <circle className="glow" cx={x(d.demand)} cy={y(d.trust)} r="5" fill="var(--s1)" stroke="var(--knock)" strokeWidth="1.5" />
              <circle cx={x(d.demand) - 1.2} cy={y(d.trust) - 1.4} r="1.5" fill="#fff" opacity="0.85" />
            </g>
            <text className="label-strong" x={label[d.domain].x} y={label[d.domain].y} textAnchor={label[d.domain].anchor}>{d.domain}</text>
          </g>
        ))}
      </svg>
      <Tip tip={tip} />
      <div className="faint" style={{ fontSize: 12, marginTop: 6 }}>Each point is a domain. The line is the range of its trust estimate; the halo grows with open cases.</div>
    </div>
  );
}

export function DayBars({ data, height = 140, label }: { data: { date: string; cost: number }[]; height?: number; label: string }) {
  const { tip, ref, show, hide, w: CW } = useTip();
  const id = useId();
  const W = CW, H = height, L = 34, R = 8, T = 10, B = 24;
  const max = Math.max(...data.map((d) => d.cost), 1);
  const band = (W - L - R) / data.length;
  return (
    <div className="chart" ref={ref}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        <defs><BarFill id={id} color="var(--s1)" /></defs>
        {[0, 0.5, 1].map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={T + (1 - g) * (H - T - B)} y2={T + (1 - g) * (H - T - B)} /><text x={L - 6} y={T + (1 - g) * (H - T - B) + 4} textAnchor="end">{Math.round(max * g)}</text></g>))}
        {data.map((d, i) => {
          const h = (d.cost / max) * (H - T - B);
          return (
            <g key={d.date} onMouseMove={(e) => show(e, <div><b>{shortDate(d.date)}</b><div>{d.cost.toFixed(2)} cost units</div></div>)} onMouseLeave={hide}>
              <rect x={L + band * i} y={T} width={band} height={H - T - B} fill="transparent" />
              <path className="rise-y bar" style={{ "--n": i } as any} d={topRound(L + band * i + 2, H - B - Math.max(d.cost ? 2 : 0, h), Math.max(2, band - 4), Math.max(d.cost ? 2 : 0, h), 7)} fill={`url(#${id})`} />
              {((i % 3 === 0 && data.length - 1 - i > 1) || i === data.length - 1) && <text x={L + band * i + band / 2} y={H - 6} textAnchor="middle">{shortDate(d.date)}</text>}
            </g>
          );
        })}
      </svg>
      <Tip tip={tip} />
    </div>
  );
}

export function Spark({ values, color = "var(--s1)" }: { values: number[]; color?: string }) {
  if (values.length < 2) return <span className="faint">–</span>;
  const W = 84, H = 26, lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || 1;
  const d = values.map((v, i) => `${i ? "L" : "M"}${((i / (values.length - 1)) * (W - 6) + 3).toFixed(1)},${(H - 4 - ((v - lo) / span) * (H - 8)).toFixed(1)}`).join(" ");
  const last = values[values.length - 1], ex = W - 3, ey = H - 4 - ((last - lo) / span) * (H - 8);
  return (
    <svg width={W} height={H} role="img" aria-label="trend" style={{ overflow: "visible" }}>
      <path d={`${d} L${ex},${H} L3,${H} Z`} fill={color} opacity="0.14" />
      <path d={d} fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx={ex} cy={ey} r="4.5" fill={color} opacity="0.3" /><circle cx={ex} cy={ey} r="2.4" fill={color} />
    </svg>
  );
}

/* A liquid gauge for a share between 0 and 1: a glass vessel that fills, with two waves crossing its surface
   and a thin ring around it showing the same share. The number is written in the middle. */
export function LiquidGauge({ value, size = 92, color = "var(--accent)", label, caption }: { value: number | null | undefined; size?: number; color?: string; label?: string; caption?: string }) {
  const id = useId();
  const v = Math.max(0, Math.min(1, value ?? 0)), r = 46, c = 2 * Math.PI * r, level = 88 - v * 76;
  const wave = "M0,0 q12.5,-4.5 25,0 t25,0 t25,0 t25,0 t25,0 t25,0 t25,0 t25,0 V110 H0 Z";
  return (
    <div style={{ display: "grid", justifyItems: "center", gap: 4, flex: "none" }} role="img" aria-label={`${label || "Level"} ${value == null ? "not available" : Math.round(v * 100) + " percent"}`}>
      <svg width={size} height={size} viewBox="0 0 100 100" style={{ overflow: "visible", filter: `drop-shadow(0 8px 12px color-mix(in srgb, ${color} 35%, transparent))` }}>
        <defs>
          <clipPath id={id}><circle cx="50" cy="50" r="38" /></clipPath>
          <linearGradient id={id + "g"} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={color} stopOpacity="0.95" /><stop offset="1" stopColor={color} stopOpacity="0.55" /></linearGradient>
          <radialGradient id={id + "h"} cx="0.32" cy="0.24" r="0.6"><stop offset="0" stopColor="#fff" stopOpacity="0.42" /><stop offset="0.5" stopColor="#fff" stopOpacity="0.05" /><stop offset="1" stopColor="#fff" stopOpacity="0" /></radialGradient>
        </defs>
        <g transform="rotate(-90 50 50)" fill="none" strokeWidth="3" strokeLinecap="round">
          <circle cx="50" cy="50" r={r} stroke="var(--grid)" />
          {value != null && <circle className="ring-in" cx="50" cy="50" r={r} stroke={color} strokeDasharray={`${Math.max(0.01, c * v)} ${c}`} />}
        </g>
        <circle cx="50" cy="50" r="38" fill="var(--field)" />
        {value != null && (
          <g clipPath={`url(#${id})`}>
            <g className="gauge-level" style={{ transform: `translateY(${level}px)` }}>
              <path className="wave slow" d={wave} fill={color} opacity="0.4" transform="translate(-9 -2.5)" />
              <path className="wave" d={wave} fill={`url(#${id}g)`} opacity="0.78" />
            </g>
          </g>
        )}
        <circle cx="50" cy="50" r="38" fill={`url(#${id}h)`} />
        <circle cx="50" cy="50" r="37.5" fill="none" stroke="var(--stroke-strong)" />
        <text x="50" y="58" textAnchor="middle" style={{ fill: "var(--ink)", fontSize: 23, fontWeight: 700, fontFamily: "var(--display)", letterSpacing: "-0.03em", paintOrder: "stroke", stroke: "var(--knock)", strokeWidth: 3, strokeOpacity: 0.55, strokeLinejoin: "round" }}>{value == null ? "–" : Math.round(v * 100)}</text>
      </svg>
      {caption && <div className="faint" style={{ fontSize: 11 }}>{caption}</div>}
    </div>
  );
}

/* One number per slot (hour, threshold, run), as bars, with an optional reference line in the same unit. */
export function SlotBars({ data, height = 170, label, unit, reference, color = "var(--s1)", format }: { data: { key: string; tick?: string; value: number; mark?: boolean }[]; height?: number; label: string; unit: string; reference?: { value: number; label: string }; color?: string; format?: (v: number) => string }) {
  const { tip, ref, show, hide, w: CW } = useTip();
  const id = useId();
  const W = CW, H = height, L = 40, R = reference ? 96 : 10, T = 14, B = 24;
  const f = format || ((v: number) => Math.round(v).toLocaleString());
  const max = Math.max(...data.map((d) => d.value), reference?.value || 0, 1e-9) * 1.08;
  const band = (W - L - R) / Math.max(1, data.length), y = (v: number) => T + (1 - v / max) * (H - T - B);
  return (
    <div className="chart" ref={ref}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        <defs><BarFill id={id} color={color} /></defs>
        {[0, 0.5, 1].map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={y(max * g / 1.08)} y2={y(max * g / 1.08)} /><text x={L - 6} y={y(max * g / 1.08) + 4} textAnchor="end">{f(max * g / 1.08)}</text></g>))}
        {data.map((d, i) => {
          const h = H - B - y(d.value);
          return (
            <g key={d.key} onMouseMove={(e) => show(e, <div><b>{d.key}</b><div>{f(d.value)} {unit}</div></div>)} onMouseLeave={hide}>
              <rect x={L + band * i} y={T} width={band} height={H - T - B} fill="transparent" />
              <path className="rise-y bar" style={{ "--n": i } as any} d={topRound(L + band * i + 2, H - B - Math.max(d.value ? 2 : 0, h), Math.max(2, band - 4), Math.max(d.value ? 2 : 0, h), 7)} fill={`url(#${id})`} opacity={d.mark === false ? 0.45 : 1} />
              {d.tick && <text x={L + band * i + band / 2} y={H - 6} textAnchor="middle" className={d.mark ? "label-strong" : undefined}>{d.tick}</text>}
            </g>
          );
        })}
        {reference && (<g><line x1={L} x2={W - R + 6} y1={y(reference.value)} y2={y(reference.value)} stroke="var(--ink2)" strokeWidth="1.5" strokeDasharray="5 4" />
          <text x={W - R + 10} y={y(reference.value) + 4} className="label-strong">{reference.label}</text></g>)}
      </svg>
      <Tip tip={tip} />
    </div>
  );
}

/* Up to three series over the same slots and the same unit. Legend above, names again at the line ends. */
export function SlotLines({ slots, series, height = 190, label, unit, format }: { slots: string[]; series: { name: string; color: string; values: (number | null)[] }[]; height?: number; label: string; unit: string; format?: (v: number) => string }) {
  const { tip, ref, show, hide, w: CW } = useTip();
  const W = CW, H = height, L = 40, R = 16, T = 12, B = 24;
  const f = format || ((v: number) => Math.round(v).toLocaleString());
  const max = Math.max(...series.flatMap((s) => s.values.map((v) => v ?? 0)), 1e-9) * 1.1;
  const x = (i: number) => L + (slots.length > 1 ? (i / (slots.length - 1)) * (W - L - R) : 0), y = (v: number) => T + (1 - v / max) * (H - T - B);
  const [hover, setHover] = useState<number | null>(null);
  const id = useId();
  const every = Math.max(1, Math.ceil(slots.length / 8));
  return (
    <div>
      <div className="legend" style={{ marginBottom: 6 }}>{series.map((s) => <span key={s.name}><i style={{ background: s.color }} />{s.name}</span>)}</div>
      <div className="chart" ref={ref}>
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}
          onMouseMove={(e) => { const r = e.currentTarget.getBoundingClientRect(); const i = Math.max(0, Math.min(slots.length - 1, Math.round((((e.clientX - r.left) / r.width) * W - L) / ((W - L - R) / Math.max(1, slots.length - 1))))); setHover(i);
            show(e, <div><b>{slots[i]}</b>{series.map((s) => <div key={s.name} className="k"><i className="sw" style={{ background: s.color }} />{s.name}: {s.values[i] == null ? "–" : f(s.values[i]!)} {unit}</div>)}</div>); }}
          onMouseLeave={() => { setHover(null); hide(); }}>
          {[0, 0.5, 1].map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={y(max * g / 1.1)} y2={y(max * g / 1.1)} /><text x={L - 6} y={y(max * g / 1.1) + 4} textAnchor="end">{f(max * g / 1.1)}</text></g>))}
          <defs>
            <clipPath id={id + "c"}><rect className="wipe" x="0" y={-20} width={W + 20} height={H + 40} /></clipPath>
            {series.map((s, k) => <linearGradient key={k} id={`${id}a${k}`} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={s.color} stopOpacity={k === 0 ? 0.3 : 0.12} /><stop offset="1" stopColor={s.color} stopOpacity="0" /></linearGradient>)}
          </defs>
          {hover != null && <line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} stroke="var(--ink3)" strokeWidth="1" strokeDasharray="3 4" />}
          <g clipPath={`url(#${id}c)`}>
            {series.map((s, k) => {
              const d = smooth(s.values.map((v, i) => ({ x: x(i), y: y(v ?? 0) })));
              return (
                <g key={s.name} style={{ "--gc": s.color } as any}>
                  {slots.length > 1 && <path d={`${d} L${x(slots.length - 1)},${H - B} L${x(0)},${H - B} Z`} fill={`url(#${id}a${k})`} />}
                  <path className="glow" d={d} fill="none" stroke={s.color} strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round" />
                </g>
              );
            })}
          </g>
          {series.map((s) => (
            <g key={s.name}>
              {slots.length > 1 && s.values[slots.length - 1] != null && <Head x={x(slots.length - 1)} y={y(s.values[slots.length - 1]!)} color={s.color} />}
              {hover != null && s.values[hover] != null && <circle cx={x(hover)} cy={y(s.values[hover]!)} r="4.5" fill={s.color} stroke="var(--knock)" strokeWidth="2" />}
            </g>
          ))}
          {slots.map((k, i) => (i % every === 0 || i === slots.length - 1) && (x(slots.length - 1) - x(i) > 64 || i === slots.length - 1) ? <text key={k + i} x={x(i)} y={H - 6} textAnchor={i === slots.length - 1 ? "end" : "middle"}>{k}</text> : null)}
        </svg>
        <Tip tip={tip} />
      </div>
    </div>
  );
}

export function RangeBar({ value, low, high, color }: { value: number; low: number; high: number; color?: string }) {
  return (
    <div className="rangebar" style={{ "--c": color } as any} role="img" aria-label={`${pct(value)} within ${pct(low)} to ${pct(high)}`}>
      <i className="range" style={{ left: `${low * 100}%`, width: `${Math.max(1, (high - low) * 100)}%` }} />
      <i className="point" style={{ left: `${value * 100}%` }} />
    </div>
  );
}

/* Before and after: two bars on one scale, with the counts named. */
export function BeforeAfter({ label, before, after, total, good = true }: { label: string; before: number; after: number; total: number; good?: boolean }) {
  const w = (n: number) => `${total ? (n / total) * 100 : 0}%`;
  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="row between"><span className="muted" style={{ fontSize: 12.5 }}>{label}</span><span className="num" style={{ fontSize: 12.5 }}><span className="faint">{before}</span> → <b>{after}</b> <span className="faint">of {total} pass</span></span></div>
      <div className="stack" style={{ gap: 3 }}>
        <div className="meter" style={{ "--c": "var(--s-neutral)" } as any} role="img" aria-label={`before: ${before} of ${total}`}><i style={{ width: w(before) }} /></div>
        <div className="meter" style={{ "--c": good ? "var(--good)" : "var(--critical)" } as any} role="img" aria-label={`after: ${after} of ${total}`}><i style={{ width: w(after) }} /></div>
      </div>
    </div>
  );
}

/* Magnitude on a grid: one hue, light to dark. */
export function HeatGrid({ rows, cols, cell, rowLabel, colLabel }: { rows: string[]; cols: string[]; cell: (r: string, c: string) => number; rowLabel: string; colLabel: string }) {
  const max = Math.max(1, ...rows.flatMap((r) => cols.map((c) => cell(r, c))));
  return (
    <div style={{ overflowX: "auto" }}>
      <table className="t" aria-label={`${rowLabel} by ${colLabel}`}>
        <thead><tr><th>{rowLabel} \ {colLabel}</th>{cols.map((c) => <th key={c} style={{ textAlign: "center" }}>{c}</th>)}</tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r}><td style={{ fontWeight: 540 }}>{r.replace(/_/g, " ")}</td>
              {cols.map((c) => { const n = cell(r, c); return (
                <td key={c} style={{ textAlign: "center", padding: 6 }}>
                  <div className="num" title={`${r} · ${c}: ${n}`} style={{ borderRadius: 10, padding: "10px 0", fontWeight: 650, border: "1px solid var(--stroke)", boxShadow: n ? "inset 0 1px 0 rgba(255,255,255,0.22)" : undefined,
                    background: n ? `color-mix(in srgb, var(--s1) ${18 + (n / max) * 52}%, transparent)` : "var(--field)", color: n ? "var(--ink)" : "var(--ink3)" }}>{n || "·"}</div>
                </td>); })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ---------- FRIDAY ---------- */
const FAMILY: Record<string, string> = { ai_wrong: "var(--s1)", data_wrong: "var(--s2)", belief_wrong: "var(--s3)", org_disagrees: "var(--s4)", no_fault: "var(--s-neutral)" };
export const hypColor = (h: string) => FAMILY[h.split(":")[0]] || "var(--s-neutral)";
export const hypName = (h: string) => (h === "no_fault" ? "Nobody at fault" : h.startsWith("ai_wrong:") ? "AI: " + h.slice(9).replace(/_/g, " ") : (VERDICTS[h]?.short || h.replace(/_/g, " ")));
const DASH = ["", "6 5", "2 5", "10 4 2 4"];

/* How FRIDAY's belief moved, step by step. One axis (probability). Colour is the verdict family, as everywhere
   else in the app; two causes of the same family are told apart by dash and by their labels. */
export function BeliefChart({ steps, lead, upto, height = 250 }: { steps: { step: number; after: string; entropy: number; posterior: Record<string, number> }[]; lead: string[]; upto?: number; height?: number }) {
  const { tip, ref, show, hide, w: CW } = useTip();
  const [hover, setHover] = useState<number | null>(null);
  const id = useId();
  if (steps.length < 2) return <div className="empty">FRIDAY has not investigated this case yet.</div>;
  const W = Math.max(620, CW), H = height, L = 40, R = 218, T = 26, B = 44;
  const n = steps.length, shown = upto == null ? n : Math.max(1, Math.min(n, upto));
  const x = (i: number) => L + (i / (n - 1)) * (W - L - R);
  const y = (v: number) => T + (1 - v) * (H - T - B);
  const used: Record<string, number> = {};
  const series = lead.slice(0, 4).map((h) => { const fam = h.split(":")[0]; used[fam] = (used[fam] ?? -1) + 1; return { h, color: hypColor(h), dash: DASH[used[fam]] }; });
  const last = shown - 1;
  const ends = series.map((s) => ({ ...s, v: steps[last].posterior[s.h] ?? 0, ly: y(steps[last].posterior[s.h] ?? 0) })).sort((a, b) => a.ly - b.ly);
  for (let i = 1; i < ends.length; i++) if (ends[i].ly - ends[i - 1].ly < 15) ends[i].ly = ends[i - 1].ly + 15;
  const over = ends.length ? ends[ends.length - 1].ly - (H - B) : 0;
  if (over > 0) ends.forEach((e) => (e.ly -= over));
  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const i = Math.max(0, Math.min(shown - 1, Math.round((((e.clientX - r.left) / r.width) * W - L) / ((W - L - R) / (n - 1)))));
    setHover(i);
    const s = steps[i];
    show(e, <div><b>{i === 0 ? "Before any experiment" : `After the ${s.after}`}</b>{series.map((q) => <div className="k" key={q.h}><i className="sw" style={{ background: q.color }} />{hypName(q.h)} {pct(s.posterior[q.h] ?? 0)}</div>)}<div className="faint">{s.entropy.toFixed(2)} bits of uncertainty left</div></div>);
  };
  return (
    <div>
      <div className="chart" ref={ref}>
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="FRIDAY's belief in each candidate cause after every experiment" onMouseMove={onMove} onMouseLeave={() => { hide(); setHover(null); }}>
          {[0, 0.5, 1].map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={y(g)} y2={y(g)} /><text x={L - 8} y={y(g) + 4} textAnchor="end">{g * 100}%</text></g>))}
          {steps.map((s, i) => (<text key={i} x={x(i)} y={H - B + 18} textAnchor="middle" opacity={i < shown ? 1 : 0.35}>{i === 0 ? "prior" : s.after}</text>))}
          <text x={L} y={H - 6}>experiment run →</text>
          <defs><clipPath id={id}><rect className="wipe" x="0" y={-20} width={W} height={H + 40} /></clipPath></defs>
          <g clipPath={`url(#${id})`}>
            {series.map((s) => (
              <path key={s.h} className="glow" style={{ "--gc": s.color } as any} d={steps.slice(0, shown).map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.posterior[s.h] ?? 0).toFixed(1)}`).join(" ")} fill="none" stroke={s.color} strokeWidth="2.2" strokeDasharray={s.dash} strokeLinejoin="round" strokeLinecap="round" />
            ))}
          </g>
          {series.map((s) => <g key={s.h}><circle cx={x(last)} cy={y(steps[last].posterior[s.h] ?? 0)} r="7" fill={s.color} opacity="0.25" /><circle cx={x(last)} cy={y(steps[last].posterior[s.h] ?? 0)} r="4" fill={s.color} stroke="var(--knock)" strokeWidth="1.5" /></g>)}
          {ends.map((s) => <text key={s.h} className="label-strong" x={x(last) + 10} y={s.ly + 4}>{hypName(s.h)} {pct(s.v)}</text>)}
          {hover != null && <line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} stroke="var(--ink3)" strokeDasharray="3 4" />}
        </svg>
        <Tip tip={tip} />
      </div>
      <div className="legend" style={{ marginTop: 6 }}>{series.map((s) => <span key={s.h}><svg width="22" height="8" aria-hidden="true"><line x1="0" x2="22" y1="4" y2="4" stroke={s.color} strokeWidth="2" strokeDasharray={s.dash} /></svg>{hypName(s.h)}</span>)}</div>
    </div>
  );
}

/* Magnitude by category: one hue, sorted, value at the bar end. */
export function GainBars({ data }: { data: { agent: string; bits: number; runs: number; cost: number }[] }) {
  const { tip, ref, show, hide, w: CW } = useTip();
  const rows = [...data].sort((a, b) => b.bits - a.bits);
  const id = useId();
  if (!rows.length) return <div className="empty">No investigations yet.</div>;
  const max = Math.max(...rows.map((r) => r.bits), 0.1), W = CW, rowH = 30, L = 92, R = 70, H = rows.length * rowH + 22;
  return (
    <div className="chart" ref={ref}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Average uncertainty removed per run, by agent">
        <defs><linearGradient id={id} x1="0" y1="0" x2="1" y2="0"><stop offset="0" stopColor="var(--s1)" stopOpacity="0.45" /><stop offset="1" stopColor="var(--s1)" /></linearGradient></defs>
        {rows.map((r, i) => {
          const w = Math.max(3, (Math.max(0, r.bits) / max) * (W - L - R));
          return (
            <g key={r.agent} onMouseMove={(e) => show(e, <div><b style={{ textTransform: "capitalize" }}>{r.agent}</b><div>{r.bits.toFixed(2)} bits removed per run</div><div className="faint">{r.runs} runs · about {r.cost.toFixed(2)} cost units each</div></div>)} onMouseLeave={hide}>
              <rect x="0" y={i * rowH} width={W} height={rowH} fill="transparent" />
              <text x={L - 10} y={i * rowH + 19} textAnchor="end" className="label-strong" style={{ textTransform: "capitalize" }}>{r.agent}</text>
              <rect x={L} y={i * rowH + 7} width={W - L - R} height={16} rx="8" fill="var(--grid)" opacity="0.5" />
              <rect className="rise-x bar" style={{ "--n": i } as any} x={L} y={i * rowH + 7} width={w} height={16} rx="8" fill={`url(#${id})`} />
              <text x={L + w + 8} y={i * rowH + 19} className="label-strong">{r.bits.toFixed(2)}</text>
            </g>
          );
        })}
        <text x={L} y={H - 4}>bits of uncertainty removed per run (average)</text>
      </svg>
      <Tip tip={tip} />
    </div>
  );
}

/* Calibration: when an agent says X, how often is it right? Dots on the diagonal are well calibrated. */
export function Calibration({ bins, size = 210 }: { bins: { confidence: number; n: number; hit_rate: number }[]; size?: number }) {
  const { tip, ref, show, hide } = useTip();
  const W = size, L = 36, B = 30, T = 8, R = 10;
  const x = (v: number) => L + v * (W - L - R), y = (v: number) => T + (1 - v) * (W - T - B);
  return (
    <div className="chart" ref={ref} style={{ maxWidth: size }}>
      <svg viewBox={`0 0 ${W} ${W}`} role="img" aria-label="Stated confidence against how often the agent was right">
        {[0, 0.5, 1].map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={y(g)} y2={y(g)} /><text x={L - 6} y={y(g) + 4} textAnchor="end">{g * 100}%</text>{g > 0 && <text x={x(g)} y={W - B + 14} textAnchor="middle">{g * 100}%</text>}</g>))}
        <line x1={x(0)} y1={y(0)} x2={x(1)} y2={y(1)} stroke="var(--ink3)" strokeDasharray="3 4" />
        <text x={(L + W - R) / 2} y={W - 2} textAnchor="middle">confidence stated</text>
        {bins.map((b) => (
          <g key={b.confidence} onMouseMove={(e) => show(e, <div><b>Said about {pct(b.confidence + 0.05)}</b><div>Right {pct(b.hit_rate)} of the time</div><div className="faint">{b.n} finding{b.n === 1 ? "" : "s"} checked against a person's ruling</div></div>)} onMouseLeave={hide}>
            <circle cx={x(b.confidence + 0.05)} cy={y(b.hit_rate)} r="12" fill="transparent" />
            <circle className="pop glow" cx={x(b.confidence + 0.05)} cy={y(b.hit_rate)} r={Math.min(8, 4 + Math.sqrt(b.n))} fill="var(--s1)" stroke="var(--knock)" strokeWidth="1.5" />
          </g>
        ))}
      </svg>
      <Tip tip={tip} />
    </div>
  );
}
