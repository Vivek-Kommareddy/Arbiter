import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { post, useApi, VERDICT_ORDER, verdictColor } from "../api";
import { can, useMe } from "../App";
import { RangeBar } from "../charts";
import { clock, count, day, dec, fig, num, pct, person, units, prose } from "../format";
import { Coded, Ask, Banner, Button, Chip, Empty, Field, FixState, Glass, Head, Icon, Meter, Panel, pending, Segmented, StateChip, useNarrow, VerdictChip, When } from "../ui";
import { agent, cause, codes, evidence, say, says, verdictLine, verdictSays, words } from "../words";
import { Investigation } from "./Agents";
import { Claims, Decision, Lifecycle, PageHead, Proof, shortId, teamName, Watch } from "./common";
import { EvidenceDossier } from "./Evidence";

/* ---------- a person's part: review, second look, assignment ---------- */
function useVerdict(not?: string) {
  const meta = useApi("/meta").data, choices = VERDICT_ORDER.filter((v) => v !== not || v === "ai_wrong");
  const [to, setTo] = useState(""), [sub, setSub] = useState("");
  const subs: { name: string }[] = meta?.sub_causes || [];
  const form = (
    <div className="grid cols-2" style={{ gap: 12 }}>
      <Field label="The right verdict"><select className="select" value={to} onChange={(e) => setTo(e.target.value)} required><option value="">Choose one</option>{choices.map((v) => <option key={v} value={v}>{say("verdict", v)}</option>)}</select></Field>
      {to === "ai_wrong" && <Field label="What went wrong"><select className="select" value={sub} onChange={(e) => setSub(e.target.value)} required><option value="">Choose one</option>{subs.map((s) => <option key={s.name} value={s.name}>{cause(s.name)}</option>)}</select></Field>}
    </div>);
  return { form, ready: !!to && (to !== "ai_wrong" || !!sub), body: { verdict: to || null, sub_cause: to === "ai_wrong" ? sub : null } };
}
const OUTCOMES = [["confirmed", "Confirm it"], ["overturned", "Correct it"], ["closed_no_action", "Close, do nothing"]] as const;

function Review({ onClose, done, refused, ...read }: { c: any; verdict: any; onClose: () => void; done: () => void; refused: () => void }) {
  const [{ c, verdict }] = useState(read);      // the verdict this person has read, whatever arrives meanwhile
  const [outcome, setOutcome] = useState<string>("confirmed"), right = useVerdict(verdict.verdict), wrong = outcome === "overturned";
  return (
    <Ask title="Review this verdict" go={OUTCOMES.find(([k]) => k === outcome)![1]} keep={`review:${c.case_id}`} ready={!wrong || right.ready} onClose={onClose} refused={refused}
      send={async (reason) => { await post(`/cases/${c.case_id}/review`, { outcome, reason, ...(wrong ? right.body : { verdict: null, sub_cause: null }) }); done(); return outcome === "confirmed" ? "Confirmed. The drafted fixes go to the approval desk." : wrong ? "Corrected. New drafts are made for the right cause." : "Closed. Nothing is sent."; }}>
      <div className="row wrap"><span className="muted">The verdict now</span><VerdictChip verdict={verdict.verdict} sub={verdict.sub_cause} /></div>
      <Segmented label="Your decision" value={outcome} onChange={setOutcome} options={OUTCOMES.map(([value, label]) => ({ value, label }))} />
      {wrong && <>{right.form}<Banner tone="warning">Drafts that were not sent yet are withdrawn. Kinds of fix that passed in auto mode on this case go back to a person.</Banner></>}
    </Ask>);
}

