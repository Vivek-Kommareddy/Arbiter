import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, num, pct, VERDICTS, VERDICT_ORDER, words } from "../api";
import { LiquidGauge, TrendLine, TrustMap, VerdictBars } from "../charts";
import { Banner, Button, Chip, Empty, Glass, Loading, Problem, Stat } from "../ui";
import { CaseItem, Lifecycle, PageHead } from "./common";

function KnownIssue() {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const go = useNavigate();
  const ask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!q.trim()) return;
    setBusy(true);
    try { setRes(await api(`/known-issues/lookup?q=${encodeURIComponent(q)}`)); } catch (err: any) { setRes({ error: err.message }); } finally { setBusy(false); }
  };
  return (
    <Glass style={{ alignSelf: "start" }}>
      <h2>Known-issue lookup</h2>
      <p className="muted" style={{ fontSize: 13, margin: "4px 0 12px" }}>Before trusting an answer, check whether questions like it are already under investigation.</p>
      <form className="row" onSubmit={ask}>
        <input className="input" placeholder="Type a question as you would ask Genie One" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Question to look up" />
        <Button kind="primary" icon="search" type="submit" disabled={busy}>Check</Button>
      </form>
      {res && (res.error ? <div style={{ marginTop: 12 }}><Banner tone="critical">{res.error}</Banner></div> : res.known_issue ? (
        <div style={{ marginTop: 12 }}><Banner tone="warning"><b>Known issue ({VERDICTS[res.kind]?.label.toLowerCase() || "under investigation"}).</b> {res.advice}{" "}
          <button className="chip" onClick={() => go(`/cases/${res.case_id}`)}>Open the case</button></Banner></div>
      ) : <div style={{ marginTop: 12 }}><Banner>No open issue matches this question.</Banner></div>)}
    </Glass>
  );
}

export function Overview({ data }: { data: any }) {
  const d = data.data;
  if (data.error && !d) return <Problem error={data.error} retry={data.reload} />;
  if (!d) return <Loading rows={4} />;
  const k = d.kpis, counts = Object.fromEntries(d.states.map((s: any) => [s.state, s.count]));
  const total = VERDICT_ORDER.reduce((s, v) => s + (d.verdict_totals[v] || 0), 0);
  return (
    <div className="page">
      <PageHead title="How much can Genie One be trusted today?">Every thumbs-down and every silent failure becomes a case. Each case ends in one of five verdicts, a proven fix, and a person's decision.</PageHead>
      {d.controls.stopped && <Banner tone="critical" icon="stop"><b>The stop switch is on.</b> Nothing leaves Arbiter and no fix is handed off until an admin turns it off.</Banner>}
      {d.controls.safe_mode && <Banner tone="warning"><b>Safe mode.</b> A critical dependency failed its health check, so reruns and outbound actions are paused.</Banner>}
      {(() => {
        const open = d.alerts.filter((a: any) => !a.seen);
        if (!open.length) return null;
        const kinds: Record<string, number> = {};
        open.forEach((a: any) => { kinds[a.kind] = (kinds[a.kind] || 0) + 1; });
        return <Banner tone="warning"><b>{open.length}{open.length >= 8 ? " or more" : ""} alert{open.length === 1 ? "" : "s"} not seen yet:</b> {Object.entries(kinds).map(([k, n]) => `${words(k)}${n > 1 ? ` ×${n}` : ""}`).join(", ")}. Latest: {open[0].message} <Link to="/incidents">Open incidents</Link></Banner>;
      })()}

      <div className="grid cols-4">
        <Stat label="Satisfaction estimate" value={pct(k.satisfaction)} sub={`${num(k.turns)} turns · ${k.thumbs_up} up · ${k.thumbs_down} down`} color="var(--s1)" icon="pulse"><LiquidGauge value={k.satisfaction} size={74} label="Satisfaction" /></Stat>
        <Stat label="Open cases" value={k.open_cases} sub={`${k.awaiting_review} waiting for a reviewer`} color="var(--s3)" icon="cases" />
        <Stat label="Awaiting approval" value={k.awaiting_approval} sub="fixes drafted, proven where needed" color="var(--warning)" icon="desk" />
        <Stat label="Silent failures found" value={k.silent_failures} sub={`${k.recalls_pending} recall${k.recalls_pending === 1 ? "" : "s"} pending`} color="var(--s2)" icon="thumbDown" />
      </div>

      <Glass>
        <div className="row between" style={{ marginBottom: 6 }}><h2>Where cases are in their life</h2><span className="faint" style={{ fontSize: 12 }}>count of cases in each state</span></div>
        <Lifecycle counts={counts} />
      </Glass>

      <div className="grid cols-2">
        <Glass><h2>Satisfaction, last 30 days</h2><p className="muted" style={{ fontSize: 12.5, margin: "2px 0 10px" }}>An estimate from explicit thumbs and behaviour signals, per day.</p><TrendLine data={d.trend} /></Glass>
        <Glass><h2>Verdicts issued</h2><p className="muted" style={{ fontSize: 12.5, margin: "2px 0 10px" }}>{total} verdicts. Most complaints are not the AI's fault alone; each verdict has a different owner.</p><VerdictBars data={d.verdict_mix} /></Glass>
      </div>

      <div className="grid cols-21">
        <Glass><h2>Demand and trust by domain</h2><p className="muted" style={{ fontSize: 12.5, margin: "2px 0 10px" }}>Where people ask the most, and how far the answers there can be trusted.</p><TrustMap data={d.demand} /></Glass>
        <div className="grid">
          <Glass>
            <h2>Value, last {d.value.days} days</h2>
            <dl className="kv" style={{ marginTop: 10 }}>
              <dt>Trusted answers</dt><dd className="num">{num(d.value.trusted_answers)} of {num(d.value.turns)}</dd>
              <dt>Cost per trusted answer</dt><dd className="num">{d.value.cost_per_trusted_answer} units</dd>
              <dt>Settled without an analyst</dt><dd className="num">{d.value.settled_without_analyst}</dd>
              <dt>Decisions protected by recalls</dt><dd className="num">{d.value.decisions_protected}</dd>
              <dt>Investigation spend</dt><dd className="num">{d.value.spend} units</dd>
            </dl>
          </Glass>
          <Glass>
            <h2>Switches</h2>
            <div className="row wrap" style={{ marginTop: 10 }}>
              <Chip tone={d.controls.reruns ? "good" : ""} icon={d.controls.reruns ? "check" : "lock"}>Reruns {d.controls.reruns ? "on" : "off"}</Chip>
              <Chip tone={d.controls.outbound ? "good" : ""} icon={d.controls.outbound ? "check" : "lock"}>Outbound {d.controls.outbound ? "on" : "off"}</Chip>
              <Chip tone={d.controls.auto_mode ? "accent" : ""} icon={d.controls.auto_mode ? "auto" : "lock"}>Auto mode {d.controls.auto_mode ? "on" : "off"}</Chip>
            </div>
            <p className="faint" style={{ fontSize: 12, marginTop: 10 }}>All three ship switched off. An admin turns them on under Admin.</p>
          </Glass>
        </div>
      </div>

      <div className="grid cols-21">
        <Glass><h2 style={{ marginBottom: 12 }}>Highest-priority cases</h2>{d.recent.length ? <div className="list">{d.recent.map((c: any) => <CaseItem key={c.case_id} c={c} />)}</div> : <Empty>No open cases.</Empty>}</Glass>
        <KnownIssue />
      </div>
    </div>
  );
}
