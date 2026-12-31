import { useState } from "react";
import { Link } from "react-router-dom";
import { change, post, useApi } from "../api";
import { can, useMe } from "../App";
import { DayBars, LiquidGauge } from "../charts";
import { clock, count, num, pct, person, units } from "../format";
import { Ask, Banner, Button, Chip, Empty, Glass, Head, Icon, pending, Stat, useToast, When } from "../ui";
import { agent, codes, say, verdictLine, words } from "../words";
import { PageHead, Table } from "./common";
import { Escapes } from "./SecondLooks";

/* A health check is named by its part: `source.traces`, `platform.warehouse`, `intake.fresh`. */
const CHECK: Record<string, string> = { "source.traces": "The table of questions and answers", "source.annotations": "The table of thumbs", "source.audit": "The audit log", "source.table_changes": "The feed of table changes", "source.directory": "The directory of people", "platform.trace_table": "Trace table of Genie One", "platform.annotations_table": "Annotations of Genie One", "platform.audit_logs": "Audit logs of the platform", "platform.genie_one_mcp": "Genie One", "platform.verifier": "The independent checker", "platform.ontology": "The ontology", "platform.warehouse": "The SQL warehouse", "platform.hosted_models": "Hosted models", "intake.fresh": "Reading is up to date" };
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
/* What a job did, as its own counts. */
const did = (r: any): string => (r == null ? "Finished." : typeof r !== "object" ? String(r) : Object.entries(r).filter(([, v]) => typeof v === "number" || typeof v === "boolean" || typeof v === "string").map(([k, v]) => `${cap(words(k))}: ${typeof v === "number" ? num(v) : v === true ? "yes" : v === false ? "no" : v}`).join(". ") || "Finished. There was nothing to do.");

export function Seals({ s }: { s: any }) {
  if (!s) return <p className="small faint">The state of the seals is not reported yet.</p>;
  const bad = s.ok === false || s.intact === false;
  return <div className="stack tight"><div><Chip tone={bad ? "critical" : s.last || s.sealed_to ? "good" : ""} icon={bad ? "x" : "check"}>{bad ? "The log does not match its seals" : s.last || s.sealed_to ? "The log matches its seals" : "Nothing is sealed yet"}</Chip></div>{s.sentence && <p className="small muted">{s.sentence}</p>}{(s.last || s.sealed_to) && <p className="small faint">Last sealed <When iso={s.last || s.sealed_to} /></p>}</div>;
}

