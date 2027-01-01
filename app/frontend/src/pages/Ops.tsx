import { useState } from "react";
import { Link } from "react-router-dom";
import { change, post, useApi } from "../api";
import { can, useMe } from "../App";
import { DayBars, LiquidGauge } from "../charts";
import { clock, count, hours, num, pct, person, units } from "../format";
import { Ask, Banner, Button, Chip, Empty, Glass, Head, Icon, pending, Stat, useToast, When } from "../ui";
import { agent, codes, say, verdictLine, words } from "../words";
import { PageHead, Table } from "./common";
import { Escapes } from "./SecondLooks";

/* Lines that say the same one after the other are one line: who did what, the latest of them, and how often. */
const runs = (rows: any[]) => rows.reduce((out: any[], x) => { const last = out[out.length - 1]; if (last && last.x.actor === x.actor && last.x.action === x.action && (last.x.subject === x.subject || x.action === "restricted.viewed")) { last.n++; last.x = { ...last.x, subject: last.x.subject === x.subject ? x.subject : "several cases", cost: (last.x.cost || 0) + (x.cost || 0) }; } else out.push({ x, n: 1 }); return out; }, []);
/* A health check is named by its part: `source.traces`, `platform.warehouse`, `intake.fresh`. */
const CHECK: Record<string, string> = { "source.traces": "The table of questions and answers", "source.annotations": "The table of thumbs", "source.audit": "The audit log", "source.table_changes": "The feed of table changes", "source.directory": "The directory of people", "platform.trace_table": "Trace table of Genie One", "platform.annotations_table": "Annotations of Genie One", "platform.audit_logs": "Audit logs of the platform", "platform.genie_one_mcp": "Genie One", "platform.verifier": "The independent checker", "platform.ontology": "The ontology", "platform.warehouse": "The SQL warehouse", "platform.hosted_models": "Hosted models", "intake.fresh": "Reading is up to date" };
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
/* What a job did, as its own counts. */
const did = (r: any): string => (r == null ? "Finished." : typeof r !== "object" ? String(r) : Object.entries(r).filter(([, v]) => typeof v === "number" || typeof v === "boolean" || typeof v === "string").map(([k, v]) => `${cap(words(k))}: ${typeof v === "number" ? num(v) : v === true ? "yes" : v === false ? "no" : v}`).join(". ") || "Finished. There was nothing to do.");

/* The app holds no key to the seals, so it cannot say that they are right: it says what is sealed, and what the daily check found. */
const SEALED: Record<string, [any, string, string]> = { sealed: ["good", "check", "Sealed up to now"], behind: ["warning", "clock", "Sealing is behind"], broken: ["critical", "x", "The log did not match its seals"], settled: ["warning", "info", "A difference that was explained"], none: ["", "info", "Nothing is sealed yet"] };
function Seals({ s, settle }: { s: any; settle?: () => void }) {
  const [tone, icon, text] = SEALED[s.state] || SEALED.none, by = s.settled;
  return <div className="stack tight"><div><Chip tone={tone} icon={icon}>{text}</Chip></div><p className="small muted">{s.sentence}</p>
    {s.seals > 0 && <p className="small faint">{count(s.seals, "seal")}, the last <When iso={s.last} />.{s.newer_lines ? " Newer lines wait for the next one." : ""}</p>}
    {s.checked && <p className="small faint">Read whole <When iso={s.checked.time} />: {s.checked.ok ? "no difference" : count(s.checked.differences, "difference")}.</p>}
    {by && <p className="small"><b>{person(by.by)}</b> explained {count(by.differences, "difference")} <When iso={by.time} />: {by.note || "the words were removed when their time was up"}</p>}
    {s.alert && s.state === "broken" && <Banner tone="critical">{s.alert.message} Found <When iso={s.alert.time} />.</Banner>}
    {settle && s.may_settle && <div><Button size="sm" icon="check" onClick={settle}>Write down how it came about</Button></div>}</div>;
}

