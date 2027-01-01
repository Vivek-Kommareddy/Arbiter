import { useCallback, useEffect, useRef, useState } from "react";
import { fit } from "./shapes";
export { clock, day, dec, due, fig, long, num, pct, units, when } from "./format";
export { words } from "./words";

/* In the simulator the role and the person are chosen in the top bar. In a workspace the platform says who it is
   and the server ignores both headers. */
const keep = (key: string, fallback: string) => ({ get: () => localStorage.getItem(key) || fallback, set: (v: string) => localStorage.setItem(key, v) });
export const role = keep("arbiter.devRole", "admin"), user = keep("arbiter.devUser", "");

export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

/* A 422 lists what is wrong with each field. The rest is a sentence, and begins like one. */
const sentence = (detail: any): string => typeof detail === "string" ? detail.charAt(0).toUpperCase() + detail.slice(1) : Array.isArray(detail) ? detail.map((d) => `${(d.loc || []).slice(1).join(".") || "The request"}: ${d.msg}`).join("; ") : "";

export async function call(path: string, init?: { method?: string; body?: any }): Promise<{ status: number; body: any; headers: Headers }> {
  let res: Response;
  try {
    res = await fetch("/api" + path, {
      method: init?.method || "GET",
      headers: { "Content-Type": "application/json", "X-Arbiter-Dev-Role": role.get(), ...(user.get() ? { "X-Arbiter-Dev-User": user.get() } : {}) },
      body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
    });
  } catch { throw new ApiError("Arbiter did not answer. Check the connection and try again.", 0); }
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(sentence(body?.detail) || res.statusText || `The request failed (${res.status}).`, res.status);
  return { status: res.status, body, headers: res.headers };
}
/* Whatever is read is held against the shape the page expects (shapes.ts). `lost` names the parts that could not be read. */
async function read(path: string): Promise<{ data: any; lost: string[] }> {
  const body = (await call(path)).body, r = fit(path, body);
  if (!r) throw new ApiError("Arbiter answered, but in a form this page does not know, so nothing of it is shown. The app and the server may be of different versions.", 0);
  return r;
}
export const api = async <T = any>(path: string, init?: { method?: string; body?: any }): Promise<T> => (init?.method && init.method !== "GET" ? (await call(path, init)).body : (await read(path)).data);
export const post = <T = any>(path: string, body?: any) => api<T>(path, { method: "POST", body });

/** A change that may need a second admin. Says in one sentence what happened. */
export async function change(path: string, method: "PUT" | "POST", body: any, done: string): Promise<{ text: string; waiting: boolean; body: any }> {
  const r = await call(path, { method, body }), b = r.body || {}, waiting = r.status === 202 || b.state === "waiting";
  const part = waiting && Object.keys(b.applied || {}).length > 0;
  return { body: b, waiting, text: !waiting ? done : `${part ? "Part of it is done. The rest is" : "Asked for. It is"} waiting for a second admin, under Changes.` };
}

/* What the page on the screen could not read, by address. One banner says it (App.tsx), so that no page has to. */
const unread = new Map<string, string[]>(), told = new Set<() => void>();
const note = (path: string, lost: string[]) => { if (!lost.length && !unread.has(path)) return; lost.length ? unread.set(path, lost) : unread.delete(path); told.forEach((f) => f()); };
export function useUnread(): string[] {
  const [, again] = useState(0);
  useEffect(() => { const f = () => again((n) => n + 1); told.add(f); return () => { told.delete(f); }; }, []);
  return [...new Set([...unread.values()].flat())];
}

/** Read one address. `data` stays on screen while the next page of a list loads; with `own` it is dropped, because
    showing one item under the address of another would be wrong. */
export function useApi<T = any>(path: string | null, deps: any[] = [], own = false) {
  const [got, setGot] = useState<{ path: string; data: T } | null>(null);
  const [failed, setFailed] = useState<{ path: string; error: ApiError } | null>(null);
  const [loading, setLoading] = useState(!!path);
  const seq = useRef(0);
  const reload = useCallback(async () => {
    const mine = ++seq.current;
    if (!path) { setLoading(false); return; }
    setLoading(true);
    try {
      const { data, lost } = await read(path);
      if (mine === seq.current) { setGot({ path, data }); setFailed(null); note(path, lost); }
    } catch (e: any) {
      if (mine === seq.current) setFailed({ path, error: e });
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, [path]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { reload(); }, [reload, ...deps]);
  useEffect(() => () => { if (path) note(path, []); }, [path]);
  useEffect(() => () => { seq.current++; }, []);      // an answer that arrives after the page is gone is nobody's
  const error = failed?.path === path ? failed.error : null, data = got && (got.path === path || (!own && !error)) ? got.data : null;      // a page that cannot be read does not go on showing the page before it
  return { data, from: got?.path, error: error ? error.message : null, status: error ? error.status : 0, loading: loading || (!!path && !data && !error), reload };
}

export const VERDICT_ORDER = ["ai_wrong", "data_wrong", "belief_wrong", "org_disagrees", "unresolved"];
const COLOR: Record<string, string> = { ai_wrong: "var(--s1)", data_wrong: "var(--s2)", belief_wrong: "var(--s3)", org_disagrees: "var(--s4)", unresolved: "var(--s-neutral)" };
export const verdictColor = (v?: string | null) => COLOR[v || ""] || "var(--s-neutral)";
export const STATES = ["open", "enrich", "investigate", "verdict", "review", "act", "prove", "close", "learn"];
