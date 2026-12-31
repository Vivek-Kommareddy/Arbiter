import { createContext, ReactNode, useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { VERDICTS, words } from "./api";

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
  target: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 16a4 4 0 100-8 4 4 0 000 8zM12 12h.01", send: "M4 12l16-8-6 16-3-6z", skip: "M5 5l8 7-8 7zM15 5v14M19 5v14", auto: "M12 3v3M12 18v3M4.2 7.5l2.6 1.5M17.2 15l2.6 1.5M4.2 16.5L6.8 15M17.2 9l2.6-1.5M12 8a4 4 0 100 8 4 4 0 000-8z",
};
export function Icon({ name, size }: { name: string; size?: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={P[name] || P.info} />
    </svg>
  );
}

/* ---------- surfaces. A plain <Glass> is a blurred card (e1). The stylesheet turns glass nested inside glass
   thin and clear (e0), stat tiles and agent cards into tinted hero tiles (e2), and dialogs and toasts into
   floating panes (e3). `level` asks for one of those by hand. See the top of styles.css. ---------- */
const reducedMotion = () => typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/* The colour field behind the glass. One small canvas (about 1/12 of the window each way), stretched by the
   browser, so the blobs are soft for free and a frame costs a few gradient fills. It draws at about 30 frames a
   second, stops while the tab is hidden, and draws a single still frame under prefers-reduced-motion. */
type Field = { base: string; mix: GlobalCompositeOperation; blobs: [rgb: string, alpha: number, radius: number][] };
const FIELD: { dark: Field; light: Field } = {
  dark: { base: "#060813", mix: "lighter", blobs: [["40,86,255", 0.5, 0.6], ["132,48,255", 0.44, 0.54], ["0,196,188", 0.3, 0.5], ["255,58,146", 0.25, 0.42], ["40,120,255", 0.18, 0.44], ["116,64,255", 0.16, 0.34]] },
  light: { base: "#eaeefa", mix: "source-over", blobs: [["127,176,255", 0.9, 0.62], ["194,162,255", 0.85, 0.56], ["127,230,210", 0.75, 0.5], ["255,179,207", 0.75, 0.44], ["255,211,166", 0.65, 0.42], ["160,190,255", 0.6, 0.38]] },
} as const;
const HOME = [[0.2, 0.12], [0.86, 0.2], [0.42, 0.95], [0.97, 0.86], [0.04, 0.7], [0.62, 0.48]];
export function Aurora() {
  const ref = useRef<HTMLCanvasElement>(null);
  const [host] = useState(() => (typeof document !== "undefined" ? document.querySelector(".aurora") : null));
  useEffect(() => {
    const cv = ref.current, ctx = cv?.getContext("2d", { alpha: false });
    if (!cv || !ctx) return;
    let frame = 0, n = 0, w = 0, h = 0;
    const size = () => { w = cv.width = Math.max(48, Math.ceil(window.innerWidth / 12)); h = cv.height = Math.max(32, Math.ceil(window.innerHeight / 12)); };
    const draw = (ms: number) => {
      const f = document.documentElement.dataset.theme === "light" ? FIELD.light : FIELD.dark, t = ms / 1000, d = Math.max(w, h);
      ctx.globalCompositeOperation = "source-over"; ctx.fillStyle = f.base; ctx.fillRect(0, 0, w, h);
      ctx.globalCompositeOperation = f.mix;
      f.blobs.forEach(([rgb, alpha, radius], i) => {
        // each blob wanders on its own slow loop and breathes a little, so the field never repeats visibly
        const a = t / (23 + i * 5.3) + i * 1.9, b = t / (31 + i * 4.1) + i * 0.7;
        const x = (HOME[i][0] + 0.2 * Math.sin(a) + 0.07 * Math.sin(b * 2.3)) * w, y = (HOME[i][1] + 0.18 * Math.cos(b) + 0.06 * Math.cos(a * 1.9)) * h;
        const r = radius * d * (1 + 0.14 * Math.sin(a * 1.3 + i));
        const g = ctx.createRadialGradient(x, y, 0, x, y, r);
        g.addColorStop(0, `rgba(${rgb},${alpha})`); g.addColorStop(0.45, `rgba(${rgb},${alpha * 0.5})`); g.addColorStop(1, `rgba(${rgb},0)`);
        ctx.fillStyle = g; ctx.fillRect(0, 0, w, h);
      });
    };
    const still = reducedMotion();
    const loop = (ms: number) => { frame = requestAnimationFrame(loop); if (n++ % 2 === 0) draw(ms); };
    const start = () => { cancelAnimationFrame(frame); if (still || document.hidden) draw(performance.now()); else frame = requestAnimationFrame(loop); };
    const resize = () => { size(); draw(performance.now()); };
    size(); start();
    const themed = new MutationObserver(() => draw(performance.now()));
    themed.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    window.addEventListener("resize", resize); document.addEventListener("visibilitychange", start);
    return () => { cancelAnimationFrame(frame); themed.disconnect(); window.removeEventListener("resize", resize); document.removeEventListener("visibilitychange", start); };
  }, []);
  return host ? createPortal(<canvas ref={ref} className="aurora-canvas" aria-hidden="true" />, host) : null;
}

