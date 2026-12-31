import { useEffect, useMemo, useRef, useState } from "react";
import "../depth.css";
import { useNavigate } from "react-router-dom";
import { api, clock, pct, useApi, when, words } from "../api";
import { can, useMe } from "../App";
import { BeliefChart, Calibration, GainBars, hypName, SlotLines } from "../charts";
import { Banner, Button, Chip, Empty, Glass, Icon, Loading, Modal, Pips, Problem, ReasonBox, Segmented, Stat, StateChip, useToast, VerdictChip } from "../ui";
import { PageHead } from "./common";

const KIND: Record<string, { label: string; icon: string }> = {
  plan: { label: "Plan", icon: "target" }, dispatch: { label: "Dispatch", icon: "send" }, report: { label: "Report", icon: "check" }, belief: { label: "Belief", icon: "pulse" },
  skip: { label: "Skip", icon: "skip" }, objection: { label: "Objection", icon: "scale" }, answer: { label: "Answer", icon: "undo" }, challenge: { label: "Challenge", icon: "scale" }, rebuttal: { label: "Rebuttal", icon: "undo" }, escalate: { label: "Escalate", icon: "up" },
  consensus: { label: "Consensus", icon: "check" }, dissent: { label: "Dissent", icon: "warn" }, guard: { label: "Guardrail", icon: "friday" }, learn: { label: "Learned", icon: "learn" }, handoff: { label: "Hand-off", icon: "arrow" },
};
const HOLD: Record<string, string> = {
  agent_suspended: "an agent it needed is suspended", agent_crashed: "an agent failed during the run", contradiction: "two agents contradicted each other",
  alternative_not_ruled_out: "a strong alternative could not be ruled out", belief_disagrees_with_rules: "FRIDAY's belief disagrees with the rules", matches_overturned_verdict: "a verdict like this was overturned before",
  compound_cause: "more than one cause was found", cause_by_elimination: "the cause was reached by elimination, not shown by a test", cause_by_coincidence: "the match that points to the cause could be chance",
  check_conflict: "two checks give different figures", ambiguous_number: "it is not clear which figure answers the question", source_material_unknown: "it is not known whether the change to the table moved the figure",
  visibility_scoped: "a policy may have limited what the person saw", intermittent: "the answer varies from run to run", unmodelled_evidence: "the evidence fits no known cause",
  answer_matches_other_definition: "the answer matches another certified definition", sceptic_broke_it: "a test broke the leading explanation", unverified_split: "ratings divide by team, and the answer could not be checked",
};
const GUARD: Record<string, string> = {
  out_of_charter_claim: "Posted a finding type outside its charter", evidence_points_nowhere: "Cited evidence that does not exist", over_budget: "Spent more than its charter allows on one case",
  confidence_above_record: "Claimed more confidence than its record has earned", contradiction: "Two agents contradicted each other", crashed: "Failed during a run",
  model_output_injection: "A model reply contained instruction-like text", model_output_off_schema: "A model reply did not fit the allowed shape", model_output_unparsed: "A model reply could not be read",
};
const initials = (a: string) => (a === "friday" ? "FR" : a.slice(0, 2).toUpperCase());

function Message({ m, showCase }: { m: any; showCase?: boolean }) {
  const go = useNavigate();
  const fromFriday = m.sender === "friday";
  const k = KIND[m.kind] || { label: m.kind, icon: "info" };
  return (
    <div className={`msg ${fromFriday ? "friday" : "from-agent"} k-${m.kind} ${m.payload?.outcome ? "o-" + m.payload.outcome : ""}`}>
      <div className="who" aria-hidden="true">{initials(m.sender)}</div>
      <div className="bubble">
        <div className="head">
          <b>{m.sender === "friday" ? "FRIDAY" : words(m.sender)}</b><span>→ {m.recipient === "friday" ? "FRIDAY" : words(m.recipient)}</span>
          <span className="kind"><Icon name={k.icon} />{k.label}</span>
          {m.confidence != null && <span className="num">confidence {pct(m.confidence)}</span>}
          {m.cost ? <span className="num">cost {m.cost.toFixed(2)}</span> : null}
          <span className="grow" />
          {showCase && m.case_id && <button className="mono" style={{ color: "var(--ink3)", background: "none", border: 0, cursor: "pointer", padding: 0 }} onClick={() => go(`/cases/${m.case_id}`)}>{m.case_id.slice(5, 13)}</button>}
          <span>{clock(m.time)}</span>
        </div>
        <div className="text">{m.text}</div>
        {m.trials?.length ? <ul className="msg-trials">{m.trials.map((t: string, i: number) => <li key={i}>{t}</li>)}</ul> : null}
      </div>
    </div>
  );
}

