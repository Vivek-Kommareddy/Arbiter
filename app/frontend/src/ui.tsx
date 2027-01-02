import { Component, createContext, ReactNode, useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { verdictColor } from "./api";
import { clock, num, pct, stamp, when } from "./format";
import { say, says, verdictLine, verdictSays } from "./words";

/* ---------- icons: one small stroked set, no external assets ---------- */
const P: Record<string, string> = {
  pulse: "M3 12h4l2.5-7 4 14 2.5-7H21", cases: "M4 6h16M4 12h16M4 18h10", desk: "M9 12l2 2 4-4M5 4h14a1 1 0 011 1v14a1 1 0 01-1 1H5a1 1 0 01-1-1V5a1 1 0 011-1z",
  recall: "M3 12a9 9 0 109-9M3 4v5h5M12 7v5l3 2", ledger: "M4 19V5M4 19h16M8 15l3-4 3 2 5-7", region: "M12 3l8 4.5v9L12 21l-8-4.5v-9zM12 12l8-4.5M12 12v9M12 12L4 7.5",
  belief: "M12 3a6 6 0 00-3.5 10.9V17h7v-3.1A6 6 0 0012 3zM9.5 21h5", scale: "M12 4v16M6 20h12M5 8h14M5 8l-2.5 6a3 3 0 005 0zM19 8l-2.5 6a3 3 0 005 0z",
  inbox: "M4 13l2.5-8h11L20 13M4 13v6h16v-6M4 13h4.5l1 2.5h5l1-2.5H20", me: "M12 12a4 4 0 100-8 4 4 0 000 8zM5 20a7 7 0 0114 0",
  ops: "M12 8a4 4 0 100 8 4 4 0 000-8zM12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2", admin: "M12 3l7 3v5.5c0 4.3-2.9 8-7 9.5-4.1-1.5-7-5.2-7-9.5V6z",
  check: "M5 12.5l4.5 4.5L19 7.5", x: "M6 6l12 12M18 6L6 18", warn: "M12 4l9 16H3zM12 10v4.5M12 17.5v.5", info: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 11v6M12 7.5v.5",
  lock: "M7 11V8a5 5 0 0110 0v3M6 11h12v9H6z", sun: "M12 7a5 5 0 100 10 5 5 0 000-10zM12 1v3M12 20v3M1 12h3M20 12h3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M19.8 4.2l-2.1 2.1M6.3 17.7l-2.1 2.1",
  moon: "M20 14.5A8.5 8.5 0 019.5 4a8.5 8.5 0 1010.5 10.5z", arrow: "M5 12h14M13 6l6 6-6 6", back: "M19 12H5M11 6l-6 6 6 6", up: "M12 19V5M6 11l6-6 6 6", down: "M12 5v14M6 13l6 6 6-6",
  play: "M7 5l12 7-12 7z", stop: "M6 6h12v12H6z", bolt: "M13 2L4 14h7l-1 8 9-12h-7z", user: "M12 12a4 4 0 100-8 4 4 0 000 8zM5 20a7 7 0 0114 0", db: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6",
  flag: "M5 21V4M5 4h11l-2 4 2 4H5", gate: "M4 21V8l8-5 8 5v13M9 21v-7h6v7", search: "M11 18a7 7 0 100-14 7 7 0 000 14zM20 20l-4-4", thumbDown: "M7 13V4h10l3 7v2h-6l1 5-2 2-4-7zM7 13H4V4h3",
  undo: "M9 14L4 9l5-5M4 9h10a6 6 0 010 12h-3",
  gauge: "M4 17a8 8 0 1116 0M12 17l4-6M7 21h10", quality: "M9 4h6l1 2h3v15H5V6h3zM9 13l2 2 4-5", queue: "M4 6h12M4 12h16M4 18h8M19 5v4M17 7h4",
  board: "M4 5h11a2 2 0 012 2v5a2 2 0 01-2 2H9l-4 3v-3H4a2 2 0 01-2-2V7a2 2 0 012-2zM19 9h1a2 2 0 012 2v5a2 2 0 01-2 2h-1v3l-4-3h-3",
  friday: "M12 3l7 3v5c0 4.6-2.9 8.2-7 10-4.1-1.8-7-5.4-7-10V6zM12 9.5a2.5 2.5 0 100 5 2.5 2.5 0 000-5z",
  learn: "M12 4a4 4 0 00-4 4 3.5 3.5 0 00-2 6.3A3.5 3.5 0 009 20h1V4.5M12 4a4 4 0 014 4 3.5 3.5 0 012 6.3A3.5 3.5 0 0115 20h-1V4.5M10 10h4M10 15h4",
  menu: "M4 7h16M4 12h16M4 17h16", eye: "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 14.5a2.5 2.5 0 100-5 2.5 2.5 0 000 5z", clock: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 7v5l3.5 2",
  changes: "M7 4L3 8l4 4M3 8h13M17 12l4 4-4 4M21 16H8", people: "M9 11a3.5 3.5 0 100-7 3.5 3.5 0 000 7zM2.5 20a6.5 6.5 0 0113 0M16 4.5a3.5 3.5 0 010 6.4M18 14.4a6.5 6.5 0 013.5 5.6", hidden: "M4 4l16 16M9.9 5.7A9.8 9.8 0 0112 5.5c6 0 9.5 6.5 9.5 6.5a17 17 0 01-3 3.8M6.2 7.4A16.6 16.6 0 002.5 12S6 18.5 12 18.5c1.6 0 3-.4 4.2-1",
  target: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 16a4 4 0 100-8 4 4 0 000 8zM12 12h.01", send: "M4 12l16-8-6 16-3-6z", skip: "M5 5l8 7-8 7zM15 5v14M19 5v14", auto: "M12 3v3M12 18v3M4.2 7.5l2.6 1.5M17.2 15l2.6 1.5M4.2 16.5L6.8 15M17.2 9l2.6-1.5M12 8a4 4 0 100 8 4 4 0 000-8z",
};
export function Icon({ name, size }: { name: string; size?: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={P[name] || P.info} />
    </svg>
  );
}

/* ---------- surfaces. A plain <Glass> is a pane that holds content. Glass inside glass turns thin and clear.
   `level` asks for another height by hand. The heights are described at the top of styles.css. ---------- */
/** Whether the window is narrower than this. For what has to come first in the reading order on a small screen, not only look so. */
export function useNarrow(px: number) {
  const q = `(max-width: ${px}px)`, [is, set] = useState(() => window.matchMedia(q).matches);
  useEffect(() => { const m = window.matchMedia(q), on = () => set(m.matches); m.addEventListener("change", on); return () => m.removeEventListener("change", on); }, [q]);
  return is;
}
const reducedMotion = () => typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/* The colour field behind the glass. One small canvas (about 1/12 of the window each way), stretched by the browser, so
   the blobs are soft for free. It stands still, for everybody: a picture that moves behind text for as long as the page is
   open is hard to read for some people, and the contrast of the text would then be another one at every moment. It is
   painted once, and again when the theme or the window changes. */
type Field = { base: string; mix: GlobalCompositeOperation; blobs: [rgb: string, alpha: number, radius: number][] };
const FIELD: { dark: Field; light: Field } = {
  dark: { base: "#070a13", mix: "lighter", blobs: [["42,84,214", 0.42, 0.62], ["96,62,206", 0.32, 0.54], ["0,142,150", 0.26, 0.52], ["170,60,120", 0.13, 0.4], ["36,92,206", 0.16, 0.44], ["88,70,206", 0.13, 0.36]] },
  light: { base: "#e6ebf6", mix: "source-over", blobs: [["150,186,252", 0.8, 0.62], ["202,182,250", 0.7, 0.56], ["158,226,214", 0.65, 0.5], ["250,204,220", 0.5, 0.42], ["250,224,192", 0.45, 0.4], ["178,200,250", 0.5, 0.38]] },
} as const;
const HOME = [[0.22, 0.36], [1.11, 0.28], [0.28, 1], [0.8, 0.76], [0.25, 0.51], [0.67, 0.36]];
export function Aurora() {
  const ref = useRef<HTMLCanvasElement>(null);
  const [host] = useState(() => (typeof document !== "undefined" ? document.querySelector(".aurora") : null));
  useEffect(() => {
    const cv = ref.current, ctx = cv?.getContext("2d", { alpha: false });
    if (!cv || !ctx) return;
    const paint = () => {
      const w = cv.width = Math.max(48, Math.ceil(window.innerWidth / 12)), h = cv.height = Math.max(32, Math.ceil(window.innerHeight / 12));
      const f = document.documentElement.dataset.theme === "light" ? FIELD.light : FIELD.dark;
      ctx.fillStyle = f.base; ctx.fillRect(0, 0, w, h);
      ctx.globalCompositeOperation = f.mix;
      f.blobs.forEach(([rgb, alpha, radius], i) => {
        const x = HOME[i][0] * w, y = HOME[i][1] * h, g = ctx.createRadialGradient(x, y, 0, x, y, radius * Math.max(w, h));
        g.addColorStop(0, `rgba(${rgb},${alpha})`); g.addColorStop(0.45, `rgba(${rgb},${alpha * 0.5})`); g.addColorStop(1, `rgba(${rgb},0)`);
        ctx.fillStyle = g; ctx.fillRect(0, 0, w, h);
      });
    };
    paint();
    const themed = new MutationObserver(paint);
    themed.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    window.addEventListener("resize", paint);
    return () => { themed.disconnect(); window.removeEventListener("resize", paint); };
  }, []);
  return host ? createPortal(<canvas ref={ref} className="aurora-canvas" aria-hidden="true" />, host) : null;
}

/* One pointermove listener for the whole app. It writes the pointer position, relative to each glass surface
   under it, into --mx / --my; the stylesheet uses them for the light that follows the pointer. */
const LIT = ".glass, .topbar";
let pointerUsers = 0, stopPointer: (() => void) | null = null;
export function usePointerLight() {
  useEffect(() => {
    if (pointerUsers++ === 0) {
      let frame = 0, last: PointerEvent | null = null;
      const paint = () => {
        frame = 0;
        const e = last;
        if (!e || !(e.target instanceof Element)) return;
        for (let el = e.target.closest<HTMLElement>(LIT), n = 0; el && n < 4; el = el.parentElement?.closest<HTMLElement>(LIT) ?? null, n++) {
          const r = el.getBoundingClientRect();
          el.style.setProperty("--mx", `${(e.clientX - r.left).toFixed(0)}px`);
          el.style.setProperty("--my", `${(e.clientY - r.top).toFixed(0)}px`);
        }
      };
      const move = (e: PointerEvent) => { if (e.pointerType === "touch") return; last = e; if (!frame) frame = requestAnimationFrame(paint); };
      document.addEventListener("pointermove", move, { passive: true });
      stopPointer = () => { document.removeEventListener("pointermove", move); if (frame) cancelAnimationFrame(frame); };
    }
    return () => { if (--pointerUsers === 0) { stopPointer?.(); stopPointer = null; } };
  }, []);
}

export function Glass({ children, className = "", pad = true, style, as, level, label }: { children: ReactNode; className?: string; pad?: boolean; style?: React.CSSProperties; as?: "section" | "div" | "aside"; level?: 0 | 1 | 2 | 3; label?: string }) {
  const Tag: any = as || (label ? "section" : "div");
  return <Tag className={`glass ${pad ? "pad" : ""} ${level != null && level !== 1 ? `e${level}` : ""} ${className}`} style={style} aria-label={label}>{children}</Tag>;
}
/* The head of a pane: what it is, one line on how to read it, and what stands to the right. */
export const Head = ({ title, children, aside, level = 2 }: { title: ReactNode; children?: ReactNode; aside?: ReactNode; level?: 2 | 3 }) => {
  const H = level === 2 ? "h2" : "h3";
  return <header className="pane-head"><div className="grow"><H>{title}</H>{children && <p>{children}</p>}</div>{aside != null && <div className="aside">{aside}</div>}</header>;
};

/* A number that counts up to its value when it appears or changes. Text around the number ("70%", "12 / 14",
   "1,204 units") is kept. Anything that is not a number is shown as it is. */
export function CountUp({ value, duration = 900 }: { value: ReactNode; duration?: number }) {
  const m = typeof value === "number" ? ["", "", String(value), ""] : typeof value === "string" ? value.match(/^([^\d-]*)(-?[\d,]*\.?\d+)([\s\S]*)$/) : null;
  const target = m ? Number(m[2].replace(/,/g, "")) : NaN;
  const ok = !!m && Number.isFinite(target);
  const [shown, setShown] = useState(() => (ok && !reducedMotion() ? 0 : target));
  const from = useRef(0);
  useEffect(() => {
    if (!ok) return;
    if (reducedMotion()) { setShown(target); from.current = target; return; }
    const a = from.current, t0 = performance.now();
    let frame = 0;
    const tick = (t: number) => {
      const k = Math.min(1, (t - t0) / duration), e = 1 - Math.pow(1 - k, 4);
      setShown(a + (target - a) * e);
      if (k < 1) frame = requestAnimationFrame(tick); else from.current = target;
    };
    frame = requestAnimationFrame(tick);
    return () => { cancelAnimationFrame(frame); from.current = target; };
  }, [target, ok, duration]);
  if (!ok || !m) return <>{value}</>;
  const decimals = (m[2].split(".")[1] || "").length, grouped = m[2].includes(",") || typeof value === "number";
  const text = grouped ? shown.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals }) : shown.toFixed(decimals);
  return <span className="count-up" aria-label={typeof value === "string" ? value : String(value)}>{m[1]}{text}{m[3]}</span>;
}

