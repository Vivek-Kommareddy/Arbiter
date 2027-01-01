import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { api, VERDICT_ORDER } from "../api";
import { TrendLine, TrustMap, VerdictBars, LiquidGauge } from "../charts";
import { count, num, pct, units } from "../format";
import { Banner, Button, Chip, Empty, Glass, Head, pending, Stat } from "../ui";
import { say, says } from "../words";
import { CaseItem, Lifecycle, PageHead } from "./common";

function KnownIssue() {
  const [q, setQ] = useState(""), [res, setRes] = useState<any>(null), [busy, setBusy] = useState(false);
  const ask = async (e: FormEvent) => { e.preventDefault(); if (!q.trim()) return; setBusy(true); try { setRes(await api(`/known-issues/lookup?q=${encodeURIComponent(q)}`)); } catch (x: any) { setRes({ error: x.message }); } setBusy(false); };
  return (
    <Glass label="Known issues">
      <Head title="Is it a known issue?">Before you trust an answer, see whether questions like it are being looked at.</Head>
      <form className="row" onSubmit={ask}><input className="input" placeholder="A question, as you would ask it" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Question to look up" /><Button kind="primary" icon="search" type="submit" disabled={busy || !q.trim()} title="Look it up" /></form>
      {res && <div style={{ marginTop: 12 }}>{res.error ? <Banner tone="critical" live>{res.error}</Banner> : res.known_issue ? <Banner tone="warning" live><b>Known issue{res.kind ? `: ${says("verdict", res.kind)}` : ""}.</b> {res.advice} <Link className="link" to={`/cases/${res.case_id}`}>Open the case</Link></Banner> : <Banner live>No open issue matches this question.</Banner>}</div>}
    </Glass>
  );
}