/* One case, as FRIDAY ran it: why it was held, how the belief moved, the deep dive, and the conversation. */
export function Investigation({ caseId, compact }: { caseId: string; compact?: boolean }) {
  const { data, error, reload } = useApi(`/cases/${caseId}/investigation`, [caseId]);
  const [shown, setShown] = useState<number | null>(null);          // null = everything; a number = replay in progress
  const timer = useRef<number>();
  useEffect(() => { setShown(null); return () => clearInterval(timer.current); }, [caseId]);
  if (error) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading rows={2} />;
  if (!data.messages.length) return <Empty>FRIDAY has not investigated this case yet.</Empty>;
  const replay = () => {
    clearInterval(timer.current);
    setShown(1);
    timer.current = window.setInterval(() => setShown((n) => { if (n == null || n >= data.messages.length) { clearInterval(timer.current); return null; } return n + 1; }), 650);
  };
  // A case investigated again has a note per run; the latest of each kind is the one that describes this board.
  const notes: any[] = Object.values(Object.fromEntries((data.notes || []).filter((n: any) => n.narrative).map((n: any) => [n.agent + n.purpose, n])));
  const visible = shown == null ? data.messages : data.messages.slice(0, shown);
  const beliefSteps = shown == null ? undefined : 1 + visible.filter((m: any) => m.kind === "belief").length;
  return (
    <div className="stack" style={{ gap: 16 }}>
      {data.hold.length ? <Banner tone="warning"><b>FRIDAY held this case for a person.</b> {data.hold.map((h: string) => HOLD[h] || words(h)).join("; ")}. The rules still wrote the verdict; a reviewer confirms or overturns it.</Banner> : null}
      <div>
        <div className="row between" style={{ marginBottom: 8 }}><h3>How the belief moved</h3><span className="faint" style={{ fontSize: 12 }}>The belief orders the work. It never issues the verdict.</span></div>
        <BeliefChart steps={data.beliefs} lead={data.lead} upto={beliefSteps} height={compact ? 220 : 250} />
      </div>
      {data.deep_dive.length ? (
        <div>
          <h3 style={{ marginBottom: 8 }}>Deep dive</h3>
          <table className="t"><thead><tr><th>#</th><th>Hypothesis</th><th>Probe the platform ran</th><th>Outcome</th><th>Proposed by</th></tr></thead><tbody>
            {data.deep_dive.map((d: any, i: number) => (
              <tr key={i}><td className="num">{d.rank}</td><td>{hypName(d.hypothesis)}</td><td>{words(d.probe)}</td>
                <td>{d.outcome === "supports" ? <Chip tone="good" icon="check">supports</Chip> : d.outcome === "refutes" ? <Chip icon="x">refutes</Chip> : <Chip tone="warning" icon="info">inconclusive</Chip>}</td>
                <td className="mono faint">{d.model === "none" ? "FRIDAY's belief" : d.model}</td></tr>
            ))}</tbody></table>
          <p className="faint" style={{ fontSize: 12, marginTop: 8 }}>A hosted model may propose a hypothesis. Only the outcome of a fixed, read-only probe counts as evidence.</p>
        </div>
      ) : null}
      {notes.length ? (
        <div>
          <h3 style={{ marginBottom: 8 }}>Model-written notes</h3>
          <Banner icon="lock">Written by a Databricks-hosted model for reviewers. No agent reads this text and it is not evidence.</Banner>
          <div className="list" style={{ marginTop: 8 }}>{notes.map((n: any, i: number) => (
            <div key={i} className="item" style={{ cursor: "default" }}><div className="meta"><b style={{ textTransform: "capitalize", color: "var(--ink2)" }}>{n.agent === "friday" ? "FRIDAY" : words(n.agent)}</b><span>·</span><span>{words(n.purpose)}</span><span>·</span><span className="mono">{n.model}</span></div><div style={{ fontSize: 13.5 }}>{n.narrative}</div></div>
          ))}</div>
        </div>
      ) : null}
      {data.guard.length ? (
        <div><h3 style={{ marginBottom: 8 }}>Guardrail events on this case</h3>
          <div className="list">{data.guard.map((g: any) => <div key={g.event_id} className="item" style={{ cursor: "default" }}><div className="row between"><span><b style={{ textTransform: "capitalize" }}>{words(g.agent)}</b> · {GUARD[g.rule] || words(g.rule)}</span><Chip tone={g.severity === "strike" ? "critical" : "warning"} icon="friday">{words(g.action)}</Chip></div></div>)}</div></div>
      ) : null}
      <div>
        <div className="row between" style={{ marginBottom: 10 }}><h3>Conversation <span className="faint num" style={{ fontWeight: 400 }}>· {data.messages.length} messages</span></h3>
          <Button size="sm" icon="play" onClick={replay} disabled={shown != null}>{shown != null ? `Replaying ${shown} of ${data.messages.length}` : "Replay"}</Button></div>
        <div className="thread">{visible.map((m: any) => <Message key={m.message_id} m={m} />)}</div>
      </div>
    </div>
  );
}

