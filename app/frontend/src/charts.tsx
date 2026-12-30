import { ReactNode, useId, useRef, useState } from "react";
import { VERDICTS, VERDICT_ORDER, pct } from "./api";

/* Charts are plain SVG. One axis each; text wears text ink; every mark has a hover tooltip;
   fills are separated by a 2px gap; data ends are rounded. */

function useTip() {
  const [tip, setTip] = useState<{ x: number; y: number; body: ReactNode } | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const show = (e: React.MouseEvent, body: ReactNode) => {
    const r = ref.current!.getBoundingClientRect();
    setTip({ x: Math.max(70, Math.min(r.width - 70, e.clientX - r.left)), y: e.clientY - r.top, body });
  };
  return { tip, ref, show, hide: () => setTip(null) };
}
const Tip = ({ tip }: { tip: any }) => (tip ? <div className="tip" style={{ left: tip.x, top: tip.y }}>{tip.body}</div> : null);
const shortDate = (d: string) => new Date(d + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });

/* Change over time: a single line with a soft area and a crosshair. */
export function TrendLine({ data, height = 220 }: { data: { date: string; satisfaction: number | null; turns: number; up: number; down: number }[]; height?: number }) {
  const { tip, ref, show, hide } = useTip();
  const [hover, setHover] = useState<number | null>(null);
  const id = useId();
  const W = 720, H = height, L = 40, R = 14, T = 12, B = 26;
  const pts = data.map((d, i) => ({ ...d, i })).filter((d) => d.satisfaction != null);
  if (pts.length < 2) return <div className="empty">Not enough scored turns yet.</div>;
  const x = (i: number) => L + (i / (data.length - 1)) * (W - L - R);
  const y = (v: number) => T + (1 - v) * (H - T - B);
  const line = pts.map((p, k) => `${k ? "L" : "M"}${x(p.i).toFixed(1)},${y(p.satisfaction!).toFixed(1)}`).join(" ");
  const area = `${line} L${x(pts[pts.length - 1].i)},${H - B} L${x(pts[0].i)},${H - B} Z`;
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
          <linearGradient id={id} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="var(--s1)" stopOpacity="0.38" /><stop offset="1" stopColor="var(--s1)" stopOpacity="0" /></linearGradient>
        </defs>
        {[0, 0.25, 0.5, 0.75, 1].map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={y(g)} y2={y(g)} /><text x={L - 8} y={y(g) + 4} textAnchor="end">{g * 100}%</text></g>))}
        {data.map((d, i) => ((i % 7 === 0 && data.length - 1 - i > 3) || i === data.length - 1 ? <text key={d.date} x={x(i)} y={H - 6} textAnchor={i === data.length - 1 ? "end" : "middle"}>{shortDate(d.date)}</text> : null))}
        <path d={area} fill={`url(#${id})`} />
        <path d={line} fill="none" stroke="var(--s1)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
        {h && h.satisfaction != null && (<g><line x1={x(hover!)} x2={x(hover!)} y1={T} y2={H - B} stroke="var(--ink3)" strokeDasharray="3 4" /><circle cx={x(hover!)} cy={y(h.satisfaction)} r="5" fill="var(--s1)" stroke="var(--bg1)" strokeWidth="2" /></g>)}
        <text className="label-strong" x={x(pts[pts.length - 1].i) - 6} y={y(pts[pts.length - 1].satisfaction!) - 10} textAnchor="end">{pct(pts[pts.length - 1].satisfaction, 0)}</text>
      </svg>
      <Tip tip={tip} />
    </div>
  );
}