type ButtonProps = { children?: ReactNode; kind?: "" | "primary" | "good" | "danger" | "ghost"; size?: "sm"; icon?: string; onClick?: () => void; disabled?: boolean; type?: "button" | "submit"; title?: string; to?: string; pressed?: boolean; keys?: string; expanded?: boolean };
export function Button({ children, kind = "", size, icon, onClick, disabled, type = "button", title, to, pressed, keys, expanded }: ButtonProps) {
  const inside = <>{icon && <Icon name={icon} />}{children != null && <span>{children}</span>}{keys && <kbd aria-hidden="true">{keys}</kbd>}</>;
  const shared = { className: `btn ${kind} ${size || ""}`, title, "aria-label": children != null ? undefined : title };
  return to ? <Link to={to} {...shared}>{inside}</Link>
    : <button type={type} {...shared} onClick={onClick} disabled={disabled} aria-pressed={pressed} aria-expanded={expanded} aria-keyshortcuts={keys}>{inside}</button>;
}

export function Switch({ on, onChange, disabled, label, danger }: { on: boolean; onChange: (v: boolean) => void; disabled?: boolean; label: string; danger?: boolean }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} title={label} disabled={disabled} className={`switch ${danger ? "danger" : ""}`} onClick={() => onChange(!on)} />;
}

