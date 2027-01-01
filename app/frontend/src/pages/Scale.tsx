import { useState } from "react";
import { Link } from "react-router-dom";
import { change, post, useApi, verdictColor } from "../api";
import { can, useMe } from "../App";
import { hypName, SlotBars, SlotLines } from "../charts";
import { clock, count, dec, hours as ago, num, pct } from "../format";
import { Coded, Ask, Banner, Button, Chip, Dial, Empty, Glass, Head, Meter, Pager, pending, Segmented, Stat, useToast, When } from "../ui";
import { say } from "../words";
import { PageHead, shortId, Table } from "./common";

const hourTick = (h: string) => new Date(h + ":00:00Z").toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const some = (v: number) => (v >= 100 || Number.isInteger(v) ? num(v) : dec(v));
const mins = (v: number | null) => (v == null ? "No data" : `${some(v)} min`), secs = (v: number | null) => (v == null ? "No data" : `${dec(v / 1000, 2)} s`);

/* ---------- system health ---------- */
export function Health() {
  const [span, setSpan] = useState("24"), r = useApi(`/health?hours=${span}`), d = r.data, me = useMe(), toast = useToast();
  const head = <PageHead title="System health" actions={<Segmented label="Period" value={span} onChange={setSpan} options={[{ value: "6", label: "6 hours" }, { value: "24", label: "24 hours" }, { value: "72", label: "3 days" }]} />}>Is Arbiter keeping up, what is it waiting for, and what does it cost? All of it is worked out from the queue and the records.</PageHead>;
  if (!d) return <div className="page">{head}{pending(r, 4)}</div>;
  const { intake, queue, latency, cost, targets, series, loadtest: lt } = d, missed = targets.filter((t: any) => t.ok === false), design = targets.find((t: any) => t.unit === "per hour")?.target;
  const retry = async (id: string) => { try { await post(`/health/work/${id}/retry`); toast("Back in the queue."); r.reload(); } catch (e: any) { toast(e.message, "critical"); } };
  const away: any[] = d.dependencies || [], rec = d.reconciler || {}, broken = Object.entries(rec.broken || {}) as [string, string[]][], repaired = Object.entries(rec.repaired || {}) as [string, number][];
  return (
    <div className="page">{head}
      {missed.length > 0 && <Banner tone="critical"><b>{count(missed.length, "target")} missed.</b> {missed.map((t: any) => t.name).join("; ")}.</Banner>}
      {d.check_at_target > 0 && <Banner tone="warning"><b>{count(d.check_at_target, "send")} ended without an answer.</b> Somebody has to look at the target. <Link className="link" to="/desk?list=check_at_target">Open them on the desk</Link></Banner>}
      <Glass label="Targets"><Head title="Targets">Set in the configuration. A target that is missed raises an alert once a day.</Head>
        <div className="dials">{targets.map((t: any) => { const share = t.unit === "share"; return <Dial key={t.name} value={t.actual == null ? null : !t.target ? (t.actual ? 1 : 0) : t.actual / t.target} reading={t.actual == null ? "–" : share ? pct(t.actual, 0) : some(t.actual)} unit={share ? undefined : t.unit} label={t.name} tone={t.ok == null ? "" : t.ok ? "good" : "critical"} sub={t.ok == null ? "No data yet" : `${t.ok ? "Within" : "Over"} the limit of ${share ? pct(t.target) : num(t.target)}`} />; })}</div></Glass>
      <div className="grid cols-3">
        <Glass label="Dependencies"><Head title="What Arbiter waits for" aside={away.length ? <Chip tone="critical" icon="warn">{num(away.length)} not answering</Chip> : <Chip tone="good" icon="check">All answer</Chip>} />
          {away.length ? <ul className="list">{away.map((x: any) => <li key={x.name} className="row between top"><div><b className="strong">{x.label || say("dependency", x.name)}</b><p className="small faint">{say("breaker", x.state)}{x.since ? <>, since <When iso={x.since} /></> : null}{x.next_try ? <>. Next try <When iso={x.next_try} /></> : null}</p></div><span className="nowrap">{count(x.cases_waiting, "case")} waiting</span></li>)}</ul> : <p className="small muted">Genie One, the warehouse, the independent checker, the ontology and the model endpoints answered when they were last asked. When one does not, its cases wait and lose no try.</p>}
          {queue.waiting_on_a_dependency > 0 && <p className="small faint">The longest has waited {ago(queue.longest_on_a_dependency_hours)}.</p>}</Glass>
        <Glass label="Records"><Head title="Do the records agree?" aside={broken.length ? <Chip tone="critical" icon="x">{num(broken.length)} not repaired</Chip> : rec.last_run ? <Chip tone={rec.overdue ? "warning" : "good"} icon={rec.overdue ? "clock" : "check"}>{rec.overdue ? "Check overdue" : "They agree"}</Chip> : <Chip>Not checked yet</Chip>}>{rec.last_run ? <>Checked <When iso={rec.last_run} />.</> : "The hourly check has not run here yet."}</Head>
          {broken.length > 0 && <ul className="ticks">{broken.map(([k, ids]) => <li key={k} className="no"><span aria-hidden="true">✕</span><span>{say("invariant", k)}<small>Does not hold for {count(ids.length, "record")}: a person has to settle it</small></span></li>)}</ul>}
          {repaired.length > 0 && <details><summary>{count(repaired.reduce((s, [, n]) => s + n, 0), "repair")} at the last check</summary><ul className="list">{repaired.map(([k, n]) => <li key={k} className="row between small"><span>{say("invariant", k)}</span><b className="num">{num(n)}</b></li>)}</ul></details>}</Glass>
        <Glass label="Set aside"><Head title="Set aside" aside={queue.set_aside ? <Chip tone="critical" icon="warn">{num(queue.set_aside)}</Chip> : <Chip tone="good" icon="check">None</Chip>}>Cases that failed every try and need a person.</Head>
          {d.set_aside.length > 0 ? <ul className="list">{d.set_aside.map((w: any) => <li key={w.work_id} className="row between top"><div className="grow"><Link className="link" to={`/cases/${w.case_id}`}>Case <span className="mono">{shortId(w.case_id)}</span></Link><p className="small muted">{w.error}</p><p className="small faint">{count(w.attempts, "try", "tries")}</p></div>{can(me, "admin") && <Button size="sm" icon="undo" onClick={() => retry(w.work_id)}>Try again</Button>}</li>)}</ul> : <p className="small muted">Every case is being worked, or is done.</p>}</Glass>
      </div>
      <div className="grid cols-4">
        <Stat label="Answers read" value={intake.responses} sub={`${num(intake.per_hour_peak)} in the busiest hour`} icon="pulse" color="var(--s1)" />
        <Stat label="Cases opened" value={intake.cases_opened} sub={intake.grouping_ratio ? `${dec(intake.grouping_ratio)} complaints for each, ${num(intake.joined_by_similarity)} joined by likeness` : "No complaint in this period"} icon="cases" color="var(--s3)" />
        <Stat label="In the queue" value={queue.queued} sub={`${num(queue.leased)} being worked, ${num(queue.waiting_to_retry)} to be tried again`} icon="queue" color="var(--s4)" />
        <Stat label="Cost of one case" value={cost.per_investigation == null ? "No data" : dec(cost.per_investigation, 2)} still sub={`Units. ${count(cost.investigations, "investigation")}, ${pct(cost.held_for_person_share)} held for a person`} icon="bolt" color="var(--s7)" />
      </div>
      <div className="grid cols-2">
        <Glass label="Answers by hour"><Head title="Answers in each hour">The dashed line is what this installation is sized for.</Head><SlotBars label="Answers in each hour" unit="answers" data={series.map((s: any, i: number) => ({ key: clock(s.hour + ":00:00Z"), tick: i % Math.ceil(series.length / 6) === 0 ? hourTick(s.hour) : undefined, value: s.responses }))} reference={design ? { value: design, label: `sized for ${num(design)}` } : undefined} /></Glass>
        <Glass label="Cases and work by hour"><Head title="Opened, and worked off">When the second falls behind the first for long, the queue grows.</Head><SlotLines label="Cases opened and work finished in each hour" unit="" slots={series.map((s: any) => hourTick(s.hour))} series={[{ name: "Cases opened", color: "var(--s1)", values: series.map((s: any) => s.cases) }, { name: "Work finished", color: "var(--s2)", values: series.map((s: any) => s.worked) }]} /></Glass>
      </div>
      <div className="grid cols-2">
        <Glass label="Speed"><Head title="How long one case takes" /><Table label="Speed" head={["What", { name: "Typical", r: true }, { name: "Slowest 5%", r: true }]}>
          <tr><td>From opening to the first verdict</td><td className="r num">{mins(latency.time_to_verdict_p50_minutes)}</td><td className="r num">{mins(latency.time_to_verdict_p95_minutes)}</td></tr>
          {latency.held_up_by_an_outage > 0 && <tr><td>The same, without the {num(latency.held_up_by_an_outage)} held up by an outage</td><td className="r num" /><td className="r num">{mins(latency.time_to_verdict_p95_minutes_not_held_up)}</td></tr>}
          <tr><td>Time spent working on it</td><td className="r num">{secs(latency.work_p50_ms)}</td><td className="r num">{secs(latency.work_p95_ms)}</td></tr><tr><td>SQL statements sent</td><td className="r num">{num(cost.statements_p50)}</td><td className="r num">{num(cost.statements_p95)}</td></tr></Table></Glass>
        <Glass label="Load test"><Head title="Last load test" aside={lt && <><Chip icon="info">Simulated, invented data</Chip><Chip tone={lt.passed ? "good" : "critical"} icon={lt.passed ? "check" : "x"}>{lt.passed ? "Kept up" : "Fell behind"}</Chip></>}>{lt ? <>{num(lt.rate_per_hour)} answers an hour for {lt.hours} hours with {lt.workers} workers. This measures the simulator, not a workspace.</> : undefined}</Head>
          {lt ? <><dl className="sums"><div><dt>Could take, an hour</dt><dd className="num">{num(lt.sustainable_per_hour_steady)}</dd></div><div><dt>Verdicts as the answer key</dt><dd className="num">{lt.verdicts_right} of {lt.verdicts_checked}</dd></div><div><dt>Busy</dt><dd className="num">{pct(lt.busy_share_of_the_hour, 0)}</dd></div></dl>
            <details style={{ marginTop: 14 }}><summary>Hour by hour</summary><Table label="Load test by hour" head={["Hour", { name: "Answers", r: true }, { name: "Complaints", r: true }, { name: "Cases", r: true }, { name: "Work", r: true }, { name: "Failed", r: true }]}>{lt.hours_detail.map((h: any) => <tr key={h.hour}><td>{h.hour}{h.hour === 1 && <span className="small faint"> with 30 days behind it</span>}</td><td className="r num">{num(h.responses)}</td><td className="r num">{num(h.complaints)}</td><td className="r num">{num(h.cases_opened)}</td><td className="r num">{dec(h.queue_seconds)} s</td><td className="r num">{num(h.failed)}</td></tr>)}</Table><p className="small faint">{lt.delay_per_statement_ms} ms were added to every SQL statement and {lt.delay_per_platform_call_ms} ms to every call, to stand in for a warehouse and for Genie. Run {clock(lt.ran_at)}.</p></details></> : <Empty icon="gauge">None was recorded.</Empty>}</Glass>
      </div>
    </div>
  );
}