export function SecondLook({ c: given, onClose, done, refused }: { c: any; onClose: () => void; done: () => void; refused?: () => void }) {
  const [c] = useState(given);
  const [agrees, setAgrees] = useState<"" | "yes" | "no">(""), right = useVerdict(c.cause);
  return (
    <Ask title="Second look" go="Record" keep={`second:${c.case_id}`} ready={agrees === "yes" || (agrees === "no" && right.ready)} onClose={onClose} refused={refused} placeholder="What you read, and what it showed you."
      send={async (reason) => { await post(`/cases/${c.case_id}/second-look`, { agrees: agrees === "yes", reason, ...(agrees === "no" ? right.body : {}) }); done(); return agrees === "yes" ? "Recorded. The verdict stands." : "Recorded. The case is open again under your verdict."; }}>
      <p>The Auditor drew this case at random. Nobody else is asked to agree: say what you see. It tells how often verdicts that nobody read are wrong.</p>
      <div className="row wrap"><span className="muted">The verdict</span><VerdictChip verdict={c.cause} sub={c.sub_cause} /></div>
      <fieldset className="choices"><legend>Is the verdict right?</legend><label><input type="radio" name="agree" checked={agrees === "yes"} onChange={() => setAgrees("yes")} /><span>Yes, it is right</span></label><label><input type="radio" name="agree" checked={agrees === "no"} onChange={() => setAgrees("no")} /><span>No, it is wrong</span></label></fieldset>
      {agrees === "no" && right.form}
    </Ask>);
}

/* ---------- what happens now, and what would change the verdict ---------- */
function Next({ c, next, go, staff }: { c: any; next: any; go: () => void; staff: boolean }) {
  return (
    <Glass label="What happens next" className="stack">
      <Head title="What happens next" aside={next?.who && next.who !== "arbiter" ? <Chip tone="warning" icon="user">Waits for {next.who === "owner" ? "the owner" : `${/^[aeiou]/.test(next.who) ? "an" : "a"} ${says("role", next.who)}`}</Chip> : next?.who === "arbiter" ? <Chip tone="accent" icon="auto">Arbiter is on it</Chip> : undefined} />
      <Lifecycle state={c.state} />
      {next && <div className="next"><p className="now"><Coded>{prose(next.sentence)}</Coded></p>
        {next.steps?.length > 0 && <ol className="ticks">{next.steps.map((s: any, i: number) => <li key={i} className={s.done ? "yes" : "open"}><Icon name={s.done ? "check" : "clock"} /><span><Coded>{prose(s.sentence)}</Coded>{s.done ? <span className="sr"> (done)</span> : <span className="sr"> (still to do)</span>}</span></li>)}</ol>}
        {next.to && (!next.to.startsWith("/cases/") || c.may_review) && <div>{next.to.startsWith("/cases/") ? <Button kind="primary" icon="arrow" onClick={go}>Review the verdict</Button> : <Button kind="primary" icon="arrow" to={next.to}>{next.to.startsWith("/desk") ? "Open it on the approval desk" : "Go there"}</Button>}</div>}</div>}
      {staff && c.review_note && <p className="small faint">{c.review_note}</p>}
    </Glass>);
}