/* One choice out of a few, in a trough. `tabs` when each choice shows another panel (use <Panel> for it), otherwise a
   set of radio buttons. Either way Tab reaches it once and the arrow keys move the choice. */
export function Segmented<T extends string>({ value, options, onChange, label, tabs }: { value: T; options: { value: T; label: ReactNode }[]; onChange: (v: T) => void; label: string; tabs?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [blob, setBlob] = useState<{ l: number; w: number } | null>(null);
  useLayoutEffect(() => {
    const box = ref.current, el = box?.querySelector<HTMLButtonElement>("button.on");
    if (!box || !el) return;
    const place = () => setBlob({ l: el.offsetLeft, w: el.offsetWidth });
    place();
    if (box.scrollWidth > box.clientWidth) box.scrollLeft = el.offsetLeft - (box.clientWidth - el.offsetWidth) / 2;      // a narrow window: the choice made is in view
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(place) : null;
    ro?.observe(box);
    return () => ro?.disconnect();
  }, [value, options.map((o) => o.value).join()]);      // eslint-disable-line react-hooks/exhaustive-deps
  const move = (e: React.KeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key], n = options.length, at = options.findIndex((o) => o.value === value);
    const next = step ? (at + step + n) % n : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : -1;
    if (next < 0) return;
    e.preventDefault(); e.stopPropagation(); onChange(options[next].value);
    requestAnimationFrame(() => ref.current?.querySelectorAll<HTMLButtonElement>("button")[next]?.focus());
  };
  return (
    <div className="seg" role={tabs ? "tablist" : "radiogroup"} aria-label={label} ref={ref} onKeyDown={move}>
      <span className="seg-blob" aria-hidden="true" style={{ left: blob?.l ?? 0, width: blob?.w ?? 0 }} />
      {options.map((o) => { const on = o.value === value; return (
        <button key={o.value} type="button" className={on ? "on" : ""} tabIndex={on ? 0 : -1} onClick={() => onChange(o.value)}
          {...(tabs ? { role: "tab", "aria-selected": on, id: `${tabs}-${o.value}`, "aria-controls": on ? `${tabs}-panel` : undefined } : { role: "radio", "aria-checked": on })}>{o.label}</button>); })}
    </div>
  );
}
export const Panel = ({ tabs, value, children }: { tabs: string; value: string; children: ReactNode }) => <div role="tabpanel" id={`${tabs}-panel`} aria-labelledby={`${tabs}-${value}`} tabIndex={0} className="panel">{children}</div>;