/* ---------- quality ---------- */
const up = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
/* A first run that did not pass is no reference for the next one. */
const why = (h: any) => up(h.reasons.map((x: string) => (!h.passed && /^first run/.test(x) ? "no accepted run to compare it with" : x)).join("; "));
const RESULT: Record<string, [string, string]> = { current: ["Accepted", "Did not pass"], what_if: ["Would hold", "Would do worse"], proposal: ["May be used", "Blocked"], evidence: ["Reads the same", "Reads differently"] };
export function Quality() {
  const r = useApi("/quality"), d = r.data, me = useMe(), toast = useToast(), admin = can(me, "admin"), [busy, setBusy] = useState(false), [ask, setAsk] = useState<any>(null), [page, setPage] = useState(1);
  const run = async () => { setBusy(true); try { const x = await post("/quality/run"); toast(x.passed ? `Scored. ${count(x.set.added, "newly confirmed case")} added to the set.` : `Worse than the last accepted run: ${x.reasons.join("; ")}`, x.passed ? "good" : "critical"); r.reload(); } catch (e: any) { toast(e.message, "critical"); } setBusy(false); };
  const head = <PageHead title="Quality" actions={d && admin && <Button kind="primary" icon="play" disabled={busy} onClick={run}>{busy ? "Scoring…" : "Score the rules now"}</Button>}>Confirmed cases are frozen with the evidence the agents had. Every change to the rules is replayed on them first, and blocked when it does worse or when more wrong verdicts would go unread.</PageHead>;
  if (!d) return <div className="page">{head}{pending(r)}</div>;
  const m = d.current?.metrics, size = 10, hist = d.history.slice((page - 1) * size, page * size), evidence = d.history.find((h: any) => h.kind === "evidence"), sets: any[] = d.rule_sets || [];
  return (
    <div className="page">{head}
      {d.current && !d.current.passed && <Banner tone="critical"><b>The rules in use did not pass the last check.</b> {why(d.current)}.</Banner>}
      {d.set.size < d.set.min_items && <Banner>The labelled set has {count(d.set.size, "case")}. Below {d.set.min_items} there is too little to judge a change by.</Banner>}
      <div className="grid cols-4">
        <Stat label="Right" value={pct(m?.accuracy, 1)} sub={m?.accuracy_range ? `Between ${pct(m.accuracy_range[0], 0)} and ${pct(m.accuracy_range[1], 0)}, of ${count(d.set.size, "labelled case")}` : `Of ${count(d.set.size, "labelled case")}`} icon="target" color="var(--s1)" />
        <Stat label="Wrong and not read" value={m ? m.escaped : "Not scored"} sub={m?.escaped_upper != null ? `On these cases. The true share may be up to ${pct(m.escaped_upper)}` : "Verdicts that skipped a person"} icon="warn" color={m?.escaped ? "var(--critical)" : "var(--s3)"} />
        <Stat label="Read by a person" value={pct(m?.review_rate, 1)} sub={`Below ${pct(d.threshold)} confidence a person reads the verdict`} icon="user" color="var(--s4)" />
        <Stat label="Gap between sure and right" value={pct(m?.calibration_error, 1)} sub="Stated confidence against how often it was right" icon="scale" color="var(--s7)" />
      </div>
      <div className="grid cols-2">
        <Glass label="Rule sets"><Head title="Rule sets">{admin ? "Another set is scored on the labelled cases first. Then an admin decides, and a second one when fewer verdicts would be read." : "An admin can propose another set."}</Head>
          {sets.length ? <ul className="list">{sets.map((s) => <li key={s.version} className="row between wrap"><div><b className="strong">Version {s.version}</b> <span className="mono small faint">{s.file}</span></div>{s.in_use ? <Chip tone="good" icon="check">In use</Chip> : admin && <Button size="sm" icon="scale" onClick={() => setAsk({ what: "use", s })}>Propose it</Button>}</li>)}</ul> : <p className="small faint">This installation has the rules it was delivered with.</p>}
          {d.may_go_back && admin && <div style={{ marginTop: 12 }}><Button icon="undo" onClick={() => setAsk({ what: "back" })}>Propose going back to the set before</Button></div>}</Glass>
        <Glass label="Evidence"><Head title="Do the agents still read the same?" aside={evidence && <Chip tone={evidence.passed ? "good" : "critical"} icon={evidence.passed ? "check" : "x"}>{RESULT.evidence[evidence.passed ? 0 : 1]}</Chip>}>Stored answers are read again. A difference means the evidence changed, not that the rules did.</Head>
          {evidence ? <><p className="muted small">{evidence.reasons.join("; ") || evidence.label}. <When iso={evidence.time} /></p>{admin && !evidence.passed && <div style={{ marginTop: 12 }}><Button icon="check" onClick={() => setAsk({ what: "evidence" })}>Accept the new reading</Button></div>}</> : <p className="small faint">Not tried yet.</p>}</Glass>
      </div>
      <div className="grid cols-2">
        <Glass label="By verdict"><Head title="By verdict">First: of the cases given this verdict, how many deserved it. Second: of those that deserved it, how many got it.</Head>
          {m && Object.keys(m.per_verdict).length ? <Table label="By verdict" stacks head={["Verdict", { name: "Labelled", r: true }, "Deserved", "Found"]}>{Object.entries(m.per_verdict).map(([v, x]: any) => <tr key={v}><td><Chip color={verdictColor(v)}>{say("verdict", v)}</Chip></td><td data-of="Labelled" className="r num">{num(x.support)}</td>{[x.precision, x.recall].map((y, i) => <td key={i} data-of={i ? "Found" : "Deserved"}>{y == null ? <span className="faint">Never given</span> : <div className="row"><div style={{ width: 40 }}><Meter value={y} color="var(--s1)" /></div><span className="num">{pct(y, 0)}</span></div>}</td>)}</tr>)}</Table> : <Empty>Not scored yet.</Empty>}
          {m?.wrong?.length > 0 && <details style={{ marginTop: 14 }}><summary>The {num(m.wrong.length)} it gets wrong</summary><Table label="Cases it gets wrong" head={["Case", "A person said", "The rules say", "Read by a person"]}>{m.wrong.map((w: any) => <tr key={w.case_id}><td><Link className="link mono" to={`/cases/${w.case_id}`}>{shortId(w.case_id)}</Link></td><td>{hypName(w.label)}</td><td>{hypName(w.got)}</td><td>{w.reviewed ? <Chip tone="good" icon="check">Yes</Chip> : <Chip tone="critical" icon="x">No</Chip>}</td></tr>)}</Table></details>}</Glass>
        <Glass label="Another bar"><Head title="If the bar for a review were elsewhere">The same cases replayed. A higher bar sends more to a person and lets fewer wrong verdicts through. The full bar is the one in use.</Head>
          {d.sweep.length ? <><h3 style={{ marginBottom: 4 }}>Read by a person</h3><SlotBars height={130} label="Share read by a person at each bar" unit="of cases" format={(v) => pct(v, 0)} data={d.sweep.map((s: any) => ({ key: `Bar at ${pct(s.threshold)}`, tick: pct(s.threshold), value: s.review_rate, mark: s.current }))} />
            <h3 style={{ margin: "12px 0 4px" }}>Wrong and not read</h3>{d.sweep.some((x: any) => x.escaped) ? <SlotBars height={130} label="Wrong verdicts not read at each bar" unit="wrong" color="var(--s2)" data={d.sweep.map((x: any) => ({ key: `Bar at ${pct(x.threshold)}`, tick: pct(x.threshold), value: x.escaped, mark: x.current }))} /> : <p className="muted small">None at any bar tried: on this set a person already reads every verdict the rules get wrong. {me.sim ? "The invented set is small and clean. Expect real use to differ." : ""}</p>}</> : <Empty>The labelled set is empty.</Empty>}</Glass>
      </div>
      <div className="grid cols-21">
        <Glass label="Runs"><Head title="Every run" />{hist.length ? <><Table label="Runs" stacks head={["When", "Result", "What was scored", { name: "Cases", r: true }, { name: "Right", r: true }, { name: "Not read", r: true }]}>{hist.map((h: any) => <tr key={h.run_id}><td className="nowrap faint">{clock(h.time)}</td><td><Chip tone={h.passed ? "good" : "critical"} icon={h.passed ? "check" : "x"}>{(RESULT[h.kind] || RESULT.current)[h.passed ? 0 : 1]}</Chip></td><td className="wide"><b className="strong">{say("run_kind", h.kind)}</b><div className="small faint"><Coded>{h.label}</Coded></div>{h.reasons.length > 0 && <details className="small"><summary>Why</summary><p className="faint">{why(h)}</p></details>}</td><td data-of="Cases" className="r num">{num(h.n)}</td><td data-of="Right" className="r num">{h.accuracy == null ? <span className="faint">Not measured</span> : pct(h.accuracy, 1)}</td><td data-of="Not read" className="r num">{num(h.escaped)}</td></tr>)}</Table><Pager page={page} pages={Math.ceil(d.history.length / size)} total={d.history.length} size={size} onPage={setPage} noun="run" /></> : <Empty>None yet. The rules are scored every night.</Empty>}</Glass>
        <Glass label="The set"><Head title="What is in the set" />{d.set.labels.length ? <ul className="list">{d.set.labels.map((l: any) => <li key={l.label} className="row between"><span>{hypName(l.label)}</span><b className="num">{num(l.n)}</b></li>)}</ul> : <Empty>Empty.</Empty>}
          <h3 style={{ margin: "18px 0 6px" }}>Where the labels came from</h3><ul className="list">{d.set.sources.map((s: any) => <li key={s.source} className="row between"><span>{s.source === "answer_key" ? "The invented answer key, in the simulator only" : s.source === "reviewer" ? "A person's review" : say("basis", s.source)}</span><b className="num">{num(s.n)}</b></li>)}</ul>
          <p className="small faint" style={{ marginTop: 10 }}>A change may ship when it gets at most {pct(d.tolerance)} fewer right and lets no more wrong ones through.</p></Glass>
      </div>
      {ask && (ask.what === "evidence"
        ? <Ask title="Accept the new reading" go="Accept" keep="accept-evidence" onClose={() => setAsk(null)} send={async (reason) => { const x = await post("/quality/accept-evidence", { reason }); r.reload(); return x.sentence || `Accepted for ${count(x.cases, "case")}.`; }}><p>From now on the labelled cases carry the evidence as the agents read it today. Do this when you know why the reading changed.</p></Ask>
        : <Ask title={ask.what === "back" ? "Go back to the rule set before" : `Propose rule set ${ask.s.version}`} go="Score and propose" icon="scale" reason={false} keep={`rules:${ask.what}`} onClose={() => setAsk(null)} send={async () => { const x = ask.what === "back" ? await change("/quality/rule-set/back", "POST", {}, "Put before an admin, under Learning.") : await change("/quality/rule-set", "POST", { version: ask.s.version }, "Put before an admin, under Learning."), y = x.body || {}; r.reload(); me.refresh?.(); return y.proposed === false ? { text: y.sentence, tone: "info" } : y.sentence || x.text; }}><p>It is scored on the labelled cases and put before an admin with what it would change. Nothing changes until then.</p></Ask>)}
    </div>
  );
}
