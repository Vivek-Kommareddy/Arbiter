/* One way to write a number, a share, a figure and a time, for every screen. The text of the app is English, so are the
   separators and the names of the months: a screen shared between two people reads the same for both. A value that is
   not known is a dash, never an empty space and never a zero. */

export const NONE = "–";
const EN = "en-US";
type N = number | null | undefined;
const known = (v: N): v is number => typeof v === "number" && Number.isFinite(v);

/** A count: 1,204. */
export const num = (v: N) => (known(v) ? Math.round(v).toLocaleString(EN) : NONE);
/** A figure somebody asked for: whole from 1,000 up, two decimals at most below. */
export const fig = (v: N) => (known(v) ? (Math.abs(v) >= 1000 ? Math.round(v) : +v.toFixed(Math.abs(v) < 1 ? 3 : 2)).toLocaleString(EN, { maximumFractionDigits: 3 }) : NONE);
/** A share between 0 and 1. Small ones keep a decimal, so that 0.4% never reads as nothing. */
export const pct = (v: N, d?: number) => (known(v) ? (v * 100).toFixed(d ?? (v !== 0 && Math.abs(v) < 0.1 && !Number.isInteger(+(v * 100).toFixed(4)) ? 1 : 0)) + "%" : NONE);
/** A fixed number of decimals: priorities, bits. */
export const dec = (v: N, d = 1) => (known(v) ? (+v.toFixed(d) || 0).toLocaleString(EN, { minimumFractionDigits: d, maximumFractionDigits: d }) : NONE);
/** What work cost. */
export const units = (v: N) => (known(v) ? `${dec(v, Math.abs(v) >= 100 ? 0 : 2)} units` : NONE);
/** The figure somebody typed, as the number it stands for, or null when it is not one. The app writes 1,200.5; many people
    write 1.200,5 or 1 200,5. A mark that stands three digits before the end and alone is read as this app writes it:
    1,200 is one thousand two hundred, 1.200 is one and two tenths. So show how it was read beside the field. */
export function figure(text: string): number | null {
  const s = text.trim().replace(/^[-\u2212]/, "-"), whole = (t: string, mark: string) => t.split(mark).every((g, i, all) => (i ? /^\d{3}$/ : all.length > 1 ? /^\d{1,3}$/ : /^\d+$/).test(g));
  const body = s.replace(/^-/, "").replace(/^(\d{1,3})((?:[ '\u2019\u00a0\u202f]\d{3})+)(?!\d)/, (_, a, b) => a + b.replace(/\D/g, ""));
  if (!/^[\d.,]*\d$/.test(body)) return null;
  const comma = body.lastIndexOf(","), dot = body.lastIndexOf("."), last = Math.max(comma, dot), marks = body.replace(/\d/g, "");
  const decimal = last < 0 || (marks.length > 1 && new Set(marks).size === 1) || (marks === "," && whole(body, ",") && !/^0/.test(body)) ? "" : body[last];
  const front = decimal ? body.slice(0, last) : body, back = decimal ? body.slice(last + 1) : "", group = decimal === "," ? "." : decimal === "." ? "," : marks[0] || ",";
  if (!whole(front || "0", group)) return null;
  const n = Number(`${s[0] === "-" ? "-" : ""}${(front || "0").split(group).join("")}${back ? "." + back : ""}`);
  return Number.isFinite(n) ? n : null;
}
/** The same number written out in full, so that somebody sees how their figure was read. */
export const exactly = (n: number) => n.toLocaleString(EN, { maximumFractionDigits: 20 });
/** 1 case, 2 cases. */
export const count = (n: N, one: string, many = one + "s") => `${num(n)} ${n === 1 ? one : many}`;

const at = (iso?: string | null) => { if (!iso) return null; const d = new Date(iso.length === 10 ? iso + "T00:00:00" : iso); return Number.isNaN(d.getTime()) ? null : d; };
const thisYear = (d: Date) => d.getFullYear() === new Date().getFullYear();
/** Dec 31, or Dec 31, 2025 when it is another year. */
export const day = (iso?: string | null) => { const d = at(iso); return d ? d.toLocaleDateString(EN, { month: "short", day: "numeric", ...(thisYear(d) ? {} : { year: "numeric" }) }) : NONE; };
/** Dec 31, 14:05. Where only the day is told, only the day is shown: it was not midnight. */
export const clock = (iso?: string | null) => { const d = at(iso); return d && iso!.length === 10 ? day(iso) : d ? `${day(iso)}, ${d.toLocaleTimeString(EN, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" })}` : NONE; };
/** With the seconds and the zone: for a record somebody may quote. */
export const stamp = (iso?: string | null) => { const d = at(iso); return d ? d.toLocaleString(EN, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23", timeZoneName: "short" }) : NONE; };

/** How long: 40 min, 7 h, 3 d. */
export function long(seconds: N) {
  if (!known(seconds)) return NONE;
  const s = Math.max(0, seconds);
  return s < 60 ? "under 1 min" : s < 3600 ? `${Math.round(s / 60)} min` : s < 86400 * 2 ? `${dec(s / 3600, s < 36000 && Math.round(s / 360) % 10 ? 1 : 0)} h` : `${Math.round(s / 86400)} d`;
}
export const hours = (h: N) => long(known(h) ? h * 3600 : null);
/** Ago up to two weeks, then the date. A time to come says so. */
export function when(iso?: string | null) {
  const d = at(iso);
  if (!d) return NONE;
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < -60) return s > -86400 * 14 ? `in ${long(-s)}` : day(iso);
  return s < 60 ? "just now" : s < 86400 * 14 ? `${long(s)} ago` : day(iso);
}
/** A due time: "due in 5 h", "2 d late". */
export function due(iso?: string | null) {
  const d = at(iso);
  if (!d) return "no due time";
  const s = (d.getTime() - Date.now()) / 1000;
  return s >= 0 ? `due in ${long(s)}` : `${long(-s)} late`;
}
export const between = (from?: string | null, to?: string | null) => { const a = at(from), b = to ? at(to) : new Date(); return a && b ? long((b.getTime() - a.getTime()) / 1000) : NONE; };
/** The person before the @. The whole address is one hover away. */
export const person = (who?: string | null) => (who ? who.split("@")[0] : NONE);
/** A sentence of the server's with its bare dates written like every other date. */
export const prose = (text?: string | null) => (text || "").replace(/\b\d{4}-\d{2}-\d{2}\b(?!T)/g, (d) => day(d));