export function Chip({ children, tone = "", color, icon, title }: { children: ReactNode; tone?: "" | "good" | "warning" | "serious" | "critical" | "accent"; color?: string; icon?: string; title?: string }) {
  return <span className={`chip ${tone}`} title={title} style={color ? ({ "--c": color } as any) : undefined}>{color && <i className="dot" />}{icon && <Icon name={icon} />}<span>{children}</span></span>;
}
export const VerdictChip = ({ verdict, sub, withheld }: { verdict?: string | null; sub?: string | null; withheld?: string | null }) =>
  withheld ? <Chip icon="hidden" title="Too few people asked about this for its outcome to be shown">Withheld: a small group</Chip>
    : verdict ? <Chip color={verdictColor(verdict)} title={verdictSays(verdict, sub)}>{verdictLine(verdict, sub)}</Chip> : <Chip>No verdict yet</Chip>;
type Tone = "" | "good" | "warning" | "serious" | "critical" | "accent";
const STATE_TONE: Record<string, Tone> = {
  awaiting_approval: "warning", check_at_target: "serious", held: "accent", approved: "accent", sending: "accent", handed_off: "good", watching: "accent", confirmed: "good", rejected: "", reverted: "serious", failed: "critical",
  review: "warning", learn: "good", close: "good", settled: "", notified: "accent", acknowledged: "good", awaiting_signoff: "warning", corrected: "good", withdrawn: "",
  passed: "good", inconclusive: "warning", helped: "good", harmed: "critical", waiting: "warning", applied: "good", expired: "", stale: "", proposed: "warning",
};
const STATE_ICON: Record<string, string> = { good: "check", warning: "clock", critical: "x", serious: "warn", accent: "info" };
/** The state of anything, in words. `kind` names the list the code is from. */
export function StateChip({ kind = "case_state", state, label }: { kind?: string; state?: string | null; label?: string }) {
  const tone = STATE_TONE[state || ""] || "";
  return <Chip tone={tone} icon={STATE_ICON[tone]}>{label || say(kind, state) || "Not known"}</Chip>;
}
/** The state of a fix. One that was taken back here can still be live where it was sent, and then "Rolled back" alone would be wrong. */
export function FixState({ f }: { f: any }) {
  const live = f.state === "reverted" && f.taken_back ? f.taken_back.live : false;
  return live === false ? <StateChip kind="fix_state" state={f.state} /> : <Chip tone="critical" icon="warn" title={f.taken_back.sentence}>{live ? "Taken back here, still live at its target" : "Taken back here, may still be live"}</Chip>;
}
/** A time as people say it, with the exact one on hover. */
export const When = ({ iso, exact }: { iso?: string | null; exact?: boolean }) => (iso ? <time dateTime={iso} title={stamp(iso)}>{exact ? clock(iso) : when(iso)}</time> : <span>–</span>);

