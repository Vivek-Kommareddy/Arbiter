import { Fragment, useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { post, useApi } from "../api";
import { can, useMe } from "../App";
import { between, clock, count, day, num, person } from "../format";
import { Coded, Ask, Banner, Button, Chip, Empty, Field, Glass, Head, pageOf, Pager, pending, Segmented, Stat, StateChip, usePast, When } from "../ui";
import { agent, says, say } from "../words";
import { PageHead, shortId } from "./common";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const SEV: Record<string, any> = { critical: "critical", major: "serious", minor: "" };
const STATUS: Record<string, [any, string, string]> = { open: ["critical", "warn", "Open"], acknowledged: ["warning", "user", "Taken"], resolved: ["good", "check", "Resolved"] };
const Severity = ({ s }: { s: string }) => <Chip tone={SEV[s]} icon={s === "minor" ? "info" : "warn"}>{cap(s)}</Chip>;
const Status = ({ s }: { s: string }) => <Chip tone={STATUS[s]?.[0]} icon={STATUS[s]?.[1]}>{STATUS[s]?.[2] || cap(s)}</Chip>;
const kindOf = (i: any) => (i.kind === "alert" && i.key ? say("alert", i.key) : say("incident", i.kind));

export function Incidents() {
  const [q, setQ] = useSearchParams(), show = (q.get("show") as "active" | "resolved" | "all") || "active", severity = q.get("severity") || "", page = pageOf(q);
  const set = (n: Record<string, string>, replace = false) => setQ((old) => { const p = new URLSearchParams(old); if (!("page" in n)) p.delete("page"); Object.entries(n).forEach(([k, v]) => (v ? p.set(k, v) : p.delete(k))); return p; }, { replace });
  const r = useApi(`/incidents?page=${page}&page_size=25${show === "all" ? "" : `&status=${show}`}${severity ? `&severity=${severity}` : ""}`), d = r.data, { reload } = r;
  useEffect(() => { const t = setInterval(() => document.visibilityState === "visible" && reload(), 30000); return () => clearInterval(t); }, [reload]);      // an incident resolves by itself: keep the list honest
  const past = usePast(d, (p) => set({ page: p > 1 ? String(p) : "" }, true));
  const live = d ? d.counts.open + d.counts.acknowledged : 0;
  const head = <PageHead title="Incidents" actions={d && <><select className="select" style={{ width: "auto" }} aria-label="Severity" value={severity} onChange={(e) => set({ severity: e.target.value })}><option value="">Every severity</option>{["critical", "major", "minor"].map((s) => <option key={s} value={s}>{cap(s)}</option>)}</select>
    <Segmented label="Which incidents" value={show} onChange={(v) => set({ show: v === "active" ? "" : v })} options={[{ value: "active", label: `Need attention ${num(live)}` }, { value: "resolved", label: `Resolved ${num(d.counts.resolved)}` }, { value: "all", label: "All" }]} /></>}>What is broken, who has it, and what to do. An incident opens when a problem appears and resolves when the problem is gone. Nobody closes one by hand.</PageHead>;
  if (!d || past) return <div className="page">{head}{pending({ ...r, data: null }, 4)}</div>;
  const c = d.counts, sev = d.by_severity;
  return (
    <div className="page">{head}
      <div className="grid cols-4">
        <Stat label="Open" value={c.open} sub={c.open ? "Nobody has taken them" : "Nothing waits for an owner"} icon="warn" color={c.open ? "var(--critical)" : "var(--s-neutral)"} />
        <Stat label="Taken" value={c.acknowledged} sub="Somebody has them" icon="user" color={c.acknowledged ? "var(--warning)" : "var(--s-neutral)"} />
        <Stat label="Worst now" value={d.worst ? cap(d.worst) : "None"} sub={live ? `${num(sev.critical)} critical, ${num(sev.major)} major, ${num(sev.minor)} minor` : "All clear"} icon="gauge" color={d.worst === "critical" ? "var(--critical)" : d.worst === "major" ? "var(--serious)" : "var(--good)"} />
        <Stat label="Resolved" value={c.resolved} sub={`In the last ${num(d.window_days)} days`} icon="check" color="var(--good)" />
      </div>
      {d.incidents.length ? <><ul className="list">{d.incidents.map((i: any) => (
        <li key={i.id}><Link className="item edged" to={`/incidents/${i.id}`} style={{ "--c": i.status === "resolved" ? "var(--good)" : i.severity === "critical" ? "var(--critical)" : i.severity === "major" ? "var(--serious)" : "var(--s-neutral)" } as any}>
          <span className="row between top wrap"><span className="q grow">{i.title}</span><span className="row"><Severity s={i.severity} /><Status s={i.status} /></span></span>
          <span className="meta"><span>{kindOf(i)}</span>{i.cases ? <span>{count(i.cases, "case")}</span> : null}{i.fixes ? <span>{count(i.fixes, "fix", "fixes")}</span> : null}{i.agents?.length ? <span>{i.agents.map((a: string) => agent(a)).join(", ")}</span> : null}{i.unseen_alerts ? <span>{count(i.unseen_alerts, "unseen alert")}</span> : null}
            <span>{i.status === "resolved" ? `Lasted ${between(i.opened_at, i.resolved_at || i.last_seen)}` : `For ${between(i.opened_at)}`}</span><span>{i.owner ? `With ${person(i.owner)}` : i.status === "resolved" ? "" : "With nobody"}</span>{i.remedies.length ? <span>{count(i.remedies.length, "remedy", "remedies")} ready</span> : null}</span></Link></li>))}</ul>
        <Pager page={d.page} pages={d.pages} total={d.total} size={d.page_size} onPage={(p) => set({ page: String(p) })} noun="incident" order="worst first" /></>
        : <Glass><Empty icon="check">{!live && show === "active" ? <><b className="strong">Nothing is wrong.</b> No case is set aside, no send has failed, no agent is suspended, reading is up to date and every target is met.</> : "No incident matches."}</Empty></Glass>}
      <Glass><details><summary>How the severity is decided</summary><dl className="kv">{Object.entries(d.severity_rules).map(([s, rule]: any) => <Fragment key={s}><dt><Severity s={s} /></dt><dd>{rule}</dd></Fragment>)}</dl></details></Glass>
    </div>
  );
}

function Remedy({ i, x, onClose, done }: { i: any; x: any; onClose: () => void; done: () => void }) {
  const [target, setTarget] = useState<string>(x.targets.length === 1 ? x.targets[0].id : "");
  return (
    <Ask title={x.label} go="Do it" icon="play" reason={x.needs_reason ? true : "optional"} keep={`remedy:${i.id}:${x.name}`} onClose={onClose}
      send={async (reason) => { const r = await post(`/incidents/${i.id}/remedy/${x.name}`, { reason, target: target || null }); done(); const waits = r.done.some((y: any) => y.result?.state === "waiting");
        return r.failed.length ? { text: `${num(r.done.length)} done, ${num(r.failed.length)} refused: ${r.failed[0].error}`, tone: "critical" } : waits ? "Asked for. A second admin has to approve it, under Changes." : r.status === "resolved" ? "Done. The incident is resolved." : "Done. The problem is still there: the timeline says why."; }}>
      <Banner tone={x.needs_reason ? "warning" : "info"}>{x.confirm}</Banner>
      {x.targets.length > 1 ? <Field label="For"><select className="select" value={target} onChange={(e) => setTarget(e.target.value)}><option value="">All {x.targets.length} in this incident</option>{x.targets.map((t: any) => <option key={t.id} value={t.id}>{t.label}</option>)}</select></Field> : x.targets.length === 1 ? <p className="small faint">For {x.targets[0].label}</p> : null}
    </Ask>);
}
function Take({ i, mode, onClose, done }: { i: any; mode: "ack" | "assign" | "note"; onClose: () => void; done: () => void }) {
  const me = useMe(), [owner, setOwner] = useState(mode === "assign" ? "" : me.email), [note, setNote] = useState(""), T = { ack: "Take this incident", assign: "Give it to somebody else", note: "Add a note" }[mode];
  return (
    <Ask title={T} go={mode === "ack" ? "Take it" : mode === "assign" ? "Hand over" : "Add"} reason={false} keep={`take:${i.id}:${mode}`} ready={mode === "note" ? note.trim().length >= 3 : !!owner.trim()} onClose={onClose}
      send={async () => { await post(`/incidents/${i.id}/${mode === "note" ? "note" : "ack"}`, mode === "note" ? { note } : { owner: owner.trim() || null, note }); done(); return mode === "note" ? "Added to the timeline." : mode === "ack" ? "It is yours." : `${person(owner)} has it now.`; }}>
      {mode === "ack" && <p>It says that a named person has this. It resolves nothing: the incident resolves when its cause is gone.</p>}
      {mode !== "note" && <Field label="Who has it"><input className="input" value={owner} onChange={(e) => setOwner(e.target.value)} placeholder="name@company.com" /></Field>}
      <Field label="Note" hint={mode === "note" ? undefined : "Not required"}><textarea className="textarea" rows={3} value={note} maxLength={4000} onChange={(e) => setNote(e.target.value)} placeholder="What you know so far. Do not paste anybody's question: the note stays in the activity log." /></Field>
    </Ask>);
}

const TONE = (e: any) => (e.source === "alert" || /dead|failed|interrupted|stop_switch\.on|suspended|skipped/.test(e.action) ? "var(--critical)" : /requeued|handed_off|reinstated|stop_switch\.off|retried/.test(e.action) ? "var(--good)" : e.source === "person" ? "var(--accent)" : "var(--s-neutral)");
export function IncidentDetail() {
  const { id } = useParams(), me = useMe(), r = useApi(`/incidents/${id}`, [], true), i = r.data, [remedy, setRemedy] = useState<any>(null), [take, setTake] = useState<"ack" | "assign" | "note" | null>(null);
  if (!i) return <div className="page"><PageHead title="Incident" actions={<Button icon="back" to="/incidents">All incidents</Button>} />{pending(r, 4)}</div>;
  const admin = can(me, "admin"), a = i.affected; let last = "";
  return (
    <div className="page">
      <PageHead title={i.title} name="Incident" under={<><Severity s={i.severity} /><Status s={i.status} /><Chip>{kindOf(i)}</Chip></>} actions={<><Button icon="back" kind="ghost" to="/incidents">All incidents</Button>{admin && <><Button icon="info" onClick={() => setTake("note")}>Add a note</Button>{i.status === "open" ? <Button kind="primary" icon="check" onClick={() => setTake("ack")}>Take it</Button> : i.status === "acknowledged" ? <Button icon="user" onClick={() => setTake("assign")}>Hand over</Button> : null}</>}</>}>{cap(i.severity)}: {i.severity_reason}.</PageHead>
      {i.status === "resolved" && <Banner tone="good"><b>Resolved.</b> The problem is gone{i.resolved_at ? <> since {clock(i.resolved_at)}</> : ""}. It opens again by itself if it comes back.</Banner>}
      {i.notes.map((n: string) => <Banner key={n} tone="warning">{n}</Banner>)}
      <div className="grid cols-21">
        <div className="grid">
          <Glass label="Cause"><Head title="The likely cause" /><p>{i.cause}</p></Glass>
          <Glass label="What to do"><Head title="What to do">Each button does something Arbiter can already do, with its own check of your role, under your name.</Head>
            {i.remedies.length ? <ul className="list">{i.remedies.map((x: any) => { const why = !x.available ? x.why_not || "There is nothing to do" : !x.allowed ? `Needs the role ${x.roles.map((y: string) => says("role", y)).join(" or ")}` : ""; return <li key={x.name} className="row between top wrap" style={{ padding: "12px 0" }}><div className="grow"><b className="strong">{x.label}</b><p className="small muted">{x.confirm}</p>{why && <p className="small faint">{cap(why)}</p>}</div><Button kind={why ? "" : "primary"} icon="play" disabled={!!why} onClick={() => setRemedy(x)}>Do it</Button></li>; })}</ul> : <p className="muted">Nothing here can be done with one press. Follow the steps.</p>}
            <h3 style={{ margin: "18px 0 8px" }}>Step by step: {i.runbook.section}</h3><ol className="steps">{i.runbook.steps.map((s: string) => <li key={s}>{s}</li>)}</ol></Glass>
          <Glass label="Timeline"><Head title="Timeline" aside={i.timeline_total > i.timeline.length ? `The latest ${i.timeline.length} of ${num(i.timeline_total)}` : count(i.timeline.length, "event")}>Oldest first.</Head>
            {i.timeline.length ? <ol className="timeline">{i.timeline.map((e: any, n: number) => { const on = day(e.time), first = on !== last; last = on; return <li key={(e.ref || n) + e.action} className="tl" style={{ "--c": TONE(e) } as any}>{first && <h3 style={{ margin: "4px 0 6px" }}>{on}</h3>}<div className="a"><Coded>{e.text}</Coded></div><div className="t">{clock(e.time).split(", ").pop()}, {agent(e.actor || "arbiter")}</div></li>; })}</ol> : <Empty>No event is on record. It was found from the state of things.</Empty>}</Glass>
        </div>
        <div className="grid">
          <Glass label="Facts"><Head title="Facts" /><dl className="kv"><dt>With</dt><dd>{i.owner ? <span title={i.owner}>{person(i.owner)}</span> : <span className="faint">Nobody</span>}</dd>{i.acknowledged_at && <><dt>Taken</dt><dd><When iso={i.acknowledged_at} /></dd></>}<dt>First seen</dt><dd>{clock(i.first_seen)}</dd><dt>{i.status === "resolved" ? "Lasted" : "For"}</dt><dd>{between(i.opened_at, i.status === "resolved" ? i.resolved_at || i.last_seen : null)}</dd><dt>Last seen</dt><dd>{i.active ? "Now" : clock(i.last_seen)}</dd><dt>Signals</dt><dd>{num(i.signals)}{i.unseen_alerts ? `, ${count(i.unseen_alerts, "alert")} not seen` : ""}</dd></dl></Glass>
          <Glass label="Touches" className="stack"><Head title="What it touches" />
            {!a.case_count && !a.fix_count && !a.agents.length && <p className="muted small">Arbiter as a whole, not one case or fix.</p>}
            {a.agents.length > 0 && <p>{a.agents.map((g: string, n: number) => <Fragment key={g}>{n ? ", " : ""}<Link className="link" to="/friday">{agent(g)}</Link></Fragment>)}</p>}
            {a.fix_count > 0 && <section><h3>{count(a.fix_count, "fix", "fixes")}</h3><ul className="list">{a.fixes.slice(0, 12).map((f: any) => <li key={f.fix_id} className="row between top"><Link className="link" to={`/desk/${f.fix_id}`}><Coded>{f.title || shortId(f.fix_id)}</Coded></Link><StateChip kind="fix_state" state={f.state} /></li>)}</ul>{a.fix_count > 12 && <p className="small faint">and {num(a.fix_count - 12)} more</p>}</section>}
            {a.case_count > 0 && <section><h3>{count(a.case_count, "case")}</h3><p className="row wrap">{a.cases.slice(0, 40).map((c: string) => <Link key={c} className="link mono small" to={`/cases/${c}`}>{shortId(c)}</Link>)}{a.case_count > 40 && <span className="small faint">and {num(a.case_count - 40)} more</span>}</p></section>}</Glass>
        </div>
      </div>
      {remedy && <Remedy i={i} x={remedy} onClose={() => setRemedy(null)} done={() => { r.reload(); me.refresh?.(); }} />}
      {take && <Take i={i} mode={take} onClose={() => setTake(null)} done={r.reload} />}
    </div>
  );
}