/* What the records say about themselves, and what waits for somebody or something. */
function Records({ rec, health }: { rec: any; health: any }) {
  const admin = can(useMe(), "admin"), [ask, setAsk] = useState<any>(null);      // the check as it was when the form was opened: a later one is not explained by it
  const d = rec.data, r = d?.reconciler, broken = Object.entries(r?.broken || {}) as [string, string[]][], repairs = Object.values(r?.repaired || {}).reduce((s: number, n: any) => s + n, 0) as number;
  const w = d?.watches, q = health?.queue, c = health?.checks, none = <p className="small faint">Nothing.</p>;
  return (
    <div className="grid cols-4">
      {!d ? <div style={{ gridColumn: "1 / -1" }}>{pending(rec, 1)}</div> : <>
        <Glass label="Do the records agree?"><Head title="Do the records agree?" />
          {r.last_run ? <><Chip tone={broken.length ? "critical" : r.overdue ? "warning" : "good"} icon={broken.length ? "x" : r.overdue ? "clock" : "check"}>{broken.length ? `${count(broken.length, "rule")} not kept` : r.overdue ? "The check is overdue" : "They agree"}</Chip>
            <p className="small muted" style={{ marginTop: 8 }}>{broken.length ? `${broken.map(([k, ids]) => `${say("invariant", k)}: ${count(ids.length, "record")}`).join(". ")}. A person has to settle it.` : "Every hour the tables are compared with each other, and what can be repaired is repaired."}</p><p className="small faint">Checked <When iso={r.last_run} />, {repairs ? count(repairs, "repair") : "nothing to repair"}.</p></> : <p className="small muted">The hourly check has not run here yet. An admin can run it below.</p>}</Glass>
        <Glass label="Is the log unchanged?"><Head title="Is the log unchanged?" /><Seals s={d.seals} settle={admin ? () => setAsk(d.seals.open) : undefined} />
          {ask && <Ask title="How did the difference come about?" go="Write it down" keep="settle-log" onClose={() => setAsk(null)} refused={rec.reload} placeholder="What happened to these lines, who did it, and how you know."
            send={async (reason) => { await post("/ops/records/settle", { reason, check_id: ask.check_id }); rec.reload(); return "Written down under your name. Another difference raises the alert again."; }}>
            <p>This explains {count(ask.differences, "difference")}, found <When iso={ask.time} />, and nothing that is found later.{ask.earlier ? ` Before that, ${count(ask.earlier, "check")} found something else that is not there any more. Say what that was as well.` : ""}</p>
            <p>Nothing in the log is put right by this, and nothing is hidden: the lines stay as they are, and every later check finds them again. Your explanation is kept in the log itself. Read the output of the full check first.</p></Ask>}</Glass>
        <Glass label="Watches"><Head title="What was sent, and is watched" />
          <Chip tone={w.ended_not_read ? "warning" : w.running ? "accent" : ""} icon={w.ended_not_read ? "clock" : "eye"}>{w.ended_not_read ? `${count(w.ended_not_read, "watch", "watches")} ended and not read` : `${num(w.running)} running`}</Chip>
          <p className="small muted" style={{ marginTop: 8 }}>{w.next_ends ? <>The next one ends <When iso={w.next_ends} />. </> : null}{w.helped + w.did_not_help ? `${num(w.helped)} ended with a fix that helped, ${num(w.did_not_help)} with one that did not.` : "None has ended with an answer yet."}</p><p className="small"><Link className="link" to="/desk?list=decided">On the approval desk</Link></p></Glass></>}
      <Glass label="Waiting and set aside"><Head title="Waiting and set aside" />
        {!health ? none : <dl className="kv small"><dt>Cases set aside</dt><dd>{q.cases_set_aside ? <Link className="link" to="/health">{count(q.cases_set_aside, "case")} failed every try</Link> : "None"}</dd>
          <dt>Checks owed</dt><dd>{c?.owed ? <>{count(c.owed, "benchmark question")}, the oldest for {hours(c.oldest_hours)}{c.waiting_on ? <><br /><span className={c.waiting_on === "no_checker" ? "bad" : "faint"}>{say("check_waits", c.waiting_on)}.</span></> : <><br /><span className="faint">They run with the next jobs.</span></>}</> : "None"}</dd>
          <dt>Checks set aside</dt><dd>{c?.set_aside ? `${count(c.set_aside, "check")} failed every try` : "None"}</dd>
          {health.check_at_target ? <><dt>To look up</dt><dd><Link className="link" to="/desk?list=check_at_target">{count(health.check_at_target, "send")} at the target</Link></dd></> : null}</dl>}</Glass>
    </div>
  );
}