export function Stat({ label, value, sub, color, icon, children, still, to }: { label: string; value: ReactNode; sub?: ReactNode; color?: string; icon?: string; children?: ReactNode; still?: boolean; to?: string }) {
  return (
    <Glass className={`stat ${to ? "goes" : ""}`} style={{ "--c": color } as any}>
      <div className="label">{icon && <Icon name={icon} size={16} />}{to ? <Link to={to} className="cover">{label}</Link> : label}</div>
      <div className="row between" style={{ alignItems: "flex-end" }}>
        <div className="grow"><div className="value num">{still ? value : <CountUp value={value} />}</div>{sub && <div className="sub">{sub}</div>}</div>
        {children}
      </div>
    </Glass>
  );
}

export function Banner({ tone = "info", children, icon, live }: { tone?: "info" | "good" | "warning" | "critical"; children: ReactNode; icon?: string; live?: boolean }) {
  return <div className={`banner ${tone}`} role={live ? (tone === "critical" ? "alert" : "status") : undefined}><Icon name={icon || (tone === "info" ? "info" : tone === "good" ? "check" : "warn")} /><div className="grow">{children}</div></div>;
}
export const Empty = ({ children, icon }: { children: ReactNode; icon?: string }) => <div className="empty">{icon && <Icon name={icon} size={22} />}<div>{children}</div></div>;
export function Loading({ rows = 3 }: { rows?: number }) {
  return <div className="grid" role="status" aria-busy="true" aria-label="Loading">{Array.from({ length: rows }).map((_, i) => <div key={i} className="skeleton" style={{ animationDelay: `${i * 0.12}s` }} />)}</div>;
}
export function Problem({ error, retry, status }: { error: string; retry?: () => void; status?: number }) {
  return <Banner tone={status === 403 || status === 404 ? "info" : "critical"} icon={status === 403 ? "lock" : undefined} live><b>{status === 403 ? "This is not open to your role." : status === 404 ? "There is nothing here that you may see." : "That did not load."}</b> {error}{retry && status !== 403 && status !== 404 && <> <button type="button" className="link" onClick={retry}>Try again</button></>}</Banner>;
}
/** A screen that breaks says so and leaves the menu and every other screen working. It is made anew with each address. */
export class Holds extends Component<{ children: ReactNode }, { broke: boolean }> {
  state = { broke: false };
  static getDerivedStateFromError() { return { broke: true }; }
  render() { return this.state.broke ? <div className="page"><h1>This screen broke</h1><Banner tone="critical" live><b>Nothing was changed.</b> What the server sent could not be shown. The other screens still work. <button type="button" className="link" onClick={() => window.location.reload()}>Load it again</button></Banner></div> : this.props.children; }
}
/** What a page shows before it has its data, or null when the page can go on. */
export const pending = (r: { data: any; error: string | null; status?: number; reload: () => void }, rows = 3): ReactNode => (r.data ? null : r.error ? <Problem error={r.error} status={r.status} retry={r.reload} /> : <Loading rows={rows} />);

/** A sentence in which the names of tables, metrics and columns are set in the fixed-width face, so that they read as names. */
export const Coded = ({ children }: { children?: string | null }) => <>{(children || "").split(/(\b[a-z][\w-]*(?:[.:][a-z]\w*)*_\w+(?:\.\w+)*|\b[a-z]\w*(?:\.[a-z]\w*){2,})/).map((p, i) => (i % 2 ? <span key={i} className="mono">{p}</span> : p))}</>;