/* One pointermove listener for the whole app. It writes the pointer position, relative to each glass surface
   under it, into --mx / --my; the stylesheet uses them for the light that follows the pointer. */
const LIT = ".glass, .item, .btn";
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
export function trackPointer(_e: React.PointerEvent<HTMLElement>) { /* kept for older callers; usePointerLight does this for every surface */ }

export function Glass({ children, className = "", pad = true, lift = false, style, onClick, as, level }: { children: ReactNode; className?: string; pad?: boolean; lift?: boolean; style?: React.CSSProperties; onClick?: () => void; as?: "section" | "div" | "aside"; level?: 0 | 1 | 2 | 3 }) {
  const Tag: any = as || "section";
  return <Tag className={`glass ${pad ? "pad" : ""} ${lift ? "lift" : ""} ${level != null && level !== 1 ? `e${level}` : ""} ${className}`} style={style} onClick={onClick}>{children}</Tag>;
}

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
  const text = grouped ? shown.toLocaleString(undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals }) : shown.toFixed(decimals);
  return <span className="count-up" aria-label={typeof value === "string" ? value : String(value)}>{m[1]}{text}{m[3]}</span>;
}

export function Button({ children, kind = "", size, icon, onClick, disabled, type = "button", title }: { children?: ReactNode; kind?: "" | "primary" | "good" | "danger" | "ghost"; size?: "sm"; icon?: string; onClick?: () => void; disabled?: boolean; type?: "button" | "submit"; title?: string }) {
  return (
    <button type={type} className={`btn ${kind} ${size || ""}`} onClick={onClick} disabled={disabled} title={title} aria-label={children ? undefined : title}>
      {icon && <Icon name={icon} />}{children && <span>{children}</span>}
    </button>
  );
}

export function Switch({ on, onChange, disabled, label, danger }: { on: boolean; onChange: (v: boolean) => void; disabled?: boolean; label: string; danger?: boolean }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} title={label} disabled={disabled} className={`switch ${danger ? "danger" : ""}`} onClick={() => onChange(!on)} />;
}