function Verdict({ data, verdict }: { data: any; verdict: any }) {
  const ev = data.evidence, causes: any[] = ev?.causes || [], would = ev?.would_change, d = ev?.decision, c = data.case;
  if (c.withheld) return <Glass label="Verdict"><Head title="Verdict" /><p className="row top"><Icon name="hidden" /><span>Withheld: a small group. So few people asked about this that the outcome would point at one of them.</span></p></Glass>;
  if (!verdict) return <Glass label="Verdict"><Head title="Verdict" /><Empty>No verdict yet.</Empty></Glass>;
  return (
    <Glass label="Verdict" className="stack">
      <Head title="Verdict" aside={<span className="small">Rules {verdict.rules_version}</span>} />
      <p className="now-verdict" style={{ "--c": verdictColor(verdict.verdict) } as any}>{verdictLine(verdict.verdict, verdict.sub_cause)}</p>
      <p className="muted small">{verdictSays(verdict.verdict, verdict.sub_cause)}</p>
      <div className="stack tight"><div className="row between small"><span className="faint">Confidence</span><b className="num">{pct(verdict.confidence)}</b></div><Meter value={verdict.confidence} color={verdictColor(verdict.verdict)} label={`Confidence ${pct(verdict.confidence)}`} /></div>
      {causes.length > 0 && <section><h3 style={{ marginBottom: 8 }}>{causes.length === 1 ? "Its cause" : `All ${causes.length} causes`}</h3><ul className="list">{causes.map((x: any, i: number) => (
        <li key={i} style={{ padding: "9px 0" }} className="stack tight"><div className="row between top"><b className="strong">{cause(x.cause)}</b>{x.confidence != null && <span className="num faint">{pct(x.confidence)}</span>}</div>
          <p className="small muted"><Coded>{x.sentence}</Coded></p>{x.asset && <span className="mono small faint">{x.asset}</span>}
          <div className="row wrap small">{x.headline && causes.length > 1 && <Chip tone="accent">Named in the verdict</Chip>}{x.fix_id ? <Link className="link" to={`/desk/${x.fix_id}`}>Its fix: {says("fix_state", x.fix_state)}</Link> : <span className="faint">No fix is drafted for it</span>}</div></li>))}</ul></section>}
      <dl className="kv small">
        <dt>Decided by</dt><dd>{verdict.rule === "human_review" ? "A person" : `Fixed rule: ${say("rule", verdict.rule).replace(/^The |^Teams |^No |^A /, (x: string) => x.toLowerCase())}`}, <When iso={verdict.created_at} /></dd>
        {verdict.support?.held_by?.length > 0 && <><dt>Held because</dt><dd>{verdict.support.held_by.map((h: string) => says("hold", h)).join("; ")}</dd></>}
        {d?.for?.length > 0 && <><dt>Rests on</dt><dd><ul className="stack tight">{d.for.map((s: string) => <li key={s}>{evidence(s)}</li>)}</ul></dd></>}
        {d?.against?.length > 0 && <><dt>Against it</dt><dd><ul className="stack tight">{d.against.map((s: string) => <li key={s}>{evidence(s)}</li>)}</ul></dd></>}
        {verdict.precedents?.length > 0 && <><dt>Precedents</dt><dd>{count(verdict.precedents.length, "earlier decision")} followed</dd></>}
        {data.verdicts.length > 1 && <><dt>Earlier</dt><dd>{count(data.verdicts.length - 1, "verdict")} replaced</dd></>}
      </dl>
      {verdict.reviewer ? <Banner tone={verdict.review_outcome === "overturned" ? "warning" : "good"} icon={verdict.review_outcome === "overturned" ? "undo" : "check"}><b>{say("review_outcome", verdict.review_outcome)}</b> by {person(verdict.reviewer)}. {verdict.review_reason}</Banner> : <p className="small faint">No person has read it. Fixed rules gave it, not a model.</p>}
      {(would || ev?.would_change_note) && <section className="well"><h3>What would change it</h3>{would ? <><ul className="ticks" style={{ margin: "8px 0" }}>{would.changes.map((x: any) => <li key={x.finding_id} className="open"><Icon name="arrow" />{x.sentence}</li>)}</ul><p className="small">{would.sentence}</p>{would.others?.length > 0 && <details className="small" style={{ marginTop: 6 }}><summary>Other changes that would</summary>{would.others.map((o: any, i: number) => <p key={i} style={{ marginTop: 4 }}>{typeof o === "string" ? o : o.sentence}</p>)}</details>}</> : <p className="small muted" style={{ marginTop: 6 }}>{ev.would_change_note}</p>}</section>}
    </Glass>);
}

