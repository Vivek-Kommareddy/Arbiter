import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { STATES, useApi, VERDICT_ORDER } from "../api";
import { Button, Empty, Glass, Icon, pageOf, Pager, pending, Segmented, usePast } from "../ui";
import { say, words } from "../words";
import { CaseItem, PageHead } from "./common";

const QUICK = [["open", "Open"], ["review", "Need a reviewer"], ["learn", "Closed"], ["all", "All"]];
export function Cases() {
  const [q, setQ] = useSearchParams(), [typed, setTyped] = useState(q.get("q") || ""), state = q.get("state") || "open", page = pageOf(q);
  const set = (n: Record<string, string>) => setQ((old) => { const p = new URLSearchParams(old); if (!("page" in n)) p.delete("page"); Object.entries(n).forEach(([k, v]) => (v ? p.set(k, v) : p.delete(k))); return p; }, { replace: "q" in n || past });
  useEffect(() => { if (typed.trim() === (q.get("q") || "")) return; const t = setTimeout(() => set({ q: typed.trim() }), 300); return () => clearTimeout(t); }, [typed]);      // eslint-disable-line react-hooks/exhaustive-deps
  const p = new URLSearchParams({ page: String(page), page_size: "25" });
  if (state !== "all") p.set("state", state);
  ["cause", "domain", "q", "planted"].forEach((k) => q.get(k) && p.set(k, q.get(k)!));
  const r = useApi(`/cases?${p}`), d = r.data, filtered = ["cause", "domain", "q", "planted"].some((k) => q.get(k));
  const past = usePast(d, (n) => set({ page: n > 1 ? String(n) : "" }));
  return (
    <div className="page">
      <PageHead title="Cases">One case for each problem. Reports of the same question join the same case, so this counts problems, not complaints.</PageHead>
      <Glass label="Filters" className="stack">
        <div className="row wrap"><label className="searchbox grow"><Icon name="search" size={16} /><span className="sr">Search</span><input className="input" placeholder="Words of the question, or a case id" value={typed} onChange={(e) => setTyped(e.target.value)} /></label>
          <Segmented label="Which cases" value={QUICK.some(([k]) => k === state) ? state : "all"} onChange={(v) => set({ state: v === "open" ? "" : v })} options={QUICK.map(([value, label]) => ({ value, label }))} /></div>
        <div className="row wrap filters">
          <select className="select" value={q.get("cause") || ""} onChange={(e) => set({ cause: e.target.value })} aria-label="Verdict"><option value="">Any verdict</option>{VERDICT_ORDER.map((v) => <option key={v} value={v}>{say("verdict", v)}</option>)}</select>
          <select className="select" value={QUICK.some(([k]) => k === state && k !== "review" && k !== "learn") ? "" : state} onChange={(e) => set({ state: e.target.value })} aria-label="Step"><option value="">Any step</option>{STATES.map((s) => <option key={s} value={s}>{say("case_state", s)}</option>)}</select>
          <select className="select" value={q.get("domain") || ""} onChange={(e) => set({ domain: e.target.value })} aria-label="Subject area"><option value="">Any subject area</option>{(d?.domains || []).map((x: string) => <option key={x} value={x}>{words(x)}</option>)}</select>
          <label className="row small"><input type="checkbox" checked={q.get("planted") === "true"} onChange={(e) => set({ planted: e.target.checked ? "true" : "" })} />Only planted tests</label>
          {filtered && <Button size="sm" kind="ghost" icon="x" onClick={() => { setTyped(""); setQ({}); }}>Clear</Button>}
        </div>
      </Glass>
      {!d || past ? pending({ ...r, data: null }) : d.cases.length ? <><div className="list" aria-busy={r.loading}>{d.cases.map((c: any) => <CaseItem key={c.case_id} c={c} />)}</div><Pager page={d.page} pages={d.pages} total={d.total} size={d.page_size} onPage={(n) => set({ page: String(n) })} /></> : <Glass><Empty icon="cases">No case matches.</Empty></Glass>}
    </div>
  );
}
