import { useCallback, useEffect, useRef, useState } from "react";

const ROLE_KEY = "arbiter.devRole";
export const devRole = () => localStorage.getItem(ROLE_KEY) || "admin";
export const setDevRole = (r: string) => localStorage.setItem(ROLE_KEY, r);

export async function api<T = any>(path: string, init?: { method?: string; body?: any }): Promise<T> {
  const res = await fetch("/api" + path, {
    method: init?.method || "GET",
    headers: { "Content-Type": "application/json", "X-Arbiter-Dev-Role": devRole() },
    body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try { const j = await res.json(); detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch { /* not JSON */ }
    throw new Error(detail || `Request failed (${res.status})`);
  }
  return res.json();
}

export function useApi<T = any>(path: string | null, deps: any[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(!!path);
  const seq = useRef(0);
  const reload = useCallback(async () => {
    if (!path) return;
    const mine = ++seq.current;
    setLoading(true);
    try {
      const d = await api<T>(path);
      if (mine === seq.current) { setData(d); setError(null); }
    } catch (e: any) {
      if (mine === seq.current) setError(e.message);
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, [path]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { reload(); }, [reload, ...deps]);
  return { data, error, loading, reload };
}

export const VERDICTS: Record<string, { label: string; short: string; color: string }> = {
  ai_wrong: { label: "The AI is wrong", short: "AI wrong", color: "var(--s1)" },
  data_wrong: { label: "The data is wrong", short: "Data wrong", color: "var(--s2)" },
  belief_wrong: { label: "The belief is wrong", short: "Belief gap", color: "var(--s3)" },
  org_disagrees: { label: "The organization disagrees", short: "Contested", color: "var(--s4)" },
  unresolved: { label: "Unresolved", short: "Unresolved", color: "var(--s-neutral)" },
};
export const VERDICT_ORDER = ["ai_wrong", "data_wrong", "belief_wrong", "org_disagrees", "unresolved"];
export const STATES = ["open", "enrich", "investigate", "verdict", "review", "act", "prove", "close", "learn"];
export const FIX_LABEL: Record<string, string> = {
  ontology_page: "Draft ontology page", agent_instruction: "Agent instruction or example", clarification_rule: "Clarification rule",
  access_request: "Access request", data_incident: "Data incident", reply: "Reply to the rater", decision_brief: "Decision brief",
  follow_up: "Follow-up question", explanation: "Explanation of a belief", recall_notice: "Recall notice",
};
export const words = (s?: string | null) => (s || "").replace(/_/g, " ");
export const pct = (v?: number | null, d = 0) => (v == null ? "–" : (v * 100).toFixed(d) + "%");
export const num = (v?: number | null) => (v == null ? "–" : Math.abs(v) >= 1000 || Number.isInteger(v) ? Math.round(v).toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 1 }));
export function when(iso?: string | null) {
  if (!iso) return "–";
  const d = new Date(iso), s = (Date.now() - d.getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 86400 * 14) return `${Math.floor(s / 86400)} d ago`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
export const clock = (iso?: string | null) => (iso ? new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "–");