/* Part-to-whole over time: verdicts per week, stacked. Colour follows the verdict, never its rank. */
export function VerdictBars({ data, height = 220 }: { data: any[]; height?: number }) {
  const { tip, ref, show, hide } = useTip();
  if (!data.length) return <div className="empty">No verdicts yet.</div>;
  const W = 720, H = height, L = 34, R = 10, T = 12, B = 26;
  const totals = data.map((d) => VERDICT_ORDER.reduce((s, k) => s + (d[k] || 0), 0));
  const max = Math.max(...totals, 1);
  const step = Math.ceil(max / 4) || 1;
  const band = (W - L - R) / data.length, bw = Math.min(46, band * 0.56);
  const y = (v: number) => T + (1 - v / (step * 4)) * (H - T - B);
  return (
    <div className="chart" ref={ref}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Verdicts issued per week, by verdict">
        {[0, 1, 2, 3, 4].map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={y(g * step)} y2={y(g * step)} /><text x={L - 8} y={y(g * step) + 4} textAnchor="end">{g * step}</text></g>))}
        {data.map((d, i) => {
          const cx = L + band * i + band / 2;
          let acc = 0;
          const present = VERDICT_ORDER.filter((k) => d[k]);
          return (
            <g key={d.week} onMouseMove={(e) => show(e, <div><b>Week of {shortDate(d.week)}</b>{present.map((k) => <div className="k" key={k}><i className="sw" style={{ background: VERDICTS[k].color }} />{VERDICTS[k].label}: {d[k]}</div>)}</div>)} onMouseLeave={hide}>
              <rect x={cx - band / 2} y={T} width={band} height={H - T - B} fill="transparent" />
              {present.map((k, n) => {
                const y1 = y(acc + d[k]), y0 = y(acc);
                acc += d[k];
                const top = n === present.length - 1;
                const hgt = Math.max(1, y0 - y1 - (top ? 0 : 2));
                return <rect key={k} x={cx - bw / 2} y={y1 + (top ? 0 : 2)} width={bw} height={hgt} rx={top ? 4 : 1.5} fill={VERDICTS[k].color} />;
              })}
              <text className="label-strong" x={cx} y={y(totals[i]) - 6} textAnchor="middle">{totals[i]}</text>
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
  const { tip, ref, show, hide } = useTip();
  if (!data.length) return <div className="empty">No domain has enough people to be shown.</div>;
  const W = 720, H = height, L = 44, R = 26, T = 16, B = 34;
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
        <rect x={x(maxD / 2)} y={y(0.7)} width={W - R - x(maxD / 2)} height={H - B - y(0.7)} fill="var(--critical)" opacity="0.07" rx="8" />
        <text x={W - R - 8} y={H - B - 8} textAnchor="end" className="label-strong">busy and low trust</text>
        {ticks.map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={y(g)} y2={y(g)} /><text x={L - 8} y={y(g) + 4} textAnchor="end">{Math.round(g * 100)}%</text></g>))}
        <text x={L} y={H - 8}>fewer questions</text><text x={W - R} y={H - 8} textAnchor="end">more questions →</text>
        {data.map((d) => (
          <g key={d.domain} onMouseMove={(e) => show(e, <div><b>{d.domain}</b><div>Trust {pct(d.trust, 0)} <span className="faint">({pct(d.low, 0)}–{pct(d.high, 0)})</span></div><div className="faint">{d.demand} questions · {d.unanswered} unanswered · {d.open_cases} open cases</div></div>)} onMouseLeave={hide}>
            <line x1={x(d.demand)} x2={x(d.demand)} y1={y(d.high)} y2={y(d.low)} stroke="var(--s1)" strokeWidth="2" strokeLinecap="round" opacity="0.5" />
            <circle cx={x(d.demand)} cy={y(d.trust)} r={8 + Math.min(14, d.open_cases * 1.6)} fill="var(--s1)" fillOpacity="0.28" stroke="var(--bg1)" strokeWidth="2" />
            <circle cx={x(d.demand)} cy={y(d.trust)} r="5" fill="var(--s1)" stroke="var(--bg1)" strokeWidth="2" />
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
  const { tip, ref, show, hide } = useTip();
  const W = 720, H = height, L = 34, R = 8, T = 10, B = 24;
  const max = Math.max(...data.map((d) => d.cost), 1);
  const band = (W - L - R) / data.length;
  return (
    <div className="chart" ref={ref}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        {[0, 0.5, 1].map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={T + (1 - g) * (H - T - B)} y2={T + (1 - g) * (H - T - B)} /><text x={L - 6} y={T + (1 - g) * (H - T - B) + 4} textAnchor="end">{Math.round(max * g)}</text></g>))}
        {data.map((d, i) => {
          const h = (d.cost / max) * (H - T - B);
          return (
            <g key={d.date} onMouseMove={(e) => show(e, <div><b>{shortDate(d.date)}</b><div>{d.cost.toFixed(2)} cost units</div></div>)} onMouseLeave={hide}>
              <rect x={L + band * i} y={T} width={band} height={H - T - B} fill="transparent" />
              <rect x={L + band * i + 2} y={H - B - h} width={Math.max(2, band - 4)} height={Math.max(d.cost ? 2 : 0, h)} rx="4" fill="var(--s1)" />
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
  return <svg width={W} height={H} role="img" aria-label="trend"><path d={d} fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /></svg>;
}

/* A compact ring gauge for a share between 0 and 1. The number is written in the middle. */
export function LiquidGauge({ value, size = 92, color = "var(--accent)", label, caption }: { value: number | null | undefined; size?: number; color?: string; label?: string; caption?: string }) {
  const v = Math.max(0, Math.min(1, value ?? 0)), r = 40, c = 2 * Math.PI * r;
  return (
    <div style={{ display: "grid", justifyItems: "center", gap: 4 }} role="img" aria-label={`${label || "Level"} ${value == null ? "not available" : Math.round(v * 100) + " percent"}`}>
      <svg width={size} height={size} viewBox="0 0 100 100">
        <g transform="rotate(-90 50 50)" fill="none" strokeWidth="9" strokeLinecap="round">
          <circle cx="50" cy="50" r={r} stroke="var(--grid)" />
          {value != null && <circle cx="50" cy="50" r={r} stroke={color} strokeDasharray={`${Math.max(0.01, c * v)} ${c}`} style={{ transition: "stroke-dasharray 0.9s cubic-bezier(0.22,1,0.36,1)" }} />}
        </g>
        <text x="50" y="57" textAnchor="middle" style={{ fill: "var(--ink)", fontSize: 21, fontWeight: 680, fontFamily: "var(--display)" }}>{value == null ? "–" : Math.round(v * 100)}</text>
      </svg>
      {caption && <div className="faint" style={{ fontSize: 11 }}>{caption}</div>}
    </div>
  );
}

/* One number per slot (hour, threshold, run), as bars, with an optional reference line in the same unit. */
export function SlotBars({ data, height = 170, label, unit, reference, color = "var(--s1)", format }: { data: { key: string; tick?: string; value: number; mark?: boolean }[]; height?: number; label: string; unit: string; reference?: { value: number; label: string }; color?: string; format?: (v: number) => string }) {
  const { tip, ref, show, hide } = useTip();
  const W = 720, H = height, L = 40, R = reference ? 96 : 10, T = 14, B = 24;
  const f = format || ((v: number) => Math.round(v).toLocaleString());
  const max = Math.max(...data.map((d) => d.value), reference?.value || 0, 1e-9) * 1.08;
  const band = (W - L - R) / Math.max(1, data.length), y = (v: number) => T + (1 - v / max) * (H - T - B);
  return (
    <div className="chart" ref={ref}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        {[0, 0.5, 1].map((g) => (<g key={g}><line className="axis" x1={L} x2={W - R} y1={y(max * g / 1.08)} y2={y(max * g / 1.08)} /><text x={L - 6} y={y(max * g / 1.08) + 4} textAnchor="end">{f(max * g / 1.08)}</text></g>))}
        {data.map((d, i) => {
          const h = H - B - y(d.value);
          return (
            <g key={d.key} onMouseMove={(e) => show(e, <div><b>{d.key}</b><div>{f(d.value)} {unit}</div></div>)} onMouseLeave={hide}>
              <rect x={L + band * i} y={T} width={band} height={H - T - B} fill="transparent" />
              <rect x={L + band * i + 2} y={H - B - h} width={Math.max(2, band - 4)} height={Math.max(d.value ? 2 : 0, h)} rx="4" fill={color} opacity={d.mark === false ? 0.45 : 1} />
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
  const { tip, ref, show, hide } = useTip();
  const W = 720, H = height, L = 40, R = 16, T = 12, B = 24;
  const f = format || ((v: number) => Math.round(v).toLocaleString());
  const max = Math.max(...series.flatMap((s) => s.values.map((v) => v ?? 0)), 1e-9) * 1.1;
  const x = (i: number) => L + (slots.length > 1 ? (i / (slots.length - 1)) * (W - L - R) : 0), y = (v: number) => T + (1 - v / max) * (H - T - B);
  const [hover, setHover] = useState<number | null>(null);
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
          {hover != null && <line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} stroke="var(--ink3)" strokeWidth="1" />}
          {series.map((s) => (
            <g key={s.name}>
              <path d={s.values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v ?? 0).toFixed(1)}`).join(" ")} fill="none" stroke={s.color} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
              {hover != null && s.values[hover] != null && <circle cx={x(hover)} cy={y(s.values[hover]!)} r="4.5" fill={s.color} stroke="var(--surface)" strokeWidth="2" />}
            </g>
          ))}
          {slots.map((k, i) => (i % every === 0 || i === slots.length - 1) && (slots.length - 1 - i >= every / 2 || i === slots.length - 1) ? <text key={k + i} x={x(i)} y={H - 6} textAnchor={i === slots.length - 1 ? "end" : "middle"}>{k}</text> : null)}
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
                  <div className="num" title={`${r} · ${c}: ${n}`} style={{ borderRadius: 10, padding: "12px 0", fontWeight: 600, border: "1px solid var(--stroke)",
                    background: n ? `color-mix(in srgb, var(--s1) ${22 + (n / max) * 60}%, transparent)` : "var(--field)", color: n ? "var(--ink)" : "var(--ink3)" }}>{n || "·"}</div>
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
  const { tip, ref, show, hide } = useTip();
  const [hover, setHover] = useState<number | null>(null);
  if (steps.length < 2) return <div className="empty">FRIDAY has not investigated this case yet.</div>;
  const W = 760, H = height, L = 40, R = 218, T = 26, B = 44;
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
          {series.map((s) => (
            <path key={s.h} d={steps.slice(0, shown).map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.posterior[s.h] ?? 0).toFixed(1)}`).join(" ")} fill="none" stroke={s.color} strokeWidth="2" strokeDasharray={s.dash} strokeLinejoin="round" strokeLinecap="round" />
          ))}
          {series.map((s) => <circle key={s.h} cx={x(last)} cy={y(steps[last].posterior[s.h] ?? 0)} r="4" fill={s.color} stroke="var(--bg1)" strokeWidth="2" />)}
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
  const { tip, ref, show, hide } = useTip();
  const rows = [...data].sort((a, b) => b.bits - a.bits);
  if (!rows.length) return <div className="empty">No investigations yet.</div>;
  const max = Math.max(...rows.map((r) => r.bits), 0.1), W = 720, rowH = 30, L = 92, R = 70, H = rows.length * rowH + 22;
  return (
    <div className="chart" ref={ref}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Average uncertainty removed per run, by agent">
        {rows.map((r, i) => {
          const w = Math.max(3, (Math.max(0, r.bits) / max) * (W - L - R));
          return (
            <g key={r.agent} onMouseMove={(e) => show(e, <div><b style={{ textTransform: "capitalize" }}>{r.agent}</b><div>{r.bits.toFixed(2)} bits removed per run</div><div className="faint">{r.runs} runs · about {r.cost.toFixed(2)} cost units each</div></div>)} onMouseLeave={hide}>
              <rect x="0" y={i * rowH} width={W} height={rowH} fill="transparent" />
              <text x={L - 10} y={i * rowH + 19} textAnchor="end" className="label-strong" style={{ textTransform: "capitalize" }}>{r.agent}</text>
              <rect x={L} y={i * rowH + 7} width={w} height={16} rx="4" fill="var(--s1)" />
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
            <circle cx={x(b.confidence + 0.05)} cy={y(b.hit_rate)} r={Math.min(8, 4 + Math.sqrt(b.n))} fill="var(--s1)" stroke="var(--bg1)" strokeWidth="2" />
          </g>
        ))}
      </svg>
      <Tip tip={tip} />
    </div>
  );
}