export function Pips({ value, max = 3, color }: { value: number | null | undefined; max?: number; color?: string }) {
  return <span className="pips" style={{ "--c": color } as any} role="img" aria-label={value == null ? "not known" : `${value} of ${max}`}>{Array.from({ length: max }).map((_, i) => <i key={i} className={i < (value || 0) ? "on" : ""} />)}</span>;
}
export function Meter({ value, color, label }: { value: number | null | undefined; color?: string; label?: string }) {
  return <div className="meter" role="img" aria-label={label || pct(value)} style={{ "--c": color } as any}><i style={{ width: `${Math.max(0, Math.min(1, value || 0)) * 100}%` }} /></div>;
}

/* ---------- dialogs: the browser's own, so that focus stays inside, Escape closes and the rest of the page is
   out of reach. Focus goes back to where it was. ---------- */
/** When the last dialog closed. Somebody may still be typing into it: for a moment after, no letter is a command (Desk.tsx). */
export const dialogClosed = { at: -1e9 };
export function Sheet({ label, labelledby, className = "", onClose, locked, children }: { label?: string; labelledby?: string; className?: string; onClose: () => void; locked?: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const d = ref.current!, back = document.activeElement as HTMLElement | null;
    d.showModal();
    d.querySelector<HTMLElement>(".modal-body :is(input, select, textarea, .seg button.on):not(:disabled)")?.focus();        // where the work is, and not on Close: what is typed next goes there
    return () => { dialogClosed.at = performance.now(); if (d.open) d.close(); if (back?.isConnected && back !== document.body) back.focus(); else document.querySelector<HTMLElement>("main")?.focus(); };
  }, []);
  const close = () => { if (!locked) onClose(); };
  /* A browser may close a dialog by itself at the second Escape: the page is told, or the dialog is shown again. */
  return createPortal(
    <dialog ref={ref} className={className} aria-label={label} aria-labelledby={labelledby} aria-busy={locked || undefined} onKeyDown={(e) => { if (locked && e.key === "Escape") e.preventDefault(); }} onCancel={(e) => { e.preventDefault(); close(); }}
      onClose={(e) => { if (e.target !== e.currentTarget || !ref.current?.isConnected) return; locked ? ref.current.showModal() : onClose(); }} onMouseDown={(e) => { if (e.target === e.currentTarget) close(); }}>{children}</dialog>, document.body);
}
export function Modal({ title, children, onClose, footer, wide, locked }: { title: ReactNode; children: ReactNode; onClose: () => void; footer?: ReactNode; wide?: boolean; locked?: boolean }) {
  const id = useId();
  return (
    <Sheet className={`glass modal ${wide ? "wide" : ""}`} labelledby={id} onClose={onClose} locked={locked}>
      <div className="modal-in">
        <header><h2 id={id}>{title}</h2><Button kind="ghost" size="sm" icon="x" onClick={onClose} disabled={locked} title="Close" /></header>
        <div className="modal-body">{children}</div>
        {footer && <footer>{footer}</footer>}
      </div>
    </Sheet>
  );
}

/* Text somebody has started stays when they close the dialog or look at something else, until it is sent. It is kept
   in this page's memory only: nothing is written to the browser's storage. */
const started = new Map<string, any>();
export function useKept<T>(key: string, first: T): [T, (v: T) => void, () => void] {
  const [v, setV] = useState<T>(() => (started.has(key) ? started.get(key) : first));
  const was = useRef(key);
  if (was.current !== key) { was.current = key; const next = started.has(key) ? started.get(key) : first; if (next !== v) setV(next); }
  return [v, (n: T) => { started.set(key, n); setV(n); }, () => { started.delete(key); setV(first); }];
}

export const MIN_REASON = 10;
export function Field({ label, hint, children }: { label: ReactNode; hint?: ReactNode; children: ReactNode }) {
  return <label className="field"><span className="field-label">{label}{hint && <small>{hint}</small>}</span>{children}</label>;
}
/* A written reason, shared by every decision: how much is missing is said while typing. */
export function Reason({ value, onChange, label = "Your reason", placeholder, optional, rows = 3 }: { value: string; onChange: (v: string) => void; label?: string; placeholder?: string; optional?: boolean; rows?: number }) {
  const left = Math.max(0, MIN_REASON - value.trim().length);
  return (
    <Field label={label} hint={optional ? "Not required" : left ? `At least ${left} more character${left === 1 ? "" : "s"}` : `${num(value.length)} of 4,000`}>
      <textarea className="textarea" value={value} rows={rows} maxLength={4000} required={!optional} onChange={(e) => onChange(e.target.value)} placeholder={placeholder || "What you checked, and why you decide this. It is kept on the record under your name."} />
    </Field>
  );
}

/* The one dialog behind every decision: what will happen, the fields, a reason when one is needed, and the server's
   answer in the dialog itself when it says no. Ctrl or Cmd + Enter sends. Once it is sent it cannot be called back, so the
   dialog stays until the answer is there; if its page is gone by then, the answer is said beside the next one. `refused`
   is called when the server said no: what stands behind the dialog may be out of date. */