export function Ops() {
  const me = useMe(), toast = useToast(), r = useApi("/ops"), health = useApi("/health?hours=24").data, records = useApi("/ops/records"), d = r.data, admin = can(me, "admin");
  const [stop, setStop] = useState<boolean | null>(null), [running, setRunning] = useState<string | null>(null), [result, setResult] = useState<{ job: string; text: string } | null>(null);
  const head = <PageHead title="Operations" actions={d && <Button kind={d.pulse.stopped ? "good" : "danger"} icon={d.pulse.stopped ? "play" : "stop"} disabled={d.pulse.stopped && !admin} onClick={() => setStop(!d.pulse.stopped)}>{d.pulse.stopped ? "Release the stop switch" : "Stop everything"}</Button>}>The pulse of Arbiter, what it spends, how often it is wrong, and what it did.</PageHead>;
  if (!d) return <div className="page">{head}{pending(r, 4)}</div>;
  const p = d.pulse, a = d.audit, checks = Object.entries(p.checks) as [string, any][], failing = checks.filter(([, c]) => !c.ok), unseen: any[] = d.alerts.filter((x: any) => !x.seen), kinds = Object.entries(unseen.reduce((g: Record<string, any[]>, x) => { (g[x.kind] ||= []).push(x); return g; }, {}));        // one line for each kind, the latest of it
  const run = async (name: string) => { setRunning(name); try { const x = await post(`/ops/jobs/${name}`); setResult({ job: name, text: did(x.result) }); toast(`${say("job", name)}: finished.`); r.reload(); records.reload(); } catch (e: any) { toast(e.message, "critical"); } finally { setRunning(null); } };
  const compare = async () => { setRunning("compare"); try { setResult({ job: "compare", text: did(await post("/ops/challenger")) }); } catch (e: any) { toast(e.message, "critical"); } finally { setRunning(null); } };
  const seen = async () => { try { await post("/ops/alerts/seen"); r.reload(); } catch (e: any) { toast(e.message, "critical"); } };
  const jobs = [...new Set([...d.jobs, "all"])] as string[], away: any[] = health?.dependencies || [];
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
        <Glass label="Alerts"><Head title="Alerts" aside={admin && unseen.length > 0 && <Button size="sm" icon="check" onClick={seen}>Mark all as seen</Button>}>{unseen.length ? `${num(unseen.length)} not seen yet. ` : ""}<Link className="link" to="/incidents">Work on them as incidents</Link></Head>{unseen.length ? <ul className="list" aria-label="Alerts not seen">{kinds.slice(0, 4).map(([k, all]) => <li key={k} style={{ padding: "9px 0" }}><div className="row between top"><b className="strong">{say("alert", k)}{all.length > 1 ? <span className="faint num"> {num(all.length)} times</span> : null}</b><span className="small faint nowrap"><When iso={all[0].time} /></span></div><p className="small muted">{all[0].message}</p></li>)}{kinds.length > 4 && <li className="small faint" style={{ padding: "9px 0" }}>and {count(kinds.length - 4, "other kind")}</li>}</ul> : <Empty icon="check">Every alert was seen.</Empty>}</Glass>
      </div>
      <Records rec={records} health={health} />
      <div className="grid cols-2">
        <Glass label="Dependencies"><Head title="What it depends on" aside={<Link className="link" to="/health">System health</Link>} />
          {away.length > 0 && <Banner tone="critical">{away.map((x) => `${x.label || say("dependency", x.name)}: ${count(x.cases_waiting, "case")} waiting`).join(". ")}</Banner>}
          <ul className="ticks two">{[...failing, ...checks.filter(([, c]) => c.ok)].map(([n, c]) => <li key={n} className={c.ok ? "yes" : c.critical ? "no" : "open"}><Icon name={c.ok ? "check" : "x"} /><span>{CHECK[n] || cap(words(n.split(".").pop()!))}<small>{c.ok ? "" : "Failing. "}{cap(c.detail || "")}</small></span></li>)}</ul></Glass>
        <Glass label="Spend"><Head title="Spent each day">Units for reruns and independent checks, the last 14 days.</Head><DayBars data={d.cost} label={`Spent each day, ${units(d.cost.reduce((s: number, x: any) => s + x.cost, 0))} in 14 days`} height={190} />
          <dl className="kv small" style={{ marginTop: 14 }}><dt>Benchmark</dt><dd>{count(d.benchmark.active, "question")} in use, {num(d.benchmark.retired)} retired</dd></dl></Glass>
      </div>
        <Glass label="Jobs"><Head title="Jobs">They run on a schedule in the workspace.{admin ? " You can run one now." : ""}</Head>
          <ul className="jobs">{jobs.map((j) => <li key={j} className="row between"><div><b className="strong">{say("job", j)}</b>{!codes("job").includes(j) ? null : <span className="small faint mono"> {j}</span>}</div>{admin && <Button size="sm" icon="play" disabled={!!running} onClick={() => run(j)}>{running === j ? "Running…" : "Run"}</Button>}</li>)}
            <li className="row between"><div><b className="strong">Compare with another rule set</b><p className="small faint">Past cases are replayed through it. Nothing is changed.</p></div>{admin && <Button size="sm" icon="scale" disabled={!!running} onClick={compare}>{running === "compare" ? "Comparing…" : "Compare"}</Button>}</li></ul>
          {result && <div style={{ marginTop: 12 }}><Banner live tone="good"><b>{result.job === "compare" ? "Compared" : say("job", result.job)}.</b> {result.text}</Banner></div>}</Glass>
      <div className="grid cols-2">
        <Glass label="Rule by rule"><Head title="Rule by rule">How often a person corrected what each rule decided.</Head>{a.by_rule.length ? <Table label="Rules" head={["Rule", { name: "Read", r: true }, { name: "Corrected", r: true }]}>{a.by_rule.map((x: any) => <tr key={x.rule}><td>{say("rule", x.rule)}</td><td className="r num">{num(x.reviewed)}</td><td className="r num">{num(x.overturned)}</td></tr>)}</Table> : <p className="faint small">Nothing was read yet.</p>}</Glass>
        <Glass label="Patterns that come back"><Head title="Patterns that come back" aside={num(d.patterns.length)} />{d.patterns.length ? <ul className="list">{d.patterns.slice(0, 6).map((g: any, i: number) => <li key={i} className="row between top"><span>{verdictLine(g.verdict || g.cause, g.sub_cause)} <span className="faint small">{words(g.domain)}</span></span><span className="nowrap small">{count(g.cases, "case")}</span></li>)}</ul> : <p className="faint small">None yet. They form from confirmed cases.</p>}</Glass>
      </div>
      <Glass label="Activity"><Head title="What happened last" aside={can(me, "admin") && <Link className="link" to="/audit">The whole audit trail</Link>}>The log only grows. Nobody can change or delete a line, neither people nor agents.</Head>
        <Table label="What happened last" stacks head={["When", "Who", "What", "About", { name: "Cost", r: true }]}>{runs(d.activity).slice(0, 15).map(({ x, n }: any) => <tr key={x.activity_id}><td className="nowrap faint">{clock(x.time)}</td><td data-of="Who">{agent(x.actor)}</td><td data-of="What">{say("action", x.action)}{n > 1 && <span className="faint">, {num(n)} times in a row</span>}</td><td data-of="About" className="mono small faint">{/^case_/.test(x.subject || "") ? <Link className="link" to={`/cases/${x.subject}`}>{x.subject}</Link> : /^fix_/.test(x.subject || "") ? <Link className="link" to={`/desk/${x.subject}`}>{x.subject}</Link> : x.subject}</td><td data-of="Cost" className="r num">{x.cost ? units(x.cost) : <span className="faint">None</span>}</td></tr>)}</Table></Glass>
      {stop !== null && <Ask title={stop ? "Stop everything" : "Release the stop switch"} go={stop ? "Stop now" : "Ask for the release"} kind={stop ? "danger" : "good"} icon={stop ? "stop" : "play"} reason={stop ? "optional" : true} keep={`stop:${stop}`} onClose={() => setStop(null)} send={async (reason) => { const x = await change("/ops/stop", "POST", { on: stop, reason }, stop ? "Stopped. No case is investigated and nothing leaves Arbiter." : "Released."); r.reload(); me.refresh?.(); return x.text; }}>
        <p>{stop ? "No case is investigated any further, nothing is asked again, and no fix or notice leaves. New feedback is still read, so nothing is lost. It works at once." : "Cases are investigated again, and approved fixes are sent if sending is on. A second admin has to agree, under Changes."}</p></Ask>}
    </div>
  );
}