export function AgentBoard() {
  const [live, setLive] = useState(true);
  const [tick, setTick] = useState(0);
  const { data, error, reload } = useApi("/board", [tick]);
  const [pick, setPick] = useState<string | null>(null);
  const [view, setView] = useState<"threads" | "stream">("threads");
  const [filter, setFilter] = useState<"all" | "held" | "deep">("all");
  const go = useNavigate();
  useEffect(() => { if (!live) return; const t = setInterval(() => setTick((n) => n + 1), 6000); return () => clearInterval(t); }, [live]);
  const threads = useMemo(() => (data?.threads || []).filter((t: any) => (filter === "held" ? t.hold.length : filter === "deep" ? t.deep : true)), [data, filter]);
  useEffect(() => { if (!pick && threads.length) setPick(threads[0].case_id); }, [threads, pick]);
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  return (
    <div className="grid">
      <PageHead title="Agent board" actions={<>
        <Segmented label="View" value={view} onChange={setView} options={[{ value: "threads", label: "By investigation" }, { value: "stream", label: "All traffic" }]} />
        <Button size="sm" icon={live ? "stop" : "play"} onClick={() => setLive(!live)}>{live ? "Pause" : "Go live"}</Button></>}>
        Every message the agents exchange, as it happens. FRIDAY plans, dispatches, challenges and guards; the agents report typed findings and question each other's. Messages are structured data rendered as sentences: no agent can pass free text to another.
      </PageHead>
      <div className="row wrap">
        <span className="row" style={{ gap: 8 }}>{live && <i className="live-dot" />}<span className="faint" style={{ fontSize: 12.5 }}>{live ? "Live: refreshes every few seconds" : "Paused"}</span></span>
        <Chip icon="board"><span className="num">{data.totals.messages.toLocaleString()}</span> messages</Chip><Chip icon="cases"><span className="num">{data.totals.investigations}</span> investigations</Chip>
      </div>
      {!data.messages.length ? <Glass><Empty>No investigations yet. The board fills as FRIDAY works through cases.</Empty></Glass> : view === "stream" ? (
        <Glass><div className="thread">{[...data.messages].reverse().slice(0, 120).map((m: any) => <Message key={m.message_id} m={m} showCase />)}</div></Glass>
      ) : (
        <div className="grid" style={{ gridTemplateColumns: "minmax(280px, 360px) 1fr", alignItems: "start" }}>
          <Glass>
            <div className="row between" style={{ marginBottom: 10 }}><h2>Investigations</h2></div>
            <div style={{ marginBottom: 10 }}><Segmented label="Filter" value={filter} onChange={setFilter} options={[{ value: "all", label: "All" }, { value: "held", label: "Held for a person" }, { value: "deep", label: "Deep dives" }]} /></div>
            <div className="threads">{threads.map((t: any) => (
              <button key={t.case_id} className={`item ${pick === t.case_id ? "on" : ""}`} onClick={() => setPick(t.case_id)}>
                <div className="row wrap" style={{ gap: 6 }}><VerdictChip verdict={t.cause} sub={t.sub_cause} /><StateChip state={t.state} /></div>
                <div className="meta"><span className="mono">{t.case_id.slice(5, 13)}</span><span>·</span><span>{t.domain || "no domain"}</span><span>·</span><span className="num">{t.steps} steps</span><span>·</span><span className="num">{t.messages} messages</span><span>·</span><span>{when(t.time)}</span></div>
                {t.hold.length || t.deep ? <div className="meta">{t.hold.length ? <Chip tone="warning" icon="warn">held for a person</Chip> : null}{t.deep ? <Chip tone="accent" icon="search">deep dive</Chip> : null}</div> : null}
              </button>
            ))}{!threads.length && <Empty>Nothing matches this filter.</Empty>}</div>
          </Glass>
          <Glass>{pick ? <>
            <div className="row between" style={{ marginBottom: 14 }}><h2>Investigation <span className="mono faint">{pick.slice(5, 13)}</span></h2><Button size="sm" icon="arrow" onClick={() => go(`/cases/${pick}`)}>Open the case</Button></div>
            <Investigation caseId={pick} compact /></> : <Empty>Choose an investigation.</Empty>}</Glass>
        </div>
      )}
    </div>
  );
}