export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: ReactNode }[]; onChange: (v: T) => void; label: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [blob, setBlob] = useState<{ l: number; r: number } | null>(null);
  useLayoutEffect(() => {
    const box = ref.current, el = box?.querySelector<HTMLButtonElement>('button[aria-selected="true"]');
    if (!box || !el) return;
    const place = () => setBlob({ l: el.offsetLeft - 4, r: Math.max(0, box.clientWidth - 4 - el.offsetLeft - el.offsetWidth) });
    place();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(place) : null;
    ro?.observe(box);
    return () => ro?.disconnect();
  }, [value, options.length]);
  return (
    <div className="seg" role="tablist" aria-label={label} ref={ref}>
      <span className="seg-blob" aria-hidden="true" style={{ clipPath: blob ? `inset(0 ${blob.r}px 0 ${blob.l}px round 10px)` : "inset(0 100% 0 0 round 10px)" }} />
      {options.map((o) => <button key={o.value} role="tab" aria-selected={o.value === value} onClick={() => onChange(o.value)}>{o.label}</button>)}
    </div>
  );
}

export function Chip({ children, tone = "", color, icon }: { children: ReactNode; tone?: "" | "good" | "warning" | "serious" | "critical" | "accent"; color?: string; icon?: string }) {
  return <span className={`chip ${tone}`} style={color ? ({ "--c": color } as any) : undefined}>{color && <i className="dot" />}{icon && <Icon name={icon} />}{children}</span>;
}
export function VerdictChip({ verdict, sub }: { verdict?: string | null; sub?: string | null }) {
  if (!verdict) return <Chip>Under investigation</Chip>;
  const v = VERDICTS[verdict] || VERDICTS.unresolved;
  return <Chip color={v.color}>{v.label}{sub ? ` · ${words(sub)}` : ""}</Chip>;
}
const STATE_TONE: Record<string, any> = { awaiting_approval: "warning", check_at_target: "warning", approved: "accent", handed_off: "good", watching: "good", confirmed: "good", rejected: "critical", reverted: "serious", failed: "critical", review: "warning", learn: "good", close: "good",
  notified: "accent", acknowledged: "good", awaiting_signoff: "warning", corrected: "", passed: "good", skipped: "" };
const STATE_ICON: Record<string, string> = { good: "check", warning: "warn", critical: "x", serious: "warn", accent: "info" };
export function StateChip({ state, label }: { state?: string | null; label?: string }) {
  const tone = STATE_TONE[state || ""] || "";
  return <Chip tone={tone} icon={STATE_ICON[tone]}>{label || words(state) || "–"}</Chip>;
}

export function Stat({ label, value, sub, color, icon, children, still }: { label: string; value: ReactNode; sub?: ReactNode; color?: string; icon?: string; children?: ReactNode; still?: boolean }) {
  return (
    <Glass className="stat" lift style={{ "--c": color } as any}>
      <i className="orb" aria-hidden="true" />
      <div className="label">{icon && <Icon name={icon} size={16} />}{label}</div>
      <div className="row between" style={{ alignItems: "flex-end" }}>
        <div><div className="value num">{still ? value : <CountUp value={value} />}</div>{sub && <div className="sub">{sub}</div>}</div>
        {children}
      </div>
    </Glass>
  );
}

export function Banner({ tone = "info", children, icon }: { tone?: "info" | "warning" | "critical"; children: ReactNode; icon?: string }) {
  return <div className={`banner ${tone}`} role={tone === "critical" ? "alert" : "status"}><Icon name={icon || (tone === "info" ? "info" : "warn")} /><div className="grow">{children}</div></div>;
}
export const Empty = ({ children }: { children: ReactNode }) => <div className="empty">{children}</div>;
export function Loading({ rows = 3 }: { rows?: number }) {
  return <div className="grid" aria-busy="true" aria-label="Loading">{Array.from({ length: rows }).map((_, i) => <div key={i} className="skeleton" style={{ animationDelay: `${i * 0.12}s` }} />)}</div>;
}
export function Problem({ error, retry }: { error: string; retry?: () => void }) {
  return <Banner tone="critical"><b>That did not load.</b> {error} {retry && <button className="chip" style={{ marginLeft: 8 }} onClick={retry}>Try again</button>}</Banner>;
}
export function Pips({ value, max = 3, color }: { value: number; max?: number; color?: string }) {
  return <span className="pips" style={{ "--c": color } as any} role="img" aria-label={`${value} of ${max}`}>{Array.from({ length: max }).map((_, i) => <i key={i} className={i < value ? "on" : ""} />)}</span>;
}
export function Meter({ value, color, label }: { value: number; color?: string; label?: string }) {
  return <div className="meter" role="img" aria-label={label || `${Math.round(value * 100)}%`} style={{ "--c": color } as any}><i style={{ width: `${Math.max(0, Math.min(1, value)) * 100}%` }} /></div>;
}

