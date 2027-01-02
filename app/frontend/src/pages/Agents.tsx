import { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { post, useApi } from "../api";
import { can, useMe } from "../App";
import { BeliefChart, GainBars, hypName } from "../charts";
import { clock, count, dec, long, num, pct, units } from "../format";
import { Coded, Ask, Banner, Button, Chip, Empty, Glass, Head, Icon, Meter, Panel, pending, Pips, Segmented, Stat, VerdictChip, When } from "../ui";
import { agent, say, says, words } from "../words";
import { PageHead, shortId, Table } from "./common";

const ICON: Record<string, string> = { plan: "target", dispatch: "send", report: "check", belief: "pulse", skip: "skip", objection: "scale", answer: "undo", challenge: "scale", rebuttal: "undo", escalate: "up", consensus: "check", dissent: "warn", guard: "friday", learn: "learn", handoff: "arrow" };
const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const initials = (a: string) => (a === "friday" ? "FR" : say("agent", a).replace(/^The /, "").slice(0, 2).toUpperCase());
/** Why a case was held for a person, in one sentence. */
export const heldFor = (codes: string[]) => codes.map((h) => says("hold", h)).join("; ");

function Message({ m, showCase }: { m: any; showCase?: boolean }) {
  const friday = m.sender === "friday";
  return (
    <li className={`msg ${friday ? "friday" : "from-agent"} k-${m.kind}`}>
      <div className="face" aria-hidden="true">{initials(m.sender)}</div>
      <div className="bubble">
        <div className="top">
          <b>{agent(m.sender)}</b><span>to {m.recipient === "all" ? "everyone" : agent(m.recipient)}</span>
          <span className="row" style={{ gap: 5 }}><Icon name={ICON[m.kind] || "info"} size={13} />{say("message", m.kind)}</span>
          {m.confidence != null && <span className="num">Confidence {pct(m.confidence)}</span>}{m.cost ? <span className="num">{units(m.cost)}</span> : null}
          <span className="grow" />{showCase && m.case_id && <Link className="link" to={`/cases/${m.case_id}`}>Case <span className="mono">{shortId(m.case_id)}</span></Link>}<span>{clock(m.time)}</span>
        </div>
        <div><Coded>{m.text}</Coded></div>
        {m.trials?.length ? <ul>{m.trials.map((t: string, i: number) => <li key={i}><Coded>{t}</Coded></li>)}</ul> : null}
      </div>
    </li>
  );
}

const ENDED: Record<string, { tone: any; icon: string; text: (x: any) => string }> = {
  conceded: { tone: "accent", icon: "undo", text: (x) => `${agent(x.to)} gave way` }, upheld: { tone: "good", icon: "check", text: (x) => `${agent(x.to)} stood by it` }, refuted: { tone: "good", icon: "check", text: () => "The doubt was answered" },
  open: { tone: "warning", icon: "info", text: () => "Not settled" }, stands: { tone: "warning", icon: "info", text: () => "The doubt stands" }, untestable: { tone: "warning", icon: "info", text: () => "Could not be tested" }, unanswered: { tone: "warning", icon: "info", text: () => "No answer" },
};
/** One question and its answer, and who gave way. */
function Exchange({ x }: { x: any }) {
  const e = ENDED[x.outcome] || ENDED.unanswered;
  return (
    <li className="exchange">
      <div className="row between wrap"><span className="small"><b className="strong">{agent(x.from)}</b> <span className="faint">{x.kind === "challenge" ? "doubts it, and asks" : "objects to"}</span> <b className="strong">{agent(x.to)}</b></span><Chip tone={e.tone} icon={e.icon}>{e.text(x)}</Chip></div>
      <p className="ask"><Coded>{x.asks}</Coded></p>
      {x.answers && <p className="reply"><Coded>{x.answers}</Coded></p>}
    </li>
  );
}
/** What one agent found, and what that did to the belief. */
const Turn = ({ t }: { t: any }) => (
  <li className="turn">
    <div className="face" aria-hidden="true">{initials(t.agent)}</div>
    <div className="grow stack tight">
      <div className="row between wrap"><b className="strong">{agent(t.agent)}</b>{t.changed && <Chip tone="accent" icon="pulse">Changed the lead</Chip>}</div>
      {t.found.map((s: string, i: number) => <p key={i}><Coded>{s}</Coded></p>)}
      {t.trials.length > 0 && <ul className="tests">{t.trials.map((x: any, i: number) => <li key={i}><Coded>{x.sentence}</Coded></li>)}</ul>}
      {t.sentence && <p className="small faint">{t.sentence}</p>}
    </div>
  </li>
);

/* One case as FRIDAY ran it: why it was held, what turned it, who questioned whom, what each agent brought, and every message. */
export function Investigation({ caseId, compact }: { caseId: string; compact?: boolean }) {
  const r = useApi(`/cases/${caseId}/investigation`, [], true), data = r.data;
  const [shown, setShown] = useState<number | null>(null);          // null: everything; a number: a replay is running
  const timer = useRef<number>();
  useEffect(() => { setShown(null); return () => clearInterval(timer.current); }, [caseId]);
  if (!data) return <>{pending(r, 2)}</>;
  if (!data.messages.length) return <Empty icon="friday">FRIDAY has not investigated this case yet.</Empty>;
  const replay = () => {
    clearInterval(timer.current); setShown(1);
    timer.current = window.setInterval(() => setShown((n) => { if (n == null || n >= data.messages.length) { clearInterval(timer.current); return null; } return n + 1; }), 650);
  };
  // A case investigated again has a note for each run; the latest of each kind belongs to what is on the board.
  const notes: any[] = Object.values(Object.fromEntries((data.notes || []).filter((n: any) => n.narrative).map((n: any) => [n.agent + n.purpose, n])));
  const s = { turns: [], exchanges: [], turning: [], quiet: [], ...data.story }, spoke = s.turns.filter((t: any) => !t.quiet), quiet = s.turns.filter((t: any) => t.quiet), gave = s.exchanges.filter((x: any) => x.outcome === "conceded").length, left = s.exchanges.filter((x: any) => !x.gave_way).length;
  const visible = shown == null ? data.messages : data.messages.slice(0, shown), steps = shown == null ? undefined : 1 + visible.filter((m: any) => m.kind === "belief").length;
  return (
    <div className="stack loose">
      {data.hold.length ? <Banner tone="warning"><b>FRIDAY held this case for a person:</b> {heldFor(data.hold)}. The fixed rules still wrote the verdict; a reviewer confirms or corrects it.</Banner> : null}
      <section><Head level={3} title="How the belief moved">The belief decides which test comes next. It never gives the verdict.</Head><BeliefChart steps={data.beliefs} lead={data.lead} upto={steps} height={compact ? 220 : 250} />
        {s.turning.length > 0 ? <ol className="turns">{s.turning.map((t: any, i: number) => <li key={i}><b className="strong">{agent(t.agent)}.</b> <Coded>{t.evidence.join(" ")}</Coded> <span className="muted">{t.sentence}</span></li>)}</ol> : <p className="small faint" style={{ marginTop: 8 }}>The explanation that was likeliest at the start stayed in front throughout.</p>}</section>
      {s.exchanges.length > 0 && <section><Head level={3} title="Who questioned whom" aside={`${count(s.exchanges.length, "question")}, ${num(gave)} gave way${left ? `, ${num(left)} left open` : ""}`}>An agent that gives way does not delete its finding: both stay on record for the person who reads the case.</Head><ul className="exchanges">{s.exchanges.map((x: any) => <Exchange key={x.message_id} x={x} />)}</ul></section>}
      {spoke.length > 0 && <section><Head level={3} title="What each agent brought" /><ol className="brought">{spoke.map((t: any) => <Turn key={t.message_id} t={t} />)}</ol>
        {quiet.length > 0 && <details style={{ marginTop: 8 }}><summary>{count(quiet.length, "more agent")} looked and changed nothing</summary><ul className="stack tight">{quiet.map((t: any) => <li key={t.message_id} className="small"><b className="strong">{agent(t.agent)}.</b> <Coded>{t.found[0] || t.trials[0]?.sentence || "It had nothing to report."}</Coded></li>)}</ul></details>}</section>}
      {data.deep_dive.length > 0 && <section><Head level={3} title="Deep dive">Anyone, a hosted model included, may propose a cause. Only the outcome of a fixed, read-only test counts as evidence.</Head>
        <Table label="Deep dive" head={["Possible cause", "Test that was run", "Outcome", "Proposed by"]}>{data.deep_dive.map((d: any, i: number) => (
          <tr key={i}><td>{hypName(d.hypothesis)}</td><td>{say("experiment", d.probe)}</td><td>{d.outcome === "supports" ? <Chip tone="good" icon="check">Speaks for it</Chip> : d.outcome === "refutes" ? <Chip icon="x">Speaks against it</Chip> : <Chip tone="warning" icon="info">Not settled</Chip>}</td><td className="faint">{d.model === "none" ? "FRIDAY's own belief" : <span className="mono">{d.model}</span>}</td></tr>))}</Table></section>}
      {data.notes_missing && <Banner tone="warning" live>{data.notes_missing}</Banner>}
      {notes.length > 0 && <section><Head level={3} title="Notes a model wrote">Written by a model hosted on Databricks, for reviewers only. No agent reads them and they are not evidence.</Head>
        <ul className="list">{notes.map((n: any, i: number) => <li key={i} className="item" style={{ paddingInline: 0 }}><div className="meta"><b>{agent(n.agent)}</b><span className="mono">{n.model}</span></div><p>{n.narrative}</p></li>)}</ul></section>}
      {data.guard.length > 0 && <section><Head level={3} title="Where a guardrail stepped in" /><ul className="list">{data.guard.map((g: any) => <li key={g.event_id} className="row between wrap"><span><b className="strong">{agent(g.agent)}</b>: {says("guard", g.rule)}</span><Chip tone={g.severity === "strike" ? "critical" : "warning"} icon="friday">{g.severity === "strike" ? "Counts as a strike" : "Noted"}</Chip></li>)}</ul></section>}
      <details><summary>Every message, in order ({num(data.messages.length)})</summary><div className="row end" style={{ marginBottom: 10 }}><Button size="sm" icon="play" onClick={replay} disabled={shown != null}>{shown != null ? `Playing ${shown} of ${data.messages.length}` : "Play it again"}</Button></div>
        <ol className="thread">{visible.map((m: any) => <Message key={m.message_id} m={m} />)}</ol></details>
    </div>
  );
}

/* What is being investigated at this moment: the agents that are done with each case, and what the last of them found. */
function Now({ live }: { live: any }) {
  const usual = live.usual_ms == null ? "" : live.usual_ms < 1000 ? " One usually takes less than a second." : ` One usually takes ${long(live.usual_ms / 1000)}.`;
  const behind = live.waiting ? ` ${count(live.waiting, "case")} ${live.waiting === 1 ? "waits" : "wait"} for ${live.waiting === 1 ? "its" : "their"} turn.` : "", stuck = live.held_up ? ` ${count(live.held_up, "case")} ${live.held_up === 1 ? "waits" : "wait"} for something that does not answer.` : "";
  if (!live.now.length) return <p className="now-line"><Icon name="pulse" size={15} /><span><b>Nothing is being investigated at this moment.</b>{behind}{stuck}{usual}</span></p>;
  return (
    <Glass label="Being investigated now"><Head title="Being investigated now" aside={`${num(live.now.length)} at work`}>{`What is found so far. The conversation is written when an investigation ends.${behind}${stuck}${usual}`}</Head>
      <ul className="list">{live.now.map((c: any) => <li key={c.case_id} style={{ padding: "10px 0" }}><div className="row between wrap"><Link className="link" to={`/cases/${c.case_id}`}>Case <span className="mono">{shortId(c.case_id)}</span></Link><span className="small faint">{c.domain ? words(c.domain) : "No subject area"}, begun <When iso={c.since} /></span></div>
        <div className="row wrap" style={{ gap: 6, margin: "6px 0" }}>{c.agents.map((a: string) => <Chip key={a} icon="check">{agent(a)}</Chip>)}{!c.agents.length && <span className="small faint">The first agent is at work.</span>}</div>{c.last && <p className="small muted"><Coded>{c.last}</Coded></p>}</li>)}</ul></Glass>
  );
}

export function AgentBoard() {
  const [live, setLive] = useState(false), [tick, setTick] = useState(0), r = useApi("/board", [tick]), data = r.data;
  const [q, setQ] = useSearchParams(), view = q.get("view") === "all" ? "all" : "threads";
  const [filter, setFilter] = useState<"all" | "held" | "deep">("all");
  useEffect(() => { if (!live) return; const t = setInterval(() => document.visibilityState === "visible" && setTick((n) => n + 1), 6000); return () => clearInterval(t); }, [live]);
  const threads = useMemo(() => (data?.threads || []).filter((t: any) => (filter === "held" ? t.hold.length : filter === "deep" ? t.deep : true)), [data, filter]);
  const pick = q.get("case") || threads[0]?.case_id;
  const head = <PageHead title="Agent board" under={data && <><Chip icon="board">{count(data.totals.messages, "message")}</Chip><Chip icon="cases">{count(data.totals.investigations, "investigation")}</Chip></>}
    actions={data && <><Segmented label="View" tabs="board" value={view} onChange={(v) => setQ(v === "all" ? { view: "all" } : {})} options={[{ value: "threads", label: "By case" }, { value: "all", label: "Everything, newest first" }]} /><Button size="sm" icon={live ? "stop" : "play"} pressed={live} onClick={() => setLive(!live)}>{live ? "Following" : "Follow live"}</Button></>}>
    What the agents say to each other. FRIDAY plans, sends, questions and guards; the agents report typed findings and object to each other's. Every message is typed data, written out here as a sentence: no agent can hand free text to another.</PageHead>;
  if (!data) return <div className="page">{head}{pending(r)}</div>;
  return (
    <div className="page">{head}
      {data.live && <Now live={data.live} />}
      {!data.messages.length ? <Glass><Empty icon="board">Nothing has been investigated yet. The board fills as FRIDAY works through cases.</Empty></Glass> : <Panel tabs="board" value={view}>{view === "all"
        ? <Glass label="Everything"><ol className="thread">{[...data.messages].reverse().slice(0, 80).map((m: any) => <Message key={m.message_id} m={m} showCase />)}</ol></Glass>
        : <div className="desk">
          <Glass pad={false} label="Investigations"><div style={{ padding: "14px 14px 10px" }}><Segmented label="Which cases" value={filter} onChange={setFilter} options={[{ value: "all", label: "All" }, { value: "held", label: "Held for a person" }, { value: "deep", label: "Deep dive" }]} /></div>
            <div className="list scroller" tabIndex={0} role="group" aria-label="Cases">{threads.map((t: any) => (
              <button type="button" key={t.case_id} className="item" aria-current={pick === t.case_id} onClick={() => setQ({ case: t.case_id })}>
                <span className="row wrap" style={{ gap: 6 }}><VerdictChip verdict={t.cause} sub={t.sub_cause} withheld={t.withheld} />{t.hold.length ? <Chip tone="warning" icon="user">Held</Chip> : null}{t.deep ? <Chip tone="accent" icon="search">Deep dive</Chip> : null}</span>
                <span className="meta"><span className="mono">{shortId(t.case_id)}</span><span>{t.domain || "No subject area"}</span><span>{count(t.messages, "message")}</span><span><When iso={t.time} /></span></span>
              </button>))}{!threads.length && <Empty>Nothing matches.</Empty>}</div></Glass>
          <Glass label="Investigation">{pick ? <><Head title={<>Case <span className="mono">{shortId(pick)}</span></>} aside={<Button size="sm" icon="arrow" to={`/cases/${pick}`}>Open the case</Button>} /><Investigation caseId={pick} compact /></> : <Empty>Choose a case.</Empty>}</Glass>
        </div>}</Panel>}
    </div>
  );
}

function Card({ a, limit, admin, act, children }: { a: any; limit: number; admin: boolean; act: (a: string, what: "suspend" | "reinstate") => void; children?: ReactNode }) {
  return (
    <Glass className={children ? "stack lead" : "stack"} as="section">
      <div className="row between top"><h3 style={{ fontSize: 15.5 }}>{agent(a.agent)}</h3>{a.built === false ? <Chip>Not built yet</Chip> : a.state === "active" ? <Chip tone="good" icon="check">Active</Chip> : <Chip tone="critical" icon="stop">Suspended</Chip>}</div>
      <p className="muted small">{a.role}</p>
      {a.state !== "active" && a.reason && <Banner tone="critical">{a.reason}</Banner>}
      <dl className="kv small">
        {a.built !== false && <><dt>Record</dt><dd>{a.calibration?.n ? `Right ${pct(a.calibration.hit_rate)} of ${count(a.calibration.n, "time")} a person checked` : <span className="faint">Nobody has checked it yet</span>}</dd>
        {a.contribution && <><dt>Brought</dt><dd>{a.contribution.used ? <>What <b>{num(a.contribution.used)}</b> of {count(a.contribution.cases, "verdict")} rest on</> : `None of ${count(a.contribution.cases, "verdict")} rests on it`}{a.contribution.turned ? `. Put the final cause in front ${count(a.contribution.turned, "time")}` : ""}</dd></>}
        <dt>Runs</dt><dd className="num">{num(a.runs)}{a.spent ? `, for ${units(a.spent)}` : ", at no cost"}</dd></>}
        <dt>Limit</dt><dd className="num">{a.max_cost ? `${units(a.max_cost)} for a case` : "It may spend nothing"}</dd>
        <dt>Strikes</dt><dd className="row" style={{ gap: 8 }}><Pips value={a.strikes} max={limit} color="var(--critical)" />{a.strikes} of {limit}</dd>
        <dt>Model</dt><dd>{a.may_call_model ? a.model ? <span className="mono">{a.model}</span> : "May use one; hosted models are off" : "None: code only"}</dd>
        {a.reruns && <><dt>Reruns</dt><dd>May ask Genie One again, when reruns are on</dd></>}
      </dl>
      <details><summary>{a.claims.length ? `May post ${count(a.claims.length, "kind")} of finding` : "May post no finding"}</summary>{a.claims.length > 0 ? <ul className="ticks small">{a.claims.map((c: string) => <li key={c}><Icon name="check" />{say("claim", c)}</li>)}</ul> : <p className="small faint">It works on what the others found.</p>}</details>
      {admin && a.agent !== "friday" && a.built !== false && <div className="row end" style={{ marginTop: "auto" }}>{a.state === "active" ? <Button size="sm" kind="ghost" icon="stop" onClick={() => act(a.agent, "suspend")}>Suspend</Button> : <Button size="sm" kind="primary" icon="play" onClick={() => act(a.agent, "reinstate")}>Reinstate</Button>}</div>}
      {children}
    </Glass>
  );
}

/* One line for the same agent and the same rule, the latest of them, and how often. */
const struck = (rows: any[]) => Object.values(rows.reduce((m: Record<string, any>, g) => { const k = `${g.agent} ${g.rule} ${g.severity}`; m[k] ? m[k].n++ : (m[k] = { g, n: 1 }); return m; }, {}));
/* What the verdicts rest on, agent by agent. */
function Brought({ roster }: { roster: any[] }) {
  const all = roster.filter((a) => a.contribution).sort((a, b) => b.contribution.used - a.contribution.used || b.contribution.turned - a.contribution.turned), most = Math.max(1, ...all.map((a) => a.contribution.used));
  if (!all.length) return null;
  return (
    <Glass label="What each agent brought"><Head title="What each agent brought">Counted on the verdicts that stand. A verdict rests on the findings its rule read. The Hunter and the Tracer serve how far a failure reaches, the Repairer what is proposed, and the Sceptic the doubt: these seldom carry a verdict.</Head>
      <Table label="What each agent brought" stacks head={["Agent", "Verdicts that rest on it", { name: "Put the final cause in front", r: true }, { name: "Spoke against the verdict", r: true }, "With what"]}>{all.map((a) => { const c = a.contribution; return (
        <tr key={a.agent}><td><b className="strong">{agent(a.agent)}</b></td><td data-of="Rest on it" className="wide"><span className="row"><span style={{ flex: 1, minWidth: 60 }}><Meter value={c.used / most} label={`${num(c.used)} of ${num(c.cases)}`} /></span><span className="num nowrap">{num(c.used)} of {num(c.cases)}</span></span></td><td data-of="In front" className="r num">{num(c.turned)}</td><td data-of="Against" className="r num">{num(c.against)}</td>
          <td data-of="With what" className="small">{c.claims.length ? c.claims.map((x: any) => `${say("claim", x.claim)} (${num(x.verdicts)})`).join(", ") : <span className="faint">Nothing a verdict rested on</span>}</td></tr>); })}</Table></Glass>
  );
}

export function Friday() {
  const r = useApi("/friday"), data = r.data, me = useMe();
  const [act, setAct] = useState<{ agent: string; what: "suspend" | "reinstate" } | null>(null);
  const head = <PageHead title="FRIDAY and the agents">FRIDAY plans every investigation, sends each specialist when its test is worth the cost, argues against its own best explanation and holds everyone to a written charter. It posts no finding and gives no verdict: fixed rules decide, and a person decides when FRIDAY and the rules disagree.</PageHead>;
  if (!data) return <div className="page">{head}{pending(r)}</div>;
  const s = data.stats, m = data.models, over = data.measured, specialists = data.roster.filter((a: any) => a.agent !== "friday").length;
  return (
    <div className="page">{head}
      {over && <p className="small faint">Every figure on this page is about the last {num(over.days)} days{over.investigations >= over.most ? `, and the averages about the newest ${num(over.most)} investigations in them` : ""}. How sure an agent may speak rests on every case it was ever checked on.</p>}
      <div className="grid cols-4">
        <Stat label="Investigations" value={s.investigations} sub={`${dec(s.avg_steps)} tests each on average`} icon="friday" />
        <Stat label="Held for a person" value={s.held} sub={`${count(s.dissent, "time")} FRIDAY disagreed with the rules`} icon="user" color="var(--warning)" />
        <Stat label="Doubt removed" value={<>{dec(s.avg_bits_removed)}<small>bits a case</small></>} still sub={`One bit halves the doubt. ${units(s.avg_cost)} a case`} icon="pulse" color="var(--s3)" />
        <Stat label="Model calls" value={s.model_calls} sub={m.on ? `${count(s.model_rejected, "answer")} refused by the screen` : "Hosted models are off"} icon="bolt" color="var(--s1)" />
      </div>
      <Head title={`${count(specialists, "specialist")} and FRIDAY`}>Each may post only the findings its charter lists, spend up to its limit, and speak only as surely as its record allows.</Head>
      <div className="grid roster">{data.roster.map((a: any) => <Card key={a.agent} a={a} limit={data.strikes_to_suspend} admin={can(me, "admin")} act={(x, what) => setAct({ agent: x, what })}>{a.agent === "friday" ? <section className="beside"><Head level={3} title="Why it did not send an agent" />{data.skips.length ? <ul className="list">{data.skips.map((h: any) => <li key={h.reason} className="row between"><span>{capital(say("skipped", h.reason))}</span><b className="num">{num(h.count)}</b></li>)}</ul> : <p className="faint">None.</p>}</section> : null}</Card>)}</div>
      <Brought roster={data.roster} />
      <div className="grid cols-2">
        <Glass label="Worth of each test"><Head title="What each test is worth">The average doubt removed when an agent reports, as measured. Some score low on purpose: the Hunter maps how far a failure reaches once the cause is known.</Head><GainBars data={data.gain} /></Glass>
        <Glass label="Held and skipped" className="stack loose">
          <section><Head title="Why cases were held" />{data.holds.length ? <ul className="list">{data.holds.map((h: any) => <li key={h.reason} className="row between"><span>{say("hold", h.reason)}</span><b className="num">{num(h.count)}</b></li>)}</ul> : <Empty>No case has been held.</Empty>}</section>
          <section><Head level={3} title="Models">Only models served by Databricks, by the name of the endpoint. A web address is refused.</Head><dl className="kv">{Object.entries(m.endpoints).map(([k, v]: any) => <div key={k} style={{ display: "contents" }}><dt>{k === "default" ? "Everything else" : agent(k)}</dt><dd>{v ? <span className="mono">{v}</span> : <span className="faint">{k === "default" ? "Not set" : "As everything else"}</span>}</dd></div>)}</dl></section>
        </Glass>
      </div>
      <Glass label="Guardrails"><Head title="Where a guardrail stepped in">{data.strikes_to_suspend} strikes suspend an agent. FRIDAY then stops sending it, and every case that needs it goes to a person until an admin reinstates it with a reason.</Head>
        {data.guard.length ? <Table label="Guardrail events" stacks head={["Agent", "What happened", "Weight", { name: "Times", r: true }, "Last"]}>{struck(data.guard).map(({ g, n }: any) => <tr key={g.event_id}><td><b className="strong">{agent(g.agent)}</b></td><td data-of="What">{say("guard", g.rule)}</td><td data-of="Weight"><Chip tone={g.severity === "strike" ? "critical" : "warning"} icon={g.severity === "strike" ? "stop" : "info"}>{g.severity === "strike" ? "Strike" : "Note"}</Chip></td><td data-of="Times" className="r num">{num(n)}</td><td data-of="Last" className="nowrap"><When iso={g.time} />{g.case_id && <>, <Link className="link" to={`/cases/${g.case_id}`}>case <span className="mono">{shortId(g.case_id)}</span></Link></>}</td></tr>)}</Table> : <Empty icon="check">Nothing caught. Every agent has stayed inside its charter.</Empty>}
      </Glass>
      {act && <Ask title={`${act.what === "suspend" ? "Suspend" : "Reinstate"} ${says("agent", act.agent)}`} go={act.what === "suspend" ? "Suspend" : "Reinstate"} kind={act.what === "suspend" ? "danger" : "primary"} icon={act.what === "suspend" ? "stop" : "play"} keep={`agent:${act.agent}:${act.what}`} onClose={() => setAct(null)}
        send={async (reason) => { await post(`/friday/agents/${act.agent}/${act.what}`, { reason }); r.reload(); return `${agent(act.agent)} is ${act.what === "suspend" ? "suspended" : "active again"}.`; }}>
        <p>{act.what === "suspend" ? "FRIDAY stops sending this agent. Cases that need it go to a person until it is reinstated." : "Its strikes are cleared and FRIDAY sends it again."}</p></Ask>}
    </div>
  );
}