export function Friday() {
  const { data, error, reload, set } = useApi("/friday") as any;
  const me = useMe();
  const toast = useToast();
  const [act, setAct] = useState<{ agent: string; action: "suspend" | "reinstate" } | null>(null);
  const [reason, setReason] = useState("");
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  const s = data.stats;
  const submit = async () => {
    try { await api(`/friday/agents/${act!.agent}/${act!.action}`, { method: "POST", body: { reason } }); toast(`${words(act!.agent)} ${act!.action === "suspend" ? "suspended" : "reinstated"}.`, "good"); setAct(null); setReason(""); reload(); }
    catch (e: any) { toast(e.message, "critical"); }
  };
  return (
    <div className="grid">
      <PageHead title="FRIDAY">The supervisor. FRIDAY plans every investigation, sends each agent in when its experiment is worth the cost, argues against its own leading explanation, and holds every agent to a written charter. It posts no findings and issues no verdicts: fixed rules decide, and a person decides whenever FRIDAY and the rules disagree.</PageHead>
      <div className="grid cols-4">
        <Stat label="Investigations supervised" value={s.investigations} sub={`${s.avg_steps} experiments each on average`} icon="friday" color="var(--accent)" />
        <Stat label="Held for a person" value={s.held} sub={`${s.dissent} disagreement${s.dissent === 1 ? "" : "s"} with the rules · ${s.objections} objections between agents · ${s.challenges} challenges by FRIDAY`} icon="warn" color="var(--warning)" />
        <Stat label="Uncertainty removed" value={<>{s.avg_bits_removed}<span style={{ fontSize: 16, marginLeft: 6 }}>bits</span></>} sub={`per case, for ${s.avg_cost} cost units on average`} icon="pulse" color="var(--s3)" />
        <Stat label="Model calls" value={s.model_calls} sub={data.models.on ? `${s.model_rejected} replies rejected by screening` : "hosted models are switched off"} icon="bolt" color="var(--s1)" />
      </div>
      <div className="grid cols-21">
        <Glass><h2 style={{ marginBottom: 4 }}>What each experiment is worth</h2><p className="faint" style={{ fontSize: 12.5, marginBottom: 12 }}>Measured, not assumed: the average drop in FRIDAY's uncertainty after each agent reports. The Hunter scores low on purpose. Its job is to map how far a failure reaches, after the cause is known.</p><GainBars data={data.gain} /></Glass>
        <Glass>
          <h2 style={{ marginBottom: 12 }}>Why FRIDAY stepped in</h2>
          {data.holds.length ? <div className="list">{data.holds.map((h: any) => <div key={h.reason} className="row between" style={{ fontSize: 13 }}><span>{HOLD[h.reason] || words(h.reason)}</span><b className="num">{h.count}</b></div>)}</div> : <Empty>No case has been held. Belief and rules agree on every investigation so far.</Empty>}
          <h3 style={{ margin: "18px 0 8px" }}>Experiments it chose not to run</h3>
          {data.skips.length ? <div className="list">{data.skips.map((h: any) => <div key={h.reason} className="row between" style={{ fontSize: 13 }}><span style={{ textTransform: "capitalize" }}>{words(h.reason)}</span><b className="num">{h.count}</b></div>)}</div> : <span className="faint">None.</span>}
          <h3 style={{ margin: "18px 0 8px" }}>Models</h3>
          <dl className="kv">{Object.entries(data.models.endpoints).map(([k, v]: any) => <><dt key={k} style={{ textTransform: "capitalize" }}>{k}</dt><dd className="mono">{v || <span className="faint">{k === "default" ? "not set" : "uses default"}</span>}</dd></>)}</dl>
          <p className="faint" style={{ fontSize: 12, marginTop: 8 }}>Databricks model serving endpoints only, by name. A URL is refused.</p>
        </Glass>
      </div>
      <div><h2 style={{ margin: "6px 4px 12px" }}>Roster and charters</h2>
        <div className="grid cols-4">{data.roster.map((a: any) => (
          <Glass key={a.agent} className={`agent-card ${a.state}`} lift>
            <div className="row between"><span className="name">{a.agent === "friday" ? "FRIDAY" : words(a.agent)}</span>{a.built === false ? <Chip>not built yet</Chip> : a.state === "active" ? <Chip tone="good" icon="check">active</Chip> : <Chip tone="critical" icon="stop">suspended</Chip>}</div>
            <div className="muted" style={{ fontSize: 13, minHeight: 36 }}>{a.role}</div>
            <dl className="kv" style={{ fontSize: 12.5 }}>
              <dt>Runs</dt><dd className="num">{a.runs}</dd>
              <dt>Strikes</dt><dd className="row" style={{ gap: 8 }}><Pips value={a.strikes} max={data.strikes_to_suspend} color="var(--critical)" /><span className="faint num">{a.strikes} of {data.strikes_to_suspend}</span></dd>
              <dt>Spend cap</dt><dd className="num">{a.max_cost.toFixed(2)} per case</dd>
              <dt>Spent</dt><dd className="num">{a.spent.toFixed(2)}</dd>
              <dt>Reruns</dt><dd>{a.reruns ? "allowed" : "not allowed"}</dd>
              <dt>Model</dt><dd className="mono">{a.may_call_model ? a.model || "off" : "none: code only"}</dd>
              <dt>Record</dt><dd>{a.calibration ? <span className="num">right {pct(a.calibration.hit_rate)} of {a.calibration.n}</span> : <span className="faint">no rulings yet</span>}</dd>
            </dl>
            <div className="row wrap" style={{ gap: 5 }}>{a.claims.length ? a.claims.map((c: string) => <Chip key={c}>{words(c)}</Chip>) : <span className="faint" style={{ fontSize: 12 }}>May post no findings.</span>}</div>
            {can(me, "admin") && a.agent !== "friday" && (a.state === "active"
              ? <Button size="sm" kind="ghost" icon="stop" onClick={() => setAct({ agent: a.agent, action: "suspend" })}>Suspend</Button>
              : <Button size="sm" kind="primary" icon="play" onClick={() => setAct({ agent: a.agent, action: "reinstate" })}>Reinstate</Button>)}
          </Glass>
        ))}</div>
      </div>
      <Glass>
        <h2 style={{ marginBottom: 12 }}>Guardrail log</h2>
        {data.guard.length ? <div style={{ overflowX: "auto" }}><table className="t"><thead><tr><th>When</th><th>Agent</th><th>What happened</th><th>What FRIDAY did</th><th>Case</th></tr></thead><tbody>
          {data.guard.map((g: any) => <tr key={g.event_id}><td className="faint">{clock(g.time)}</td><td style={{ textTransform: "capitalize", fontWeight: 540 }}>{words(g.agent)}</td><td>{GUARD[g.rule] || words(g.rule)}</td>
            <td><Chip tone={g.severity === "strike" ? "critical" : "warning"} icon={g.severity === "strike" ? "stop" : "info"}>{words(g.action)}</Chip></td><td className="mono faint">{g.case_id ? g.case_id.slice(5, 13) : "–"}</td></tr>)}</tbody></table></div>
          : <Empty>Nothing caught. Every agent has stayed inside its charter.</Empty>}
        <p className="faint" style={{ fontSize: 12, marginTop: 10 }}>Three strikes suspend an agent. FRIDAY then stops dispatching it and sends every case that needed it to a person, until an admin reinstates it with a written reason.</p>
      </Glass>
      {act && <Modal title={`${act.action === "suspend" ? "Suspend" : "Reinstate"} the ${words(act.agent)}`} onClose={() => setAct(null)} footer={<><Button kind="ghost" onClick={() => setAct(null)}>Cancel</Button><Button kind={act.action === "suspend" ? "danger" : "primary"} disabled={reason.trim().length < 10} onClick={submit}>{act.action === "suspend" ? "Suspend" : "Reinstate"}</Button></>}>
        <p className="muted">{act.action === "suspend" ? "FRIDAY will stop dispatching this agent. Cases that need it go to a person until it is reinstated." : "The agent's strikes are cleared and FRIDAY will dispatch it again."}</p>
        <ReasonBox value={reason} onChange={setReason} placeholder="Why. It is kept in the activity log." />
      </Modal>}
    </div>
  );
}