export function Ask({ title, children, go, kind = "primary", icon = "check", reason = true, reasonLabel, placeholder, keep, ready = true, send, refused, onClose, wide }: {
  title: ReactNode; children?: ReactNode; go: string; kind?: ButtonProps["kind"]; icon?: string; reason?: boolean | "optional"; reasonLabel?: string; placeholder?: string; keep: string; ready?: boolean;
  send: (reason: string) => Promise<string | { text: string; tone: Toast["tone"] } | void>; refused?: () => void; onClose: () => void; wide?: boolean;
}) {
  const [why, setWhy, forget] = useKept("ask:" + keep, "");
  const [busy, setBusy] = useState(false), [failed, setFailed] = useState<string | null>(null);
  const toast = useToast(), form = useId(), here = useRef(true);
  useEffect(() => { here.current = true; return () => { here.current = false; }; }, []);
  const may = ready && !busy && (reason !== true || why.trim().length >= MIN_REASON);
  const submit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!may) return;
    setBusy(true); setFailed(null);
    try { const said = await send(why.trim()); forget(); if (said) typeof said === "string" ? toast(said) : toast(said.text, said.tone); if (here.current) onClose(); }
    catch (x: any) {
      if (here.current) { setFailed(x.message); setBusy(false); } else toast(`Not done: ${x.message}`, "critical");
      refused?.();
    }
  };
  return (
    <Modal title={title} onClose={onClose} wide={wide} locked={busy} footer={<>{busy && <p className="small faint grow" role="status">On its way. It cannot be called back.</p>}<Button onClick={onClose} disabled={busy}>Cancel</Button><button type="submit" form={form} className={`btn ${kind}`} disabled={!may}><Icon name={icon} /><span>{busy ? "Working…" : go}</span></button></>}>
      <form id={form} className="stack" onSubmit={submit} onKeyDown={(e) => (e.ctrlKey || e.metaKey) && e.key === "Enter" && submit()}>
        {children}
        {reason && <Reason value={why} onChange={setWhy} label={reasonLabel} placeholder={placeholder} optional={reason === "optional"} />}
        {failed && <Banner tone="critical" live><b>Not done.</b> {failed}</Banner>}
      </form>
    </Modal>
  );
}