/* ---------- the tabs ---------- */
const reading = (k: string, v: any) => `${words(k)}: ${Array.isArray(v) ? v.join(", ") : typeof v === "number" ? fig(v) : v && typeof v === "object" ? JSON.stringify(v) : String(v)}`;
function Answer({ r, first, missing }: { r: any; first: any; missing?: string }) {
  const x = r || first;
  if (!x) return <Empty>The question and the answer were removed when their time was up.</Empty>;
  return (
    <div className="stack">
      {missing && <Banner tone="warning" live>{missing}</Banner>}
      <Banner icon={r ? "eye" : "lock"}>{r ? <><b>Restricted.</b> You see the original with your reviewer rights. Opening it is on the record.</> : "This is the cleaned record. The original question, answer and SQL are for reviewers only."}</Banner>
      <dl className="kv"><dt>Question</dt><dd>{x.question}</dd><dt>Answer</dt><dd>{x.answer || <span className="faint">None was recorded</span>}</dd>{r?.error && <><dt>Error</dt><dd className="bad">{r.error}</dd></>}
        <dt>Asked</dt><dd>{clock(x.time)}{first?.channel ? `, through ${words(first.channel)}` : ""}{first?.team ? `, ${teamName(first.team).toLowerCase()}` : ""}</dd><dt>Answered by</dt><dd className="mono">{x.agent || "Not known"}</dd>
        <dt>Tables cited</dt><dd>{x.cited_assets?.length ? <span className="mono">{x.cited_assets.join(", ")}</span> : <span className="faint">None</span>}</dd>{r?.tools?.length > 0 && <><dt>Tools used</dt><dd>{r.tools.map((t: any) => words(t.name)).join(", ")}</dd></>}</dl>
      {r?.sql && <div><h3 style={{ marginBottom: 8 }}>The SQL Genie One ran</h3><pre className="draft mono sql" tabIndex={0} aria-label="SQL">{r.sql}</pre></div>}
    </div>);
}
function Findings({ list }: { list: any[] }) {
  if (!list.length) return <Empty>No findings yet. The agents have not worked on this case.</Empty>;
  return <div className="stack"><p className="small faint">Agents write findings from a closed list, never free text. Fixed rules decide the verdict from these rows.</p><ul className="list">{list.map((f) => (
    <li key={f.finding_id} style={{ padding: "10px 0" }}><div className="row between top"><span><b className="strong">{say("claim", f.claim)}</b> <span className="faint small">{agent(f.agent)}</span></span><span className="num faint nowrap">{pct(f.confidence)}</span></div>
      {Object.keys(f.value || {}).length > 0 && <details><summary className="small">What was read</summary><p className="mono small muted">{Object.entries(f.value).filter(([, v]) => v !== "" && v != null).map(([k, v]) => reading(k, v)).join("; ")}</p></details>}</li>))}</ul></div>;
}
function Reports({ turns }: { turns: any[] }) {
  const [all, setAll] = useState(false), shown = all ? turns : turns.slice(0, 10);
  return <><ul className="list">{shown.map((t) => (
    <li key={t.turn_id} style={{ padding: "12px 0" }} className="stack tight"><div className="row between top"><b className="strong">{t.question || "The question was removed"}</b><span className="small faint nowrap">{t.time?.length === 10 ? day(t.time) : clock(t.time)}</span></div><p className="muted">{t.answer || "No answer"}</p>
      <div className="meta">{t.signals?.thumb && <Chip tone={t.signals.thumb === "down" ? "critical" : "good"} icon={t.signals.thumb === "down" ? "thumbDown" : "check"}>Thumbs {t.signals.thumb}</Chip>}{codes("signal").filter((k) => t.signals?.[k]).map((k) => <span key={k}>{say("signal", k)}</span>)}{t.team && <span>{teamName(t.team)}</span>}
        {t.score && <span className="row" style={{ gap: 8 }}>Satisfaction {pct(t.score.satisfaction, 0)}<span style={{ width: 80 }}><RangeBar value={t.score.satisfaction} low={t.score.low} high={t.score.high} /></span></span>}</div></li>))}</ul>{turns.length > 10 && <button type="button" className="link" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${turns.length}`}</button>}</>;
}
function History({ list }: { list: any[] }) {
  const [all, setAll] = useState(false), shown = all ? list : list.slice(0, 25);
  return <><ol className="timeline">{shown.map((t) => <li key={t.activity_id} className="tl"><div className="a">{say("action", t.action)}</div><div className="t">{agent(t.actor)}, {clock(t.time)}{t.cost ? `, ${units(t.cost)}` : ""}</div></li>)}</ol>{list.length > 25 && <button type="button" className="link" style={{ marginTop: 10 }} onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${num(list.length)}`}</button>}</>;
}

