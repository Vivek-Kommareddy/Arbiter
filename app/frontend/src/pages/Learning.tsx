import { useState } from "react";
import { Link } from "react-router-dom";
import { change, post, useApi } from "../api";
import { can, useMe } from "../App";
import { Calibration, hypName, SlotLines } from "../charts";
import { count, day, num, pct, person } from "../format";
import { Ask, Banner, Button, Chip, Empty, Glass, Head, pending, Stat, StateChip, useToast, When } from "../ui";
import { agent, cause, say, says, words } from "../words";
import { PageHead, shortId, Table } from "./common";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
export const title = (p: any) => { const c = p.change || {}; return p.kind === "threshold" ? `${c.to > c.from ? "Raise" : "Lower"} the bar for a review from ${pct(c.from)} to ${pct(c.to)}` : p.kind === "rule_review" ? `Send every verdict of the rule “${say("rule", p.target)}” to a person` : p.kind === "rule_set" ? (c.back ? `Go back to rule set ${c.to}` : `Use rule set ${c.to} instead of ${c.from}`) : p.kind === "metric_ruling" ? c.case_id ? `Settle one question: case ${shortId(c.case_id)}` : `Settle the definition of ${words(p.target)}` : say("proposal", p.kind); };

/* What replaying the past showed. Each kind of proposal has its own evidence, and what is not known is said to be. */
/** A verdict as a lesson keeps it. An unsettled case is counted under "nobody was at fault", and no rule ever said that. */
const ruled = (code: string) => (code === "no_fault" || code === "unresolved" ? says("verdict", "unresolved") : says("cause", code.replace("ai_wrong:", "")));

export function Shown({ p }: { p: any }) {
  const e = p.evidence || {}, r = p.replay || {}, c = p.change || {};
  const row = (label: string, v: any) => (v == null || v === "" ? null : <div key={label}><dt>{label}</dt><dd className={typeof v === "string" && v.length > 34 ? "small" : ""}>{v}</dd></div>);
  const facts = p.kind === "threshold" ? [
    row("Tried on", r.cases != null && count(r.cases, "past verdict")),
    row(r.extra_reviews < 0 ? "Fewer reviews" : "More reviews", r.extra_reviews != null && num(Math.abs(r.extra_reviews))),
    row("Wrong verdicts a person would have read first", r.overturns_seen != null && `${num(r.overturns_caught)} of ${num(r.overturns_seen)}`),
    row("Slipped through, and led to this", e.escaped_overturns?.length && count(e.escaped_overturns.length, "wrong verdict")),
    row("Second looks behind it", e.shown && `${num(e.shown.wrong)} wrong of ${num(e.shown.n)}, so between ${pct(e.shown.lower)} and ${pct(e.shown.upper)}`),
    row("Target", r.target != null && `At most ${pct(r.target)} wrong`)]
    : p.kind === "rule_review" ? [row("Corrected by a person", `${num(e.overturned)} of ${num(e.reviewed)}`), row("More reviews", r.extra_reviews != null && num(r.extra_reviews))]
    : p.kind === "rule_set" ? [
      row("Accuracy on the labelled set", e.now && e.then && `${pct(e.now.accuracy)} now, ${pct(e.then.accuracy)} with it`), row("Wrong and not read", e.now && e.then && `${num(e.now.escaped)} now, ${num(e.then.escaped)} with it`), row("Read by a person", e.now && e.then && `${pct(e.now.review_rate)} now, ${pct(e.then.review_rate)} with it`),
      row("Rules that differ", c.rules?.length && c.rules.map((x: string) => say("rule", x)).join(", ")), row("New causes it may name", c.sub_causes?.length && c.sub_causes.map((x: string) => cause(x)).join(", "))]
    : [row("For", c.case_id ? <>Only the exact question of <Link className="link" to={`/cases/${c.case_id}`}>case {shortId(c.case_id)}</Link></> : c.domain ? words(c.domain) : "Every subject area"), row("Holds from", c.effective_from ? day(c.effective_from) : "The approval"), row("Holds until", c.expires_at ? day(c.expires_at) : "It is replaced")];
  return <>
    {facts.some(Boolean) && <dl className="sums">{facts}</dl>}
    {p.kind === "metric_ruling" && c.decision && <blockquote className="well quote"><span className="lab">The ruling</span><p>{c.decision}</p></blockquote>}
    {e.passed === false && <Banner tone="critical"><b>It did worse on the labelled set.</b> {(e.reasons || []).join("; ")}</Banner>}
    {r.changes?.length > 0 && <details><summary>{count(r.changes.length, "past case")} would get another verdict</summary><Table label="Cases that would change" head={["Case", "Now", "With it"]}>{r.changes.slice(0, 50).map((x: any, i: number) => <tr key={i}><td className="mono small">{(x.case_id || "").slice(5, 13) || i + 1}</td><td>{hypName(x.now || "")}{x.right_now ? ", right" : ""}</td><td>{hypName(x.then || "")}{x.right ? ", right" : ""}{x.escapes ? ", and nobody would read it" : ""}</td></tr>)}</Table></details>}
  </>;
}

