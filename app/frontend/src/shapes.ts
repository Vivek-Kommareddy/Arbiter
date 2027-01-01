import known from "./shapes.json";

/* The one place where an answer is checked. shapes.json says what each address sends; it is learned from the app itself, and a test
   fails when the two differ (tests/interface/shapes.py, which also explains the notation). A part that is not what it should be is
   replaced by an empty one and named, so that the rest of the page stands. An answer of which hardly anything fits is not shown. */

type Shape = string | [Shape] | [Shape, null] | { [key: string]: Shape | null };
const paths = Object.entries(known as unknown as Record<string, Shape>).map(([k, shape]) => ({ shape, at: new RegExp("^" + k.replace(/:\w+/g, "[^/]+") + "$") }));
const KIND: Record<string, string> = { s: "string", n: "number", b: "boolean" };
const plain = (v: unknown): v is Record<string, any> => !!v && typeof v === "object" && !Array.isArray(v);

/** An empty thing of this shape. A figure that is not known is null and never nought, but for the places in a list. */
function blank(s: Shape, key = ""): any {
  if (typeof s === "string") return s === "s" ? "" : s === "b" ? false : s === "n" && /^(page|pages|page_size|total)$/.test(key) ? 0 : null;
  if (Array.isArray(s)) return s.length === 2 ? null : [];
  return "" in s ? null : Object.fromEntries(Object.entries(s).filter(([k]) => k !== "*" && !k.endsWith("?")).map(([k, x]) => [k, blank(x as Shape, k)]));
}

/** `v` with every part that does not fit replaced. Calls `bad` for each, and for a row of a list leaves the row out. */
function mend(s: Shape, v: any, bad: () => void, key = ""): any {
  const no = () => { bad(); return blank(s, key); };
  if (typeof s === "string") return s === "x" || v === null || typeof v === KIND[s] ? v : no();
  if (Array.isArray(s)) return v === null && s.length === 2 ? v : !Array.isArray(v) ? no() : v.filter((x) => { const ok = typeof s[0] === "string" || (Array.isArray(s[0]) ? Array.isArray(x) : plain(x)); if (!ok) bad(); return ok; }).map((x) => mend(s[0], x, bad, key));
  if (v === null && "" in s) return v;
  if (!plain(v)) return no();
  if (s["*"]) return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, mend(s["*"] as Shape, x, bad, k)]));
  const out: Record<string, any> = { ...v };
  for (const [k, x] of Object.entries(s)) {
    const name = k.replace(/\?$/, "");
    if (!k) continue;
    if (name in v) out[name] = mend(x as Shape, v[name], bad, name); else if (name === k) { bad(); out[name] = blank(x as Shape, name); }
  }
  return out;
}

/** The answer as the page may use it, and the parts of it that could not be read. Null when nothing can be made of it. */
export function fit(path: string, body: any): { data: any; lost: string[] } | null {
  const s = paths.find((p) => p.at.test(path.split("?")[0]))?.shape as Record<string, Shape> | undefined;
  if (!s) return { data: body, lost: [] };
  if (!plain(body)) return null;
  const lost = new Set<string>(), out: Record<string, any> = { ...body }, must = Object.keys(s).filter((k) => !k.endsWith("?"));
  if (must.length && must.filter((k) => k in body).length * 2 < must.length) return null;
  for (const [k, x] of Object.entries(s)) {
    const name = k.replace(/\?$/, "");
    if (name in body) out[name] = mend(x, body[name], () => lost.add(name), name); else if (name === k) { lost.add(name); out[name] = blank(x, name); }
  }
  return { data: out, lost: [...lost] };
}