/* ---------- toasts. In the top layer, so that they are seen above a dialog. ---------- */
type Toast = { id: number; text: string; tone: "good" | "critical" | "info" };
const ToastCtx = createContext<(text: string, tone?: Toast["tone"]) => void>(() => {});
export const useToast = () => useContext(ToastCtx);
export function Toasts({ children }: { children: ReactNode }) {
  const [list, setList] = useState<Toast[]>([]);
  const box = useRef<HTMLDivElement>(null);
  usePointerLight();
  const push = useCallback((text: string, tone: Toast["tone"] = "good") => {
    const id = Date.now() + Math.random();
    setList((l) => [...l.slice(-3), { id, text, tone }]);
    setTimeout(() => setList((l) => l.filter((t) => t.id !== id)), tone === "critical" ? 9000 : 5500);
  }, []);
  useLayoutEffect(() => { const b = box.current as any; if (!b?.showPopover) return; if (b.matches(":popover-open")) b.hidePopover(); if (list.length) b.showPopover(); }, [list]);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" ref={box} role="status" aria-live="polite" {...({ popover: "manual" } as any)}>
        {list.map((t) => (
          <div key={t.id} className={`glass toast ${t.tone}`}><Icon name={t.tone === "critical" ? "warn" : t.tone === "good" ? "check" : "info"} /><span className="grow">{t.text}</span>
            <button type="button" className="toast-x" aria-label="Dismiss" onClick={() => setList((l) => l.filter((x) => x.id !== t.id))}><Icon name="x" size={14} /></button></div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

/* A dial: an instrument sunk into the panel. `value` is 0 to 1 along a 270 degree arc; the reading and its
   state are always written out, so the colour never carries the meaning alone. */
export function Dial({ value, reading, unit, label, sub, tone }: { value: number | null | undefined; reading: ReactNode; unit?: string; label: string; sub?: ReactNode; tone?: "good" | "warning" | "critical" | "" }) {
  const id = useId();
  const v = Math.max(0, Math.min(1, value ?? 0)), r = 44, full = 2 * Math.PI * r, arc = full * 0.75, len = Math.max(0.01, arc * v);
  const color = tone === "good" ? "var(--good)" : tone === "warning" ? "var(--warning)" : tone === "critical" ? "var(--critical)" : "var(--accent)";
  const end = ((135 + 270 * v) * Math.PI) / 180;
  return (
    <div className="dial" role="img" aria-label={`${label}: ${typeof reading === "string" || typeof reading === "number" ? reading : ""} ${unit || ""}`}>
      <div className="face" style={{ "--dc": color } as any}>
        <svg viewBox="0 0 100 100">
          <defs><linearGradient id={id} x1="0" y1="1" x2="1" y2="0"><stop offset="0" stopColor={color} stopOpacity="0.45" /><stop offset="1" stopColor={color} /></linearGradient></defs>
          {Array.from({ length: 28 }).map((_, i) => { const a = ((135 + (270 * i) / 27) * Math.PI) / 180; return <line key={i} x1={50 + 37 * Math.cos(a)} y1={50 + 37 * Math.sin(a)} x2={50 + (i % 9 === 0 ? 34 : 35.5) * Math.cos(a)} y2={50 + (i % 9 === 0 ? 34 : 35.5) * Math.sin(a)} stroke="var(--ink3)" strokeWidth="0.6" opacity={i / 27 <= v && value != null ? 0.9 : 0.35} />; })}
          <g transform="rotate(135 50 50)" fill="none" strokeWidth="5" strokeLinecap="round">
            <circle cx="50" cy="50" r={r} stroke="var(--grid)" strokeDasharray={`${arc} ${full}`} />
            {value != null && <circle className="arc" cx="50" cy="50" r={r} stroke={`url(#${id})`} strokeDasharray={`${len} ${full}`} style={{ "--len": `${len}px` } as any} />}
          </g>
          {value != null && <g className="arc-head"><circle cx={50 + r * Math.cos(end)} cy={50 + r * Math.sin(end)} r="5" fill={color} opacity="0.35" /><circle cx={50 + r * Math.cos(end)} cy={50 + r * Math.sin(end)} r="2.2" fill="#fff" /></g>}
        </svg>
        <div className="hub"><b className="num">{reading}</b>{unit && <small>{unit}</small>}</div>
      </div>
      <div className="cap">{label}{sub && <small>{sub}</small>}</div>
    </div>
  );
}

/* A liquid progress bar: a glass tube, a fill with a wave travelling along its surface, and the reading
   written beside it. `value` is 0 to 1. A thicker, more expressive sibling of <Meter>. */
export function LiquidBar({ value, color, label, reading, height = 18 }: { value: number; color?: string; label?: string; reading?: ReactNode; height?: number }) {
  const v = Math.max(0, Math.min(1, value || 0));
  return (
    <div className="row" style={{ gap: 10 }}>
      <div className="liquidbar grow" role="img" aria-label={label || `${Math.round(v * 100)}%`} style={{ "--c": color, height } as any}>
        <i style={{ transform: `translateX(${(v - 1) * 100}%)` }}>
          <svg viewBox="0 0 24 40" preserveAspectRatio="none" aria-hidden="true"><path className="slosh" d="M0 0h8c6 0 6 10 0 10s-6 10 0 10 6 10 0 10-6 10 0 10 6 10 0 10-6 10 0 10H0z" /></svg>
        </i>
      </div>
      {reading != null && <span className="num" style={{ fontWeight: 650, fontSize: 12.5, minWidth: 38, textAlign: "right" }}>{reading}</span>}
    </div>
  );
}

/** The page an address names: a whole number from 1. Anything else is the first page. */
export const pageOf = (q: URLSearchParams) => Math.max(1, Math.floor(Number(q.get("page"))) || 1);
/** A list can become shorter while somebody pages through it, and an old address can name a page that is no longer there.
    Then the last page is opened instead. True until that is done: an empty page is not an empty list. */
export function usePast(d: { page: number; pages: number } | null | undefined, go: (page: number) => void) {
  const last = Math.max(1, d?.pages || 1), past = !!d && d.page > last;
  useEffect(() => { if (past) go(last); }, [past, last]);      // eslint-disable-line react-hooks/exhaustive-deps
  return past;
}
export function Pager({ page, pages, total, size, onPage, noun = "case", nouns, order }: { page: number; pages: number; total: number; size: number; onPage: (p: number) => void; noun?: string; nouns?: string; order?: string }) {
  const from = total ? (page - 1) * size + 1 : 0, to = Math.min(total, page * size);
  return (
    <nav className="pager" aria-label={`Pages of ${nouns || noun + "s"}`}>
      <span className="num" role="status">{num(from)} to {num(to)} of {num(total)} {total === 1 ? noun : nouns || noun + "s"}{order ? `, ${order}` : ""}</span>
      {pages > 1 && <span className="row"><Button size="sm" icon="back" disabled={page <= 1} onClick={() => onPage(page - 1)} title="Previous page" /><span className="num">Page {num(page)} of {num(pages)}</span><Button size="sm" icon="arrow" disabled={page >= pages} onClick={() => onPage(page + 1)} title="Next page" /></span>}
    </nav>
  );
}
export { says };