function Proposal({ p, admin, decide }: { p: any; admin: boolean; decide: (d: "approved" | "rejected") => void }) {
  return (
    <li className="stack" style={{ padding: "18px 0" }}>
      <Head level={3} title={title(p)} aside={<StateChip kind="proposal_state" state={p.state} />}>{say("proposal", p.kind)}. {p.proposed_by ? `Proposed by ${agent(p.proposed_by)}` : "Proposed by FRIDAY"}, <When iso={p.created_at} /></Head>
      {p.sentence && <p>{p.sentence}</p>}<Shown p={p} />
      {p.decided_by && <p className="small faint">{say("proposal_state", p.state)} by {person(p.decided_by)}{p.reason ? `: ${p.reason}` : ""}</p>}
      {p.state === "proposed" && (admin ? <div className="row end"><Button kind="danger" icon="x" onClick={() => decide("rejected")}>Refuse</Button><Button kind="good" icon="check" onClick={() => decide("approved")}>Approve</Button></div> : <p className="small faint">Only an admin decides on it.</p>)}
    </li>
  );
}

/* What was learned, from which case, and what it has changed since. */
function Learned({ d }: { d: any }) {
  const [all, setAll] = useState(false), rows = all ? d.from : d.from.slice(0, 6), e = d.effects;
  return (
    <Glass label="What was learned"><Head title="What was learned, and from which case">Each ruling of a person teaches something. What it came to is counted on the cases that were opened later.</Head>
      <dl className="sums" style={{ marginBottom: 14 }}><div><dt>Cases sent to a person because one like them was corrected</dt><dd className="num">{num(e.cases_sent_to_a_person)}</dd></div><div><dt>Investigations begun with the test that settled earlier ones</dt><dd className="num">{num(e.investigations_led)}</dd></div><div><dt>Findings trusted less because of an agent's record</dt><dd className="num">{num(e.confidence_lowered)}</dd></div><div><dt>Changes an admin approved</dt><dd className="num">{num(e.changes_approved)}</dd></div></dl>
      {d.from.length ? <ul className="learned">{rows.map((x: any) => <li key={x.case_id}>
        <div className="row between wrap top"><p className="strong grow lead-line">{x.sentence}</p><span className="row wrap small faint">{x.corrected && <Chip tone="warning" icon="undo">Corrected</Chip>}<Link className="link" to={`/cases/${x.case_id}`}>Case <span className="mono">{shortId(x.case_id)}</span></Link><When iso={x.at} /></span></div>
        {x.taught.length > 0 && <ul className="taught">{x.taught.map((t: string, i: number) => <li key={i}>{t} <span className="faint">{x.since[i]}</span></li>)}</ul>}</li>)}</ul> : <Empty icon="learn">Nothing yet. It begins with the first verdict a person confirms or corrects.</Empty>}
      {d.from.length > 6 && <button type="button" className="link" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show the last ${num(d.from.length)}`}</button>}</Glass>
  );
}

export function Learning() {
  const r = useApi("/learning"), d = r.data, me = useMe(), toast = useToast(), [pick, setPick] = useState<{ p: any; yes: boolean } | null>(null), [busy, setBusy] = useState(false), [old, setOld] = useState(false);
  const sweep = async () => { setBusy(true); try { const x = await post("/learning/sweep"); toast(`Learned from ${count(x.absorbed, "more case")}.`); r.reload(); } catch (e: any) { toast(e.message, "critical"); } setBusy(false); };
  const head = <PageHead title="Learning" actions={d && can(me, "admin") && <Button icon="learn" onClick={sweep} disabled={busy}>{busy ? "Learning…" : "Learn from confirmed cases now"}</Button>}>The agents learn from every verdict a person confirmed and every fix that held in use. They never change a rule or a threshold: they propose it, replay it on past cases, and an admin decides.</PageHead>;
  if (!d) return <div className="page">{head}{pending(r)}</div>;
  const c = d.counts, waiting = d.proposals.filter((p: any) => p.state === "proposed"), decided = d.proposals.filter((p: any) => p.state !== "proposed"), last = d.trend?.[d.trend.length - 1], known = d.calibration.filter((a: any) => a.n);
  const proposals = (
      <Glass label="Proposals"><Head title="Proposed changes" aside={waiting.length ? <Chip tone="warning" icon="clock">{num(waiting.length)} waiting</Chip> : undefined}>What would check fewer verdicts, or change a rule, takes two admins: the second decides under Changes.</Head>
        {waiting.length ? <ul className="list">{waiting.map((p: any) => <Proposal key={p.proposal_id} p={p} admin={can(me, "admin")} decide={(x) => setPick({ p, yes: x === "approved" })} />)}</ul> : <p className="muted">Nothing is proposed. A proposal comes when the record shows that a rule or the bar for a review should move, up or down.</p>}
        {decided.length > 0 && <><button type="button" className="link" onClick={() => setOld(!old)}>{old ? "Hide what was decided" : `Show ${num(decided.length)} decided`}</button>{old && <ul className="list">{decided.map((p: any) => <Proposal key={p.proposal_id} p={p} admin={false} decide={() => {}} />)}</ul>}</>}</Glass>);
  return (
    <div className="page">{head}
      {waiting.length > 0 && proposals}
      {d.learned && <Learned d={d.learned} />}
      {!waiting.length && proposals}
      <div className="grid cols-4">
        <Stat label="Learned from" value={c.cases_learned_from} sub="Cases a person or a fix confirmed" icon="learn" />
        <Stat label="Test results kept" value={c.observations} sub="Each tied to a confirmed cause" icon="pulse" color="var(--s3)" />
        <Stat label="Playbooks" value={c.playbooks} sub="Kinds of case with a known first test" icon="cases" color="var(--s1)" />
        <Stat label="Lessons" value={c.lessons} sub="From verdicts a person corrected" icon="undo" color="var(--warning)" />
      </div>
      {d.withheld && <Banner icon="hidden">Some of this comes from small groups and is left out.</Banner>}
      {d.trend?.length > 1 && <div className="grid cols-2">
        <Glass label="Verdicts over time"><Head title="Do the verdicts get better?">Every night the rules are replayed on every case a person has labelled. Corrected verdicts enter as failures.</Head>
          <SlotLines label={`Share right each night, ${pct(last.accuracy)} at the last`} unit="" format={(v) => pct(v)} slots={d.trend.map((t: any) => day(t.time))} series={[{ name: "Right", color: "var(--s1)", values: d.trend.map((t: any) => t.accuracy) }, { name: "Read by a person", color: "var(--s3)", values: d.trend.map((t: any) => t.review_rate) }]} />
          <p className="small faint" style={{ marginTop: 8 }}>At the last: {pct(last.accuracy, 1)} of {num(last.n)} labelled cases, and {count(last.escaped, "wrong verdict")} that nobody read.</p></Glass>
        <Glass label="What changed"><Head title="What changed, and who changed it" />{d.changes?.length ? <ul className="list scroller short" tabIndex={0} aria-label="Changes">{d.changes.map((x: any, i: number) => <li key={i} style={{ padding: "9px 0" }}><div className="row between top"><b className="strong">{say("action", x.action)}</b><span className="small faint nowrap"><When iso={x.time} /></span></div><p className="small faint">{agent(x.actor)}{x.detail?.from ? `: from ${says("verdict", x.detail.from)} to ${says("verdict", x.detail.to)}` : x.detail?.agent ? `: ${says("agent", x.detail.agent)}` : ""}</p>{x.detail?.reason && <p className="small muted">{x.detail.reason}</p>}</li>)}</ul> : <Empty>Nothing has changed how Arbiter decides.</Empty>}</Glass></div>}
      <div className="grid cols-2">
        <Glass label="Starting belief"><Head title="Where FRIDAY starts from">The bar is what it now assumes before any test, the tick what it was built with.</Head>{d.priors.length ? d.priors.slice(0, 3).map((p: any) => <section key={p.domain} style={{ marginBottom: 18 }}><h3 style={{ marginBottom: 8 }}>{p.domain === "*" ? "Every subject area" : cap(words(p.domain))} <span className="faint small">{count(p.cases, "case")}</span></h3>{p.sentence && <p className="small muted" style={{ marginBottom: 8 }}>{p.sentence}</p>}<div className="stack tight">{p.shift.map((x: any) => <div key={x.hypothesis} className="shift"><span>{hypName(x.hypothesis)}</span><span className="track" aria-hidden="true"><i style={{ width: `${Math.min(100, x.learned * 250)}%` }} /><b style={{ left: `${Math.min(100, x.design * 250)}%` }} /></span><span className="num faint">{pct(x.design, 0)} to <b className="strong">{pct(x.learned, 0)}</b></span></div>)}</div></section>) : <Empty>Nothing yet. It begins with the first verdict a person confirms.</Empty>}</Glass>
        <Glass label="How sure, how right"><Head title="Is each agent as sure as it should be?">Each dot sets what an agent said against how often it was right. On the dashed line the two agree. FRIDAY caps an agent that claims too much.</Head>{known.length ? <div className="grid cols-auto" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))" }}>{known.map((a: any) => <div key={a.agent}><b className="strong">{agent(a.agent)}</b><p className="small faint">Right {pct(a.hit_rate)} of {count(a.n, "time")}</p><Calibration bins={a.bins} size={200} /></div>)}</div> : <Empty>No ruling to compare with yet.</Empty>}</Glass>
      </div>
        <Glass label="Playbooks"><Head title="Playbooks">When a new case is like these, FRIDAY first runs the test that settled the earlier ones.</Head>{d.playbooks.length ? <Table label="Playbooks" head={["Kind of case", "What settles it", "Usual cause", { name: "Cases", r: true }]}>{d.playbooks.map((b: any) => { const [domain, trigger, status] = b.key.split("|"); return <tr key={b.key}><td>{domain === "*" ? "Any subject area" : cap(words(domain))}<div className="small faint">{say("trigger", trigger)}{status !== "ok" ? ", the answer failed" : ""}</div></td><td>{agent(b.decisive)} <span className="faint num">{pct(b.share)}</span></td><td>{b.truth ? hypName(b.truth) : <span className="faint">Withheld</span>}</td><td className="r num">{num(b.cases)}</td></tr>; })}</Table> : <Empty>None yet. One forms when the same kind of case is confirmed twice.</Empty>}</Glass>
        <Glass label="Lessons"><Head title="Lessons from corrected verdicts">A new case with the same evidence goes to a person, whatever the rules say.</Head>{d.lessons.length ? <ul className="list">{d.lessons.map((l: any) => <li key={l.signature} style={{ padding: "9px 0" }}>The rules said <b className="strong">{ruled(l.said)}</b>. A reviewer ruled <b className="strong">{ruled(l.truth)}</b>.<div className="small faint">{count(l.cases.length, "case")}, <When iso={l.updated_at} /></div></li>)}</ul> : <Empty>No verdict was corrected in a review.</Empty>}
</Glass>
      <p className="small faint">What is kept: counts, ids and patterns of evidence. No question, no answer and no person.</p>
      {pick && <Ask title={title(pick.p)} go={pick.yes ? "Approve" : "Refuse"} kind={pick.yes ? "good" : "danger"} icon={pick.yes ? "check" : "x"} keep={`proposal:${pick.p.proposal_id}:${pick.yes}`} onClose={() => setPick(null)}
        send={async (reason) => { const x = await change(`/learning/proposals/${pick.p.proposal_id}/decide`, "POST", { decision: pick.yes ? "approved" : "rejected", reason }, pick.yes ? "Approved. It holds for every case from now on." : "Refused. The same thing is not proposed again."); r.reload(); me.refresh?.(); return x.text; }} refused={r.reload}>
        {pick.p.sentence && <p>{pick.p.sentence}</p>}<p className="muted small">{pick.yes ? "It holds for every case investigated from then on. If it means that a person reads fewer verdicts, a second admin has to approve it too." : "Nothing changes."}</p></Ask>}
    </div>
  );
}