const LIVE = ["awaiting_approval", "check_at_target", "held", "approved", "sending"];
function Fix({ f }: { f: any }) {
  const fixed = <><div className="draft short" tabIndex={0} aria-label="The draft">{f.draft}</div>{f.claims?.length > 0 && <Claims claims={f.claims} />}<Proof proof={f.proof} brief /><Watch watch={f.watch_result} /><Decision f={f} /></>;
  return (
    <li className="stack" style={{ padding: "16px 0" }}>
      <div className="row between top wrap"><div className="grow"><b className="strong"><Coded>{f.title}</Coded></b><p className="small faint">{say("fix_type", f.type)}{f.cause ? `, for: ${says("cause", f.cause.replace("ai_wrong:", ""))}` : ""}</p></div><div className="row wrap"><FixState f={f} />{(LIVE.includes(f.state) || (f.taken_back && f.taken_back.live !== false)) && <Button size="sm" icon="desk" to={`/desk/${f.fix_id}`}>{f.state === "awaiting_approval" ? "Decide" : "Open"}</Button>}</div></div>
      {f.taken_back && (f.taken_back.live === false ? <p className="small muted">{f.taken_back.sentence}</p> : <Banner tone="critical">{f.taken_back.sentence}</Banner>)}
      {f.unmet?.length > 0 && <Banner tone="warning"><b>It cannot leave yet.</b> {f.unmet.join(" ")}</Banner>}
      <details open={f.state === "awaiting_approval" || undefined}><summary>The draft, its proof and its record</summary><div className="stack">{fixed}</div></details>
    </li>);
}
function Fixes({ fixes }: { fixes: any[] }) {
  const [all, setAll] = useState(false), order = [...fixes].sort((a, b) => Number(LIVE.includes(b.state)) - Number(LIVE.includes(a.state)) || (b.created_at || "").localeCompare(a.created_at || "")), shown = all ? order : order.slice(0, 4);
  return <Glass label="Fixes"><Head title="Fixes" aside={fixes.length ? count(fixes.length, "draft") : undefined}>What was drafted for this case, newest first.</Head>{fixes.length ? <><ul className="list">{shown.map((f) => <Fix key={f.fix_id} f={f} />)}</ul>{fixes.length > 4 && <button type="button" className="link" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${fixes.length}`}</button>}</> : <Empty>No fix has been drafted.</Empty>}</Glass>;
}

export function CaseDetail() {
  const { id } = useParams(), me = useMe(), r = useApi(`/cases/${id}`, [], true), data = r.data, [q, setQ] = useSearchParams();
  const narrow = useNarrow(1240), [ask, setAsk] = useState<"review" | "second" | "assign" | null>(null), [who, setWho] = useState("");
  const ops = useApi(can(me, "reviewer", "admin") ? "/ops" : null).data;
  if (!data) return <div className="page"><PageHead title={r.error ? "Case" : "Opening the case"} />{pending(r, 4)}</div>;
  const c = data.case, verdict = data.verdicts.find((v: any) => !v.superseded) || data.verdicts[0], ev = data.evidence, done = () => { r.reload(); me.refresh?.(); };
  const drawn = (ops?.audit?.second_look_queue || []).includes(c.case_id), reviewer = can(me, "reviewer", "admin"), settled = ["close", "learn", "settled"].includes(c.state);
  const tabs = [["evidence", "Evidence"], ["answer", "The answer"], ["findings", `Findings ${num(data.findings.length)}`], ["reports", `Reports ${num(data.turns.length)}`], ["agents", "Investigation"], ["history", "History"]], tab = tabs.some(([k]) => k === q.get("tab")) ? q.get("tab")! : "evidence";
  return (
    <div className="page">
      <PageHead title={c.question || "The question was removed when its time was up"} name={`Case ${shortId(c.case_id)}`} actions={<>
        {reviewer && drawn && <Button icon="eye" onClick={() => setAsk("second")}>Second look</Button>}{reviewer && !settled && <Button icon="user" onClick={() => setAsk("assign")}>Assign</Button>}
        {reviewer && verdict && c.may_review && <Button kind="primary" icon="check" onClick={() => setAsk("review")}>Review the verdict</Button>}</>}
        under={<><VerdictChip verdict={c.cause} sub={c.sub_cause} withheld={c.withheld} /><StateChip state={c.state} /><Chip>{say("trigger", c.trigger)}</Chip>{c.planted && <Chip tone="accent" icon="target">Planted test</Chip>}{c.reopened ? <Chip tone="serious" icon="undo">Reopened {c.reopened === 1 ? "once" : `${c.reopened} times`}</Chip> : null}</>}>
        Case <span className="mono">{shortId(c.case_id)}</span>{c.domain ? `, ${words(c.domain)}` : ""}{c.owner ? `, owned by ${words(c.owner)}` : ""}. Opened <When iso={c.opened_at} />{c.withheld ? "" : <>, {count(c.members, "report")}{c.reach != null ? `, reach ${c.reach}` : ""}{c.impact != null ? `, impact ${c.impact} of 3` : ""}{c.priority != null ? `, priority ${dec(c.priority)}` : ""}</>}.</PageHead>
      <div className="grid cols-21">
        <div className="grid">
          <Next c={c} next={ev?.next} go={() => setAsk("review")} staff={reviewer} />
          {narrow && <Verdict data={data} verdict={verdict} />}
          <Glass label="The case file" className="stack">
            <Segmented label="The case file" tabs="case" value={tab} onChange={(t) => setQ(t === "evidence" ? {} : { tab: t }, { replace: true })} options={tabs.map(([value, label]) => ({ value, label }))} />
            <Panel tabs="case" value={tab}>
              {tab === "evidence" ? <EvidenceDossier ev={ev} statement={data.restricted?.sql} /> : tab === "answer" ? <Answer r={data.restricted} first={data.turns[0]} missing={data.restricted_missing} /> : tab === "findings" ? <Findings list={data.findings} /> : tab === "reports" ? <Reports turns={data.turns} /> : tab === "agents" ? <Investigation caseId={c.case_id} /> : <History list={data.timeline} />}</Panel>
          </Glass>
          <Fixes fixes={data.fixes} />
        </div>
        <div className="grid">
          {!narrow && <Verdict data={data} verdict={verdict} />}
          {data.recalls.length > 0 && <Glass label="Recalls"><Head title="Recalls" aside={<Link className="link" to="/recalls">The register</Link>}>People who received the wrong answer.</Head><ul className="list">{Object.entries(data.recalls.reduce((a: any, x: any) => ({ ...a, [x.state]: (a[x.state] || 0) + 1 }), {})).map(([s, n]: any) => <li key={s} className="row between"><StateChip kind="recall_state" state={s} /><b className="num">{num(n)}</b></li>)}</ul></Glass>}
          {c.related_cases?.length > 0 && <Glass label="Related cases"><Head title="Related cases" /><ul className="list">{c.related_cases.map((x: string) => <li key={x}><Link className="link" to={`/cases/${x}`}>Case <span className="mono">{shortId(x)}</span></Link></li>)}</ul></Glass>}
        </div>
      </div>
      {ask === "review" && verdict && <Review c={c} verdict={verdict} onClose={() => setAsk(null)} done={done} refused={r.reload} />}
      {ask === "second" && <SecondLook c={c} onClose={() => setAsk(null)} done={done} refused={r.reload} />}
      {ask === "assign" && <Ask title="Who should review this case" go="Assign" icon="user" reason={false} keep={`assign:${c.case_id}`} ready={/.+@.+/.test(who)} onClose={() => setAsk(null)} send={async () => { await post("/assignments", { item_type: "case", item_id: c.case_id, assignee: who.trim(), due_at: null }); done(); return `Assigned to ${person(who.trim())}.`; }}>
        <Field label="Address"><input className="input" type="email" value={who} onChange={(e) => setWho(e.target.value)} placeholder="name@company.com" autoComplete="off" /></Field><p className="small faint">An assignment puts the case on somebody's list. It gives nobody a right.</p></Ask>}
    </div>
  );
}