/* What ships is one thing, and what somebody switched on here is another: in the demo an invented admin did. */
const switched = (c: any) => SWITCHES.some(([k]) => c[k]) ? `Arbiter ships with all of them off. ${c.demo ? "In this demo an invented admin switched on what is on." : "An admin switched on what is on."}` : "Arbiter ships with all of them off.";
const SWITCHES = [["reruns", "Reruns"], ["outbound", "Sending fixes"], ["auto_mode", "Auto mode"]] as const;
export function Overview({ data }: { data: any }) {
  const d = data.data;
  const head = <PageHead title="How far can Genie One be trusted today?" name="Overview">Every thumbs-down and every silent failure becomes a case. Each ends in one of five verdicts, a fix that was tested, and the decision of a person.</PageHead>;
  if (!d) return <div className="page">{head}{pending(data, 4)}</div>;
  const k = d.kpis, v = d.value, counts = Object.fromEntries(d.states.map((s: any) => [s.state, s.count])), total = VERDICT_ORDER.reduce((s, x) => s + (d.verdict_totals[x] || 0), 0);
  /* The period a figure covers is the server's to say: it stands beside the figure or not at all. */
  const over = (...keys: string[]) => { const w = keys.map((x) => d.windows?.[x]).find(Boolean); return w ? w.charAt(0).toUpperCase() + w.slice(1) : null; };
  const under = (w: string | null, s: string) => (w ? `${w}. ${s}` : s);
  const unseen = d.alerts.filter((a: any) => !a.seen), first: any[] = d.first || [];
  return (
    <div className="page">{head}
      {d.controls.stopped && <Banner tone="critical" icon="stop"><b>The stop switch is on.</b> Nothing leaves Arbiter until two admins release it.</Banner>}
      {d.controls.safe_mode && <Banner tone="warning"><b>Safe mode.</b> Something Arbiter depends on failed its check, so reruns and sending are paused.</Banner>}
      {unseen.length > 0 && <Banner tone="warning"><b>{count(unseen.length, "alert")} nobody has seen{unseen.length >= 8 ? ", or more" : ""}.</b> The latest: {unseen[0].message} <Link className="link" to="/incidents">Open the incidents</Link></Banner>}
      <div className="grid cols-4">
        <Stat label="Satisfaction" value={pct(k.satisfaction, 0)} sub={under(over("satisfaction", "turns"), `${num(k.turns)} answers, ${num(k.thumbs_up)} up, ${num(k.thumbs_down)} down`)} color="var(--s1)" icon="pulse"><LiquidGauge value={k.satisfaction} size={70} label="Satisfaction" /></Stat>
        <Stat label="Waiting for approval" value={k.awaiting_approval} sub="Fixes that need a decision" color="var(--warning)" icon="desk" to="/desk" />
        <Stat label="Open cases" value={k.open_cases} sub={`${num(k.awaiting_review)} wait for a reviewer`} color="var(--s3)" icon="cases" to="/cases" />
        <Stat label="Silent failures" value={k.silent_failures} sub={under(over("silent_failures"), "Wrong answers that nobody reported")} color="var(--s2)" icon="hidden" to="/cases" />
      </div>
      <div className="grid cols-21">
        <Glass label="First in line" pad={false}><div style={{ padding: "20px 22px 4px" }}><Head title="First in line" aside={<Link className="link" to="/cases">All cases</Link>}>What weighs most among the open cases, one line for each problem: cause, reach and impact together.</Head></div>
          {first.length ? <div className="list">{first.map((c: any) => <CaseItem key={c.case_id} c={c} />)}</div> : <Empty icon="check">{d.first ? "No case is open." : "This list is not available."}</Empty>}</Glass>
        <div className="grid">
          <KnownIssue />
          <Glass label="Value"><Head title="What it brought" aside={over("value") || `Last ${num(v.days)} days`} />
            <dl className="kv"><dt>Trusted answers</dt><dd className="num">{num(v.trusted_answers)} of {num(v.turns)}</dd><dt>Cost of each</dt><dd className="num">{units(v.cost_per_trusted_answer)}</dd><dt>Settled without an analyst</dt><dd className="num">{num(v.settled_without_analyst)}</dd>
              {v.recall_notices_sent != null ? <><dt>Recall notices</dt><dd className="num">{num(v.recall_notices_sent)} sent, {num(v.recall_notices_read)} read</dd></> : null}
              {k.approved_by_person != null && <><dt>Fixes approved</dt><dd className="num">{num(k.approved_by_person)} by a person, {num(k.approved_auto)} in auto mode</dd></>}
              <dt>Cases closed</dt><dd className="num">{num(k.closed)}{k.closed_ever != null ? `, ${num(k.closed_ever)} ever` : ""}</dd><dt>Spent on investigating</dt><dd className="num">{units(v.spend)}</dd></dl></Glass>
        </div>
      </div>
      <Glass label="Cases at each step"><Head title="Where the cases are" aside={over("states") || "Now"}>How many stand at each step.</Head><Lifecycle counts={counts} /></Glass>
      <div className="grid cols-2">
        <Glass label="Satisfaction over time"><Head title="Satisfaction" aside={over("trend")}>For each day, estimated from thumbs and from what people did next.</Head><TrendLine data={d.trend} /></Glass>
        <Glass label="Verdicts over time"><Head title="Verdicts" aside={over("verdict_mix")}>{num(total)} in all. A complaint is often not the fault of the answer: each verdict has another owner.</Head><VerdictBars data={d.verdict_mix} /></Glass>
      </div>
      <div className="grid cols-21">
        <Glass label="Demand and trust"><Head title="Demand and trust" aside={over("demand")}>Where people ask the most, and how far the answers there can be trusted.</Head><TrustMap data={d.demand} /></Glass>
        <div className="grid">
          <Glass label="Switches"><Head title="Switches">{switched(d.controls)}</Head><ul className="list">{SWITCHES.map(([key, label]) => <li key={key} className="row between"><span>{label}</span><Chip tone={d.controls[key] ? "accent" : ""} icon={d.controls[key] ? "check" : "lock"}>{d.controls[key] ? "On" : "Off"}</Chip></li>)}</ul></Glass>
          <Glass label="Changed most recently" pad={false}><div style={{ padding: "20px 22px 0" }}><Head title="Changed most recently" /></div><ul className="list" style={{ padding: "0 22px 12px" }}>{d.recent.slice(0, 5).map((c: any) => <li key={c.case_id} style={{ padding: "9px 0" }}><Link className="link plain" to={`/cases/${c.case_id}`}>{c.question || "The question was removed"}</Link><div className="small faint">{c.withheld ? "Withheld: a small group" : c.cause ? say("verdict", c.cause) : say("case_state", c.state)}</div></li>)}</ul></Glass>
        </div>
      </div>
    </div>
  );
}