export function Learning() {
  const { data, error, reload } = useApi("/learning");
  const me = useMe();
  const toast = useToast();
  const [pick, setPick] = useState<{ p: any; decision: "approved" | "rejected" } | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  const c = data.counts;
  const decide = async () => {
    try { await api(`/learning/proposals/${pick!.p.proposal_id}/decide`, { method: "POST", body: { decision: pick!.decision, reason } }); toast(`Proposal ${pick!.decision}.`, "good"); setPick(null); setReason(""); reload(); }
    catch (e: any) { toast(e.message, "critical"); }
  };
  const sweep = async () => { setBusy(true); try { const r = await api("/learning/sweep", { method: "POST" }); toast(`Learned from ${r.absorbed} more case${r.absorbed === 1 ? "" : "s"}.`, "good"); reload(); } catch (e: any) { toast(e.message, "critical"); } setBusy(false); };
  const title = (p: any) => (p.kind === "threshold" ? `Raise the review bar from ${pct(p.change.from)} to ${pct(p.change.to)}` : `Send every "${words(p.target)}" verdict to a person`);
  return (
    <div className="grid">
      <PageHead title="Learning" actions={can(me, "admin") ? <Button size="sm" icon="learn" onClick={sweep} disabled={busy}>Learn from confirmed cases now</Button> : undefined}>
        What the agents have learned, and from what. They learn freely from every verdict a person confirmed and every fix that held up in use. They never change a rule or a threshold themselves: FRIDAY proposes the change, replays it on past cases, and an admin decides.
      </PageHead>
      <div className="grid cols-4">
        <Stat label="Cases learned from" value={c.cases_learned_from} sub="confirmed by a person or by a fix that held" icon="learn" color="var(--accent)" />
        <Stat label="Observations" value={c.observations} sub="experiment outcomes tied to a confirmed cause" icon="pulse" color="var(--s3)" />
        <Stat label="Playbooks" value={c.playbooks} sub={`${c.lessons} lesson${c.lessons === 1 ? "" : "s"} from overturned verdicts`} icon="cases" color="var(--s1)" />
        <Stat label="Proposals waiting" value={c.proposals_waiting} sub="changes only an admin can approve" icon="desk" color="var(--warning)" />
      </div>
      {data.trend?.length > 1 && (
        <div className="grid cols-2">
          <Glass>
            <h2 style={{ marginBottom: 4 }}>Has learning made the verdicts better?</h2>
            <p className="faint" style={{ fontSize: 12.5, marginBottom: 10 }}>Each night the current rules are replayed on every case a person has labelled. The set grows as people review, and overturned verdicts enter it as failures, so the line is the honest one.</p>
            <SlotLines label="Nightly evaluation" unit="share" format={(v) => pct(v)} slots={data.trend.map((t: any) => clock(t.time).split(",")[0])}
              series={[{ name: "Verdicts decided correctly", color: "var(--s1)", values: data.trend.map((t: any) => t.accuracy) }, { name: "Sent to a person for review", color: "var(--s3)", values: data.trend.map((t: any) => t.review_rate) }]} />
            <p className="faint" style={{ fontSize: 12, marginTop: 8 }}>Latest: {pct(data.trend[data.trend.length - 1].accuracy, 1)} of {data.trend[data.trend.length - 1].n} labelled cases, {data.trend[data.trend.length - 1].escaped} wrong verdict{data.trend[data.trend.length - 1].escaped === 1 ? "" : "s"} that skipped review.</p>
          </Glass>
          <Glass>
            <h2 style={{ marginBottom: 12 }}>What changed, and who changed it</h2>
            {data.changes?.length ? <div className="list" style={{ maxHeight: 330, overflowY: "auto" }}>{data.changes.map((c: any, i: number) => (
              <div key={i} className="item" style={{ cursor: "default", gap: 4 }}>
                <div className="row between"><span style={{ fontWeight: 560 }}>{words(c.action.replace(".", " · "))}{c.detail?.from ? <span className="faint"> {words(c.detail.from)} → {words(c.detail.to)}</span> : null}{c.detail?.agent ? <span className="faint"> {c.detail.agent}</span> : null}</span>
                  <span className="faint" style={{ fontSize: 12, flexShrink: 0 }}>{clock(c.time)}</span></div>
                <div className="faint" style={{ fontSize: 12.5 }}>{c.actor.split("@")[0]}{c.detail?.reason ? ` · ${c.detail.reason}` : ""}</div>
              </div>
            ))}</div> : <Empty>Nothing has changed how Arbiter decides yet.</Empty>}
          </Glass>
        </div>
      )}
      <Glass>
        <h2 style={{ marginBottom: 12 }}>Proposed changes</h2>
        {data.proposals.length ? <div className="list">{data.proposals.map((p: any) => (
          <div key={p.proposal_id} className="item" style={{ cursor: "default", gap: 10 }}>
            <div className="row between wrap"><b style={{ fontSize: 15 }}>{title(p)}</b>{p.state === "proposed" ? <Chip tone="warning" icon="warn">waiting for an admin</Chip> : p.state === "approved" ? <Chip tone="good" icon="check">approved</Chip> : <Chip icon="x">rejected</Chip>}</div>
            <div className="muted" style={{ fontSize: 13 }}>{p.kind === "threshold"
              ? <>Replayed on {p.replay.cases} past verdicts: it would have sent <b className="num">{p.replay.overturns_caught} of {p.replay.overturns_seen}</b> later-overturned verdicts to a person first, at the price of <b className="num">{p.replay.extra_reviews}</b> extra reviews.</>
              : <>{p.evidence.overturned} of {p.evidence.reviewed} reviewed verdicts from this rule were overturned. Standing review would add {p.replay.extra_reviews} reviews on the same history.</>}</div>
            <div className="meta"><span>proposed by FRIDAY {when(p.created_at)}</span>{p.decided_by && <><span>·</span><span>{p.state} by {p.decided_by}: “{p.reason}”</span></>}</div>
            {p.state === "proposed" && can(me, "admin") && <div className="row"><Button size="sm" kind="primary" icon="check" onClick={() => setPick({ p, decision: "approved" })}>Approve</Button><Button size="sm" kind="ghost" icon="x" onClick={() => setPick({ p, decision: "rejected" })}>Reject</Button></div>}
            {p.state === "proposed" && !can(me, "admin") && <div className="faint" style={{ fontSize: 12 }}>Only an admin can decide this.</div>}
          </div>
        ))}</div> : <Empty>No proposals. FRIDAY raises one when the record shows a threshold or rule is letting wrong verdicts through.</Empty>}
      </Glass>
      <div className="grid cols-2">
        <Glass>
          <h2 style={{ marginBottom: 4 }}>How the starting belief has shifted</h2>
          <p className="faint" style={{ fontSize: 12.5, marginBottom: 12 }}>The bar is what FRIDAY now assumes before any experiment; the tick is the design-time default. Confirmed cases move it.</p>
          {data.priors.length ? data.priors.slice(0, 3).map((p: any) => (
            <div key={p.domain} style={{ marginBottom: 16 }}>
              <h3 style={{ marginBottom: 8, textTransform: "capitalize" }}>{p.domain === "*" ? "All domains" : p.domain} <span className="faint num" style={{ fontWeight: 400 }}>· {p.cases} cases</span></h3>
              <div className="stack" style={{ gap: 7 }}>{p.shift.map((r: any) => (
                <div key={r.hypothesis} className="shift" title={`Design ${pct(r.design, 1)}, learned ${pct(r.learned, 1)}`}><span>{hypName(r.hypothesis)}</span>
                  <span className="track"><i style={{ width: `${Math.min(100, r.learned * 250)}%` }} /><b style={{ left: `${Math.min(100, r.design * 250)}%` }} /></span>
                  <span className="num faint">{pct(r.design, 0)} → <b style={{ color: "var(--ink)" }}>{pct(r.learned, 0)}</b></span></div>
              ))}</div>
            </div>
          )) : <Empty>Nothing learned yet. It starts with the first verdict a person confirms.</Empty>}
        </Glass>
        <Glass>
          <h2 style={{ marginBottom: 4 }}>Is each agent as sure as it should be?</h2>
          <p className="faint" style={{ fontSize: 12.5, marginBottom: 12 }}>Each dot compares the confidence an agent stated with how often a person's ruling proved it right. Dots on the dashed line are well calibrated. FRIDAY caps an agent that runs ahead of its record.</p>
          {data.calibration.filter((a: any) => a.n).length ? <div className="row wrap" style={{ gap: 22, alignItems: "flex-start" }}>{data.calibration.filter((a: any) => a.n).map((a: any) => (
            <div key={a.agent}><div className="row between"><b style={{ textTransform: "capitalize" }}>{words(a.agent)}</b><span className="faint num" style={{ fontSize: 12 }}>{a.n} checked · right {pct(a.hit_rate)}</span></div><Calibration bins={a.bins} size={200} /></div>
          ))}</div> : <Empty>No rulings to compare against yet.</Empty>}
        </Glass>
      </div>
      <div className="grid cols-2">
        <Glass>
          <h2 style={{ marginBottom: 12 }}>Playbooks</h2>
          {data.playbooks.length ? <table className="t"><thead><tr><th>Kind of case</th><th>Experiment that settles it</th><th>Usual cause</th><th>Cases</th></tr></thead><tbody>
            {data.playbooks.map((b: any) => { const [domain, trigger, status] = b.key.split("|"); return (
              <tr key={b.key}><td><span style={{ textTransform: "capitalize" }}>{domain === "*" ? "any domain" : domain}</span><div className="faint" style={{ fontSize: 12 }}>{words(trigger)}{status !== "ok" ? " · failed turn" : ""}</div></td>
                <td style={{ textTransform: "capitalize", fontWeight: 540 }}>{words(b.decisive)} <span className="faint num" style={{ fontWeight: 400 }}>{pct(b.share)}</span></td><td>{hypName(b.truth)}</td><td className="num">{b.cases}</td></tr>); })}</tbody></table>
            : <Empty>No playbooks yet. One forms when the same kind of case is confirmed twice.</Empty>}
          <p className="faint" style={{ fontSize: 12, marginTop: 10 }}>When a new case matches a playbook, FRIDAY runs the experiment that settled the earlier ones first.</p>
        </Glass>
        <Glass>
          <h2 style={{ marginBottom: 12 }}>Lessons from overturned verdicts</h2>
          {data.lessons.length ? <div className="list">{data.lessons.map((l: any) => (
            <div key={l.signature} className="item" style={{ cursor: "default" }}><div>The rules said <b>{hypName(l.said)}</b>; a reviewer ruled <b>{hypName(l.truth)}</b>.</div><div className="meta"><span>{l.cases.length} case{l.cases.length === 1 ? "" : "s"}</span><span>·</span><span>{when(l.updated_at)}</span></div></div>
          ))}</div> : <Empty>No verdict has been overturned in review.</Empty>}
          <p className="faint" style={{ fontSize: 12, margin: "10px 0 16px" }}>A new case with the same evidence pattern goes to a person, whatever the rules say.</p>
          <h3 style={{ marginBottom: 8 }}>Recently learned</h3>
          {data.recent.length ? <div className="list">{data.recent.slice(0, 6).map((m: any) => <div key={m.message_id} className="row between" style={{ fontSize: 13 }}><span>{m.text}</span><span className="faint" style={{ flexShrink: 0, fontSize: 12 }}>{when(m.time)}</span></div>)}</div> : <span className="faint">Nothing yet.</span>}
        </Glass>
      </div>
      <p className="faint" style={{ fontSize: 12, padding: "0 4px" }}>Memory holds counts, identifiers and evidence patterns. It holds no question, no answer and no person.</p>
      {pick && <Modal title={`${pick.decision === "approved" ? "Approve" : "Reject"}: ${title(pick.p)}`} onClose={() => setPick(null)} footer={<><Button kind="ghost" onClick={() => setPick(null)}>Cancel</Button><Button kind={pick.decision === "approved" ? "primary" : "danger"} disabled={reason.trim().length < 10} onClick={decide}>{pick.decision === "approved" ? "Approve the change" : "Reject"}</Button></>}>
        <p className="muted">{pick.decision === "approved" ? "The change takes effect for every case investigated from now on, and is written to the activity log with your name and reason." : "Nothing changes. FRIDAY will not raise the same proposal again."}</p>
        <ReasonBox value={reason} onChange={setReason} />
      </Modal>}
    </div>
  );
}