export function Modal({ title, children, onClose, footer }: { title: string; children: ReactNode; onClose: () => void; footer?: ReactNode }) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);
  return (
    <div className="veil" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="glass pad modal" role="dialog" aria-modal="true" aria-label={title}>
        <div className="row between" style={{ marginBottom: 14 }}><h2>{title}</h2><Button kind="ghost" size="sm" icon="x" onClick={onClose} title="Close" /></div>
        <div className="stack" style={{ gap: 14 }}>{children}</div>
        {footer && <div className="row" style={{ justifyContent: "flex-end", marginTop: 18 }}>{footer}</div>}
      </div>
    </div>
  );
}

/* ---------- toasts ---------- */
type Toast = { id: number; text: string; tone: "good" | "critical" | "info" };
const ToastCtx = createContext<(text: string, tone?: Toast["tone"]) => void>(() => {});
export const useToast = () => useContext(ToastCtx);
export function Toasts({ children }: { children: ReactNode }) {
  const [list, setList] = useState<Toast[]>([]);
  usePointerLight();
  const push = useCallback((text: string, tone: Toast["tone"] = "good") => {
    const id = Date.now() + Math.random();
    setList((l) => [...l, { id, text, tone }]);
    setTimeout(() => setList((l) => l.filter((t) => t.id !== id)), tone === "critical" ? 7000 : 4200);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" aria-live="polite">
        {list.map((t) => (
          <div key={t.id} className="glass toast" style={{ borderColor: t.tone === "critical" ? "var(--critical)" : t.tone === "good" ? "var(--good)" : "var(--stroke-strong)" }}>
            <span style={{ color: t.tone === "critical" ? "var(--critical-ink)" : t.tone === "good" ? "var(--good-ink)" : "var(--accent)" }}><Icon name={t.tone === "critical" ? "warn" : t.tone === "good" ? "check" : "info"} /></span>
            <span>{t.text}</span>
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

/* A reason box that every approval and review shares: a written reason is required. */
export function ReasonBox({ value, onChange, label = "Written reason", min = 10, placeholder }: { value: string; onChange: (v: string) => void; label?: string; min?: number; placeholder?: string }) {
  const left = Math.max(0, min - value.trim().length);
  return (
    <div className="field">
      <label>{label} <span className="faint">(required{left ? `, ${left} more character${left === 1 ? "" : "s"}` : ""})</span></label>
      <textarea className="textarea" value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder || "What you checked and why you decided this. It is kept in the approval record."} />
    </div>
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

export function Pager({ page, pages, total, size, onPage, noun = "case" }: { page: number; pages: number; total: number; size: number; onPage: (p: number) => void; noun?: string }) {
  const from = total ? (page - 1) * size + 1 : 0, to = Math.min(total, page * size);
  return (
    <div className="pager">
      <span className="num">{from.toLocaleString()} to {to.toLocaleString()} of {total.toLocaleString()} {noun}{total === 1 ? "" : "s"}, highest priority first</span>
      <span className="row"><Button size="sm" icon="back" disabled={page <= 1} onClick={() => onPage(page - 1)} title="Previous page" /><span className="num">Page {page} of {pages}</span><Button size="sm" icon="arrow" disabled={page >= pages} onClick={() => onPage(page + 1)} title="Next page" /></span>
    </div>
  );
}