export function Ops() {
  const me = useMe(), toast = useToast(), r = useApi("/ops"), health = useApi("/health?hours=24").data, d = r.data, admin = can(me, "admin");
  const [stop, setStop] = useState<boolean | null>(null), [running, setRunning] = useState<string | null>(null), [result, setResult] = useState<{ job: string; text: string } | null>(null);
  const head = <PageHead title="Operations" actions={d && <Button kind={d.pulse.stopped ? "good" : "danger"} icon={d.pulse.stopped ? "play" : "stop"} disabled={d.pulse.stopped && !admin} onClick={() => setStop(!d.pulse.stopped)}>{d.pulse.stopped ? "Release the stop switch" : "Stop everything"}</Button>}>The pulse of Arbiter, what it spends, how often it is wrong, and what it did.</PageHead>;
  if (!d) return <div className="page">{head}{pending(r, 4)}</div>;
  const p = d.pulse, a = d.audit, checks = Object.entries(p.checks) as [string, any][], failing = checks.filter(([, c]) => !c.ok), unseen = d.alerts.filter((x: any) => !x.seen);
  const run = async (name: string) => { setRunning(name); try { const x = await post(`/ops/jobs/${name}`); setResult({ job: name, text: did(x.result) }); toast(`${say("job", name)}: finished.`); r.reload(); } catch (e: any) { toast(e.message, "critical"); } finally { setRunning(null); } };
  const compare = async () => { setRunning("compare"); try { setResult({ job: "compare", text: did(await post("/ops/challenger")) }); } catch (e: any) { toast(e.message, "critical"); } finally { setRunning(null); } };
  const seen = async () => { try { await post("/ops/alerts/seen"); r.reload(); } catch (e: any) { toast(e.message, "critical"); } };
  const jobs = [...new Set([...d.jobs, "all"])] as string[], rec = health?.reconciler, away: any[] = health?.dependencies || [];
  return (
    <div className="page">{head}
      {p.stopped && <Banner tone="critical" icon="stop"><b>Stopped.</b> No case is investigated and nothing leaves Arbiter. Feedback is still read. Releasing the switch takes two admins.{d.stop_switch?.reason ? ` ${person(d.stop_switch.by)}: ${d.stop_switch.reason}` : ""}</Banner>}
      {p.safe_mode && <Banner tone="warning"><b>Safe mode.</b> Something Arbiter cannot do without failed its check. Reruns and sending are paused until it passes.</Banner>}
      <div className="grid cols-4">
        <Stat label="Pulse" value={p.ok ? "Healthy" : "Not well"} sub={`${checks.length - failing.length} of ${checks.length} checks pass`} color={p.ok ? "var(--good)" : "var(--critical)"} icon="pulse" />
        <Stat label="Spent today" value={units(p.spent_today)} still sub={`Of at most ${units(p.spend_cap)}`} color="var(--s1)" icon="bolt"><LiquidGauge value={p.spend_cap ? p.spent_today / p.spend_cap : 0} size={64} label="Share of the limit for today" /></Stat>
        <Stat label="Corrected when read" value={pct(a.overturn_rate, 0)} sub={`${num(a.overturned)} of ${num(a.reviewed)} verdicts a person read`} color={a.overturn_alarm ? "var(--critical)" : "var(--s4)"} icon="scale" />
        <Stat label="Planted tests caught" value={`${num(a.planted_caught)} of ${num(a.planted_done)}`} sub={`${num(a.planted)} planted, ${num(a.planted_missed)} missed`} color="var(--s7)" icon="flag" />
      </div>
      <div className="grid cols-2">
        <Glass label="What slips through"><Head title="What slips through" aside={<Link className="link" to="/second-looks">{count(a.second_look_queue.length, "second look")} waiting</Link>}>Verdicts that no person read, and how many of them are wrong. This is another figure than the one above, which is about verdicts a person did read.</Head>
          {a.escape_alarm && <div style={{ marginBottom: 12 }}><Banner tone="critical">More wrong verdicts slip through than the target allows. Raise the bar for a review.</Banner></div>}<Escapes e={a.escapes} /></Glass>
        <Glass label="Alerts"><Head title="Alerts" aside={admin && unseen.length > 0 && <Button size="sm" icon="check" onClick={seen}>Mark all as seen</Button>}>{unseen.length ? `${num(unseen.length)} not seen yet. ` : ""}<Link className="link" to="/incidents">Work on them as incidents</Link></Head>{unseen.length ? <ul className="list scroller short" tabIndex={0} aria-label="Alerts not seen">{unseen.map((x: any) => <li key={x.id} style={{ padding: "9px 0" }}><div className="row between top"><b className="strong">{say("alert", x.kind)}</b><span className="small faint nowrap"><When iso={x.time} /></span></div><p className="small muted">{x.message}</p></li>)}</ul> : <Empty icon="check">Every alert was seen.</Empty>}</Glass>
      </div>
      <div className="grid cols-3">
        <Glass label="Dependencies"><Head title="What it depends on" aside={<Link className="link" to="/health">System health</Link>} />
          {away.length > 0 && <Banner tone="critical">{away.map((x) => `${x.label || say("dependency", x.name)}: ${count(x.cases_waiting, "case")} waiting`).join(". ")}</Banner>}
          <ul className="ticks">{[...failing, ...checks.filter(([, c]) => c.ok)].map(([n, c]) => <li key={n} className={c.ok ? "yes" : c.critical ? "no" : "open"}><Icon name={c.ok ? "check" : "x"} /><span>{CHECK[n] || cap(words(n.split(".").pop()!))}<small>{c.ok ? "" : "Failing. "}{cap(c.detail || "")}</small></span></li>)}</ul></Glass>
        <Glass label="Integrity" className="stack loose">
          <section><Head title="Do the records agree?" />{rec?.last_run ? <><Chip tone={Object.keys(rec.broken).length ? "critical" : rec.overdue ? "warning" : "good"} icon={Object.keys(rec.broken).length ? "x" : "check"}>{Object.keys(rec.broken).length ? `${count(Object.keys(rec.broken).length, "rule")} not kept` : rec.overdue ? "The check is overdue" : "They agree"}</Chip><p className="small faint" style={{ marginTop: 6 }}>Checked <When iso={rec.last_run} />, {count(Object.values(rec.repaired).reduce((s: number, n: any) => s + n, 0) as number, "repair")}</p></> : <p className="small faint">The hourly check has not run here yet.</p>}</section>
          <section><Head level={3} title="Is the log unchanged?">The activity log is sealed, so that a changed line would show.</Head><Seals s={d.seals || health?.seals} /></section>
          <section><Head level={3} title="Set aside" />{health?.queue.set_aside ? <Link className="link" to="/health">{count(health.queue.set_aside, "case")} failed every try</Link> : <p className="small faint">No case is set aside.</p>}{health?.check_at_target ? <p><Link className="link" to="/desk?list=check_at_target">{count(health.check_at_target, "send")} to look up at the target</Link></p> : null}</section>
        </Glass>
        <Glass label="Spend"><Head title="Spent each day">Units for reruns and independent checks, the last 14 days.</Head><DayBars data={d.cost} label={`Spent each day, ${units(d.cost.reduce((s: number, x: any) => s + x.cost, 0))} in 14 days`} height={190} />
          <dl className="kv small" style={{ marginTop: 14 }}><dt>Benchmark</dt><dd>{count(d.benchmark.active, "question")} in use, {num(d.benchmark.retired)} retired</dd><dt>Watches</dt><dd>{d.watches ? d.watches.sentence || `${num(d.watches.running)} running` : <Link className="link" to="/desk?list=decided">On the approval desk</Link>}</dd></dl></Glass>
      </div>
      <div className="grid cols-2">
        <Glass label="Jobs"><Head title="Jobs">They run on a schedule in the workspace.{admin ? " You can run one now." : ""}</Head>
          <ul className="list">{jobs.map((j) => <li key={j} className="row between"><div><b className="strong">{say("job", j)}</b>{!codes("job").includes(j) ? null : <span className="small faint mono"> {j}</span>}</div>{admin && <Button size="sm" icon="play" disabled={!!running} onClick={() => run(j)}>{running === j ? "Running…" : "Run"}</Button>}</li>)}
            <li className="row between"><div><b className="strong">Compare with another rule set</b><p className="small faint">Past cases are replayed through it. Nothing is changed.</p></div>{admin && <Button size="sm" icon="scale" disabled={!!running} onClick={compare}>{running === "compare" ? "Comparing…" : "Compare"}</Button>}</li></ul>
          {result && <div style={{ marginTop: 12 }}><Banner live tone="good"><b>{result.job === "compare" ? "Compared" : say("job", result.job)}.</b> {result.text}</Banner></div>}</Glass>
        <Glass label="Rules and patterns" className="stack loose">
          <section><Head title="Rule by rule">How often a person corrected what each rule decided.</Head>{a.by_rule.length ? <Table label="Rules" head={["Rule", { name: "Read", r: true }, { name: "Corrected", r: true }]}>{a.by_rule.map((x: any) => <tr key={x.rule}><td>{say("rule", x.rule)}</td><td className="r num">{num(x.reviewed)}</td><td className="r num">{num(x.overturned)}</td></tr>)}</Table> : <p className="faint small">Nothing was read yet.</p>}</section>
          <section><Head level={3} title="Patterns that come back" aside={num(d.patterns.length)} />{d.patterns.length ? <ul className="list">{d.patterns.slice(0, 6).map((g: any, i: number) => <li key={i} className="row between top"><span>{verdictLine(g.verdict || g.cause, g.sub_cause)} <span className="faint small">{words(g.domain)}</span></span><span className="nowrap small">{count(g.cases, "case")}</span></li>)}</ul> : <p className="faint small">None yet. They form from confirmed cases.</p>}</section></Glass>
      </div>
      <Glass label="Activity"><Head title="What happened last" aside={can(me, "admin") && <Link className="link" to="/audit">The whole audit trail</Link>}>The log only grows. Nobody can change or delete a line, neither people nor agents.</Head>
        <Table label="What happened last" head={["When", "Who", "What", "About", { name: "Cost", r: true }]}>{d.activity.slice(0, 15).map((x: any) => <tr key={x.activity_id}><td className="nowrap faint">{clock(x.time)}</td><td>{agent(x.actor)}</td><td>{say("action", x.action)}</td><td className="mono small faint">{/^case_/.test(x.subject || "") ? <Link className="link" to={`/cases/${x.subject}`}>{x.subject}</Link> : /^fix_/.test(x.subject || "") ? <Link className="link" to={`/desk/${x.subject}`}>{x.subject}</Link> : x.subject}</td><td className="r num">{x.cost ? units(x.cost) : <span className="faint">None</span>}</td></tr>)}</Table></Glass>
      {stop !== null && <Ask title={stop ? "Stop everything" : "Release the stop switch"} go={stop ? "Stop now" : "Ask for the release"} kind={stop ? "danger" : "good"} icon={stop ? "stop" : "play"} reason={stop ? "optional" : true} keep={`stop:${stop}`} onClose={() => setStop(null)} send={async (reason) => { const x = await change("/ops/stop", "POST", { on: stop, reason }, stop ? "Stopped. No case is investigated and nothing leaves Arbiter." : "Released."); r.reload(); me.refresh?.(); return x.text; }}>
        <p>{stop ? "No case is investigated any further, nothing is asked again, and no fix or notice leaves. New feedback is still read, so nothing is lost. It works at once." : "Cases are investigated again, and approved fixes are sent if sending is on. A second admin has to agree, under Changes."}</p></Ask>}
    </div>
  );
}
