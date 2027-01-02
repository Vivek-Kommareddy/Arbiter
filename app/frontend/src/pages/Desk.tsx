import { ReactNode, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError, post, useApi } from "../api";
import { can, useMe } from "../App";
import { count, dec, due, num, pct, person } from "../format";
import { Coded, Ask, Banner, Button, Chip, Empty, Field, FixState, Glass, Head, Loading, pageOf, Pager, pending, Segmented, usePast, useToast, VerdictChip, When, dialogClosed } from "../ui";
import { cause, say, says, words } from "../words";
import { AutoChecks, Claims, Decision, PageHead, Proof, Watch } from "./common";

type Verb = "approved" | "rejected" | "sent_back" | "rollback" | "undone" | "resend" | "at_target" | "assign";
const LISTS = [["waiting", "Waiting"], ["check_at_target", "Check at the target"], ["held", "Approved, held"], ["decided", "Decided"]] as const;
const DROPS = ["type", "verdict", "cause", "proof"] as const;
const DROP_NAME: Record<string, string> = { type: "Every kind of fix", verdict: "Every verdict", cause: "Every cause", proof: "Any proof" };
const typed = (kind: string, code: string) => (kind === "type" ? say("fix_type", code) : kind === "cause" ? cause(code) : say(kind, code));

/* What tells a person something about their own answer. Once it is with them it cannot be taken back. */
const TELLS: Record<string, string> = { reply: "the person who gave the feedback", follow_up: "the person who gave the feedback", explanation: "the person who gave the feedback", recall_notice: "the person who used the answer" };
/* A time as the browser's own field takes it: local, to the minute. */
const local = (iso?: string | null) => { const d = iso ? new Date(iso) : null; return d && !Number.isNaN(d.getTime()) ? new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 16) : ""; };

/* ---------- one decision ---------- */
export function Act({ verb, f: given, after, opened, reasons, onClose, done, refused }: { verb: Verb; f: any; after?: string; opened?: string[]; reasons?: string[]; onClose: () => void; done: (decided: boolean) => void; refused: () => void }) {
  const [f] = useState(given);      // the text this person has read: another one that arrives meanwhile is never decided on under this dialog
  const [back, setBack] = useState(""), [found, setFound] = useState<"" | "yes" | "no">(""), [who, setWho] = useState(f.assignee || ""), had = f.assignee ? local(f.due_at) : "", [at, setAt] = useState(had);
  const name = <div><b className="strong"><Coded>{f.title}</Coded></b><p className="small faint">{say("fix_type", f.type)}{f.target ? <> for <span className="mono">{f.target}</span></> : null}</p></div>;
  const decide = (decision: string, text: string) => async (reason: string) => {
    try { await post(`/fixes/${f.fix_id}/decide`, { decision, reason, digest: f.digest, opened: opened || [], ...(back ? { sent_back: back } : {}) }); }
    catch (e: any) {
      const now = e.status === 409 ? await api(`/desk/items/${f.fix_id}`).then((x) => x.item, () => null) : null;
      throw now && now.state !== "awaiting_approval" ? new ApiError(`Somebody decided first. It is now: ${says("fix_state", now.state)}${now.decided_by ? `, by ${person(now.decided_by)}` : ""}. Your decision was not recorded.`, 409) : e;
    }
    done(true); return text;
  };
  const shared = { keep: `${verb}:${f.fix_id}`, onClose, refused };
  if (verb === "approved") return (
    <Ask {...shared} title="Approve this fix" go="Approve" kind="good" send={decide("approved", "Approved. Your name and your reason are on the record.")}>
      {name}<Banner>{after || (TELLS[f.type] ? `If you approve, it goes to ${TELLS[f.type]}.` : `If you approve, it goes to: ${f.target || "its owner"}.`)} {TELLS[f.type] ? "Once it is sent it cannot be taken back." : "Arbiter never edits Genie One, a definition or a table itself."}</Banner>
      {f.unmet?.length > 0 && <Banner tone="warning"><b>Not everything it says is true now.</b> It stays here until it is: {f.unmet.join(" ")}</Banner>}
    </Ask>);
  if (verb === "rejected") return <Ask {...shared} title="Reject this fix" go="Reject" kind="danger" icon="x" send={decide("rejected", "Rejected. The reason is on the record.")}>{name}</Ask>;
  if (verb === "sent_back") return (
    <Ask {...shared} title="Send it back" go="Send back" icon="undo" ready={!!back} send={decide("sent_back", "Sent back. A reviewer looks at the case again.")} placeholder="What a better draft would say or do.">
      {name}
      <fieldset className="choices"><legend>What is wrong with it</legend>{(reasons || []).map((r) => <label key={r}><input type="radio" name="back" checked={back === r} onChange={() => setBack(r)} /><span>{say("sent_back", r)}</span></label>)}</fieldset>
      <p className="small faint">The case goes to a reviewer. Once the verdict is confirmed or corrected, a new draft is made.</p>
    </Ask>);
  if (verb === "rollback") return (
    <Ask {...shared} title="Take this fix back" go="Take it back" kind="danger" icon="undo" send={async (reason) => { const r = await post(`/fixes/${f.fix_id}/rollback`, { reason }); done(false); return r.undone_at_target === false ? { text: `Recorded, and the case is with a reviewer. ${r.undo?.undone_at_target === false ? "Arbiter could not undo it at the target: do that by hand, then say so here." : "Nobody knows whether that reached the target: look there, then say so here."}`, tone: "critical" } : "Taken back. The case is with a reviewer again."; }}>{name}</Ask>);
  if (verb === "undone") return (
    <Ask {...shared} title="I undid it by hand" go="Record it" icon="check" send={async (reason) => { await post(`/fixes/${f.fix_id}/undone-by-hand`, { reason }); done(false); return "Recorded under your name. The alert about it is settled."; }} placeholder="What you undid, and where.">
      {name}<p>Say this only when the change is gone at {f.target ? <span className="mono">{f.target}</span> : "its target"}. Arbiter cannot look there: what you write is the only record of it.</p></Ask>);
  if (verb === "resend") return (
    <Ask {...shared} title="Send this fix again" go="Send again" reason={false} icon="arrow" send={async () => { const r = await post(`/fixes/${f.fix_id}/retry-handoff`); done(false); return r.state === "failed" ? { text: "It failed again. Check the connection to the target.", tone: "critical" } : r.state === "approved" ? "In the queue. It is sent within 15 minutes." : "Sent."; }}>
      {name}<p>Arbiter tried to send it and the target was not there. Repair the connection first, then send it again.</p></Ask>);
  if (verb === "at_target") return (
    <Ask {...shared} title="Is it at the target?" go="Record what you found" ready={!!found} send={async (reason) => { await post(`/fixes/${f.fix_id}/at-target`, { found: found === "yes", reason }); done(false); return found === "yes" ? "Recorded as sent. Its watch has started." : "Recorded. It is sent again."; }} placeholder="Where you looked, and what you saw there.">
      {name}<p>The send ended without an answer, so the target may or may not have it. Look there first: sending twice could make a second ticket or message.</p>
      <fieldset className="choices"><legend>What you found at {f.target ? <span className="mono">{f.target}</span> : "the target"}</legend>
        <label><input type="radio" name="found" checked={found === "yes"} onChange={() => setFound("yes")} /><span>It is there. Finish it as sent.</span></label>
        <label><input type="radio" name="found" checked={found === "no"} onChange={() => setFound("no")} /><span>It is not there. Send it again.</span></label></fieldset></Ask>);
  return (
    <Ask {...shared} title="Who should decide on this" go={who.trim() ? "Assign" : "Take the assignment away"} reason={false} icon="user" ready={!!who.trim() || !!f.assignee}
      send={async () => { await post("/assignments", { item_type: "fix", item_id: f.fix_id, assignee: who.trim() || null, due_at: !at ? null : at === had ? f.due_at : new Date(at).toISOString() }); done(false); return who.trim() ? `Assigned to ${person(who.trim())}.` : "Nobody is assigned now."; }}>
      {name}
      <Field label="Address" hint="Empty takes the assignment away"><input className="input" type="email" value={who} onChange={(e) => setWho(e.target.value)} placeholder="name@company.com" autoComplete="off" /></Field>
      <Field label="Due" hint="Empty: the desk's own due time holds"><input className="input" type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} /></Field>
      <p className="small faint">An assignment puts the fix on somebody's list. It gives nobody the right to approve.</p>
    </Ask>);
}

/* ---------- several alike ---------- */
function Together({ items, decision, onClose, done }: { items: any[]; decision: "approved" | "rejected"; onClose: () => void; done: (refused: Record<string, string>) => void }) {
  const yes = decision === "approved", n = items.length;
  return (
    <Ask title={`${yes ? "Approve" : "Reject"} ${count(n, "fix", "fixes")} together`} go={`${yes ? "Approve" : "Reject"} ${n}`} kind={yes ? "good" : "danger"} icon={yes ? "check" : "x"} keep={`group:${items[0].group}:${decision}`} onClose={onClose}
      send={async (reason) => {
        const r = await post("/desk/decide-group", { items: items.map((f) => ({ fix_id: f.fix_id, digest: f.digest })), decision, reason });
        done(Object.fromEntries(r.results.filter((x: any) => !x.ok).map((x: any) => [x.fix_id, x.detail])));
        return r.refused ? { text: `${num(r.decided)} decided, ${num(r.refused)} refused. The list says why.`, tone: "critical" } : `${count(r.decided, "fix", "fixes")} ${yes ? "approved" : "rejected"}.`;
      }}>
      <p>They are the same kind of fix for the same table, verdict and cause, with the same proof. Each gets its own checks and its own record under your name, so one can be refused while the others pass.</p>
      <ul className="stack tight">{items.map((f) => <li key={f.fix_id} className="small"><Coded>{f.title}</Coded><span className="faint">: {f.question || "question removed"}</span></li>)}</ul>
    </Ask>
  );
}

/* ---------- the open fix ---------- */
const BLOCK: Record<string, string> = { source: "Table", metric: "Metric", window: "Period", filter: "Filter" };
type Way = { step: (by: 1 | -1) => void; back: boolean; on: boolean; known: boolean };
function Item({ id, lists, go, way, changed, within }: { id: string; lists: any; go: (id: string | null) => void; way: Way; changed: () => void; within: string }) {
  const me = useMe(), r = useApi(`/desk/items/${id}?${within}`), d = r.data?.item?.fix_id === id ? r.data : null;
  const [verb, setVerb] = useState<Verb | null>(null), top = useRef<HTMLHeadingElement>(null), opened = useRef<Set<string>>(new Set()), pane = useRef<HTMLDivElement>(null);
  useEffect(() => { opened.current = new Set(); setVerb(null); }, [id]);
  useEffect(() => { if (d) { document.title = `${d.item.title} · Approval desk · Arbiter`; top.current?.focus({ preventScroll: false }); } }, [d?.item?.fix_id]);      // eslint-disable-line react-hooks/exhaustive-deps
  const wait = d?.item.state === "awaiting_approval", may = !!d?.may_decide, decides = can(me, "approver", "admin"), sent = ["handed_off", "watching", "confirmed"].includes(d?.item.state);
  const undoable = d?.item.policy?.undoable;        // whether a sent fix can be taken back is a setting of its kind
  /* The fix before and after it in the list as it is filtered and ordered. Opened from elsewhere, it may stand on another
     page than the one on the screen: then the server says which two stand beside it in that same list. */
  const before = way.known ? way.back : !!d?.before_id, next = way.known ? way.on : !!d?.next_id;
  const step = (by: 1 | -1) => { if (way.known) way.step(by); else if (d) { const to = by > 0 ? d.next_id : d.before_id; if (to) go(to); } };
  /* The keys work while the focus is in this pane or in the list, never while somebody types and never over a dialog. */
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (!d || e.repeat || performance.now() - dialogClosed.at < 1000 || e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]") || !t.closest?.(".desk") || /^(TEXTAREA|SELECT)$/.test(t.tagName) || (t.tagName === "INPUT" && (t as HTMLInputElement).type !== "checkbox")) return;
      const by = { j: next && 1, k: before && -1 }[e.key] as 1 | -1 | undefined | false, act = { a: "approved", r: "rejected", s: "sent_back" }[e.key] as Verb | undefined;
      if (by) { e.preventDefault(); step(by); } else if (act && may && wait) { e.preventDefault(); setVerb(act); }
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  });
  if (!d) return <div className="desk-item">{r.status === 404 ? <Glass><Empty icon="search"><b className="strong">This fix is not on your desk.</b><br />It is gone, or it belongs to a small group whose outcome is not shown. <button type="button" className="link" onClick={() => go(null)}>Back to the list</button></Empty></Glass> : pending({ ...r, data: null }, 4)}</div>;
  const f = d.item, saw = (what: string) => (e: any) => { if (e.currentTarget.open) opened.current.add(what); };
  const done = (decided: boolean) => { changed(); if (decided && next) step(1); else r.reload(); };
  const patch = f.patch ? Object.entries(f.patch).filter(([, v]) => v != null && typeof v !== "object") : [];
  return (
    <div className="desk-item" ref={pane} key={id}>
      <Glass label="The fix">
        <div className="row between wrap" style={{ marginBottom: 10 }}>
          <div className="row"><Button size="sm" icon="back" kind="ghost" onClick={() => go(null)} title="Close and show the list" /><Button size="sm" kind="ghost" disabled={!before} onClick={() => step(-1)} keys="k">Previous</Button><Button size="sm" kind="ghost" disabled={!next} onClick={() => step(1)} keys="j">Next</Button>{d.place?.at ? <span className="small faint num">{num(d.place.at)} of {num(d.place.of)}</span> : <span className="small faint">Not in this list</span>}</div>
          <div className="row wrap"><FixState f={f} />{wait && f.due_at && <Chip tone={f.overdue ? "critical" : ""} icon="clock">{cap(due(f.due_at))}</Chip>}</div>
        </div>
        {f.taken_back && f.taken_back.live !== false && <div style={{ marginBottom: 12 }}><Banner tone="critical">{f.taken_back.sentence}</Banner></div>}
        <h2 className="big-title" ref={top} tabIndex={-1}><Coded>{f.title}</Coded></h2>
        <div className="row wrap" style={{ marginTop: 10 }}><VerdictChip verdict={f.verdict} sub={f.sub_cause || f.cause} /><Chip>{say("fix_type", f.type)}</Chip>{f.confidence != null && <Chip title="How sure the rules are of the verdict">Confidence {pct(f.confidence)}</Chip>}</div>
        <dl className="kv" style={{ marginTop: 14 }}>
          <dt>Question</dt><dd>{f.question || "Removed when its time was up"}</dd>
          <dt>Goes to</dt><dd className="mono">{f.target || "Not named"}</dd>
          {f.assets?.length > 0 && <><dt>{f.assets.length === 1 ? "Table" : "Tables"}</dt><dd className="mono">{f.assets.join(", ")}</dd></>}
          <dt>Assigned to</dt><dd>{f.assignee ? <><span title={f.assignee}>{person(f.assignee)}</span>{f.assigned_for ? `, for ${person(f.assigned_for)}` : ""}</> : "Nobody"}{can(me, "approver", "admin", "reviewer") && ["awaiting_approval", "check_at_target", "drafted"].includes(f.state) && <> <button type="button" className="link" onClick={() => setVerb("assign")}>{f.assignee ? "Change" : "Assign"}</button></>}</dd>
        </dl>
      </Glass>
      <Glass label="The draft">
        <Head title="The draft" aside={<span>Drafted <When iso={f.created_at} /></span>}>What the target would receive, word for word.</Head>
        {f.patch_sentence && <div className="well" style={{ marginBottom: 12 }}><span className="lab">What it changes</span><p className="strong"><Coded>{f.patch_sentence}</Coded></p>{patch.length > 0 && <details onToggle={saw("patch")} style={{ marginTop: 6 }}><summary>The change, field by field</summary><dl className="kv">{patch.map(([k, v]) => <div key={k} style={{ display: "contents" }}><dt>{BLOCK[k] || cap(words(k))}</dt><dd className="mono">{String(v)}</dd></div>)}</dl></details>}</div>}
        <div className={`draft ${/sql|metric|route|certified/.test(f.type) ? "mono" : ""}`}>{f.draft || "There is no text in this draft."}</div>
        {d.conflicts?.length > 0 && <div style={{ marginTop: 12 }}><Banner tone="warning"><b>It touches something certified already.</b><ul className="stack tight">{d.conflicts.map((c: any, i: number) => <li key={i}><Coded>{c.sentence}</Coded></li>)}</ul></Banner></div>}
      </Glass>
      {d.claims?.length > 0 && <Glass label="What it says"><Head title="Is what it says true?" aside={d.unmet?.length ? <Chip tone="critical" icon="x">{count(d.unmet.length, "sentence")} not true now</Chip> : <Chip tone="good" icon="check">Nothing untrue found</Chip>}>Checked against the store just now. A text with an untrue sentence does not leave.</Head><Claims claims={d.claims} /></Glass>}
      <Glass label="Proof">
        <Head title="Does it work?">The failing questions, asked again with and without the fix, and the benchmark beside them.</Head>
        <Proof proof={d.proof} />
        {f.auto_checks?.length > 0 && <details onToggle={saw("proof")} style={{ marginTop: 14 }}><summary>The conditions for auto mode</summary><AutoChecks checks={f.auto_checks} /></details>}
      </Glass>
      {(d.blast_radius || d.watch) && <div className="grid cols-2">
        {d.blast_radius && <Glass label="Reach"><Head title="What else it touches" /><p><Coded>{d.blast_radius.sentence}</Coded></p><dl className="sums" style={{ marginTop: 12 }}><div><dt>Questions that read it</dt><dd className="num">{num(d.blast_radius.questions)}</dd></div><div><dt>Could change</dt><dd className="num">{num(d.blast_radius.at_risk)}</dd></div><div><dt>In the benchmark</dt><dd className="num">{num(d.blast_radius.covered)}</dd></div></dl></Glass>}
        {d.watch && <Glass label="In real use"><Head title="In real use" /><Watch watch={d.watch} /></Glass>}
      </div>}
      <Glass label="Around it">
        <Head title="The case behind it" aside={<Link className="link" to={`/cases/${f.case_id}`} onClick={() => opened.current.add("evidence")}>Open the case and its evidence</Link>} />
        <Decision f={{ ...f, approver: f.approver || f.decided_by }} />
        {d.siblings?.length > 0 ? <ul className="list">{d.siblings.slice(0, 5).map((s: any) => <li key={s.fix_id} className="row between wrap"><Link className="link" to={`/desk/${s.fix_id}`}><Coded>{s.title}</Coded></Link><span className="row wrap"><span className="small faint">{say("fix_type", s.type)}</span><FixState f={s} /></span></li>)}{d.siblings.length > 5 && <li className="small faint" style={{ padding: "9px 0" }}>and {num(d.siblings.length - 5)} more on the case page</li>}</ul> : <p className="small faint">No other fix belongs to this case.</p>}
      </Glass>
      <div className="glass e3 decide" role="group" aria-label="Decide">
        <div className="grow small">
          {wait ? <>{d.unmet?.length > 0 && <p className="bad"><b>It would not leave yet.</b> {d.unmet.join(" ")}</p>}<p className="muted">{may ? d.after : d.why_not || "You cannot decide on this fix."}</p></>
            : <p className="muted">{f.state === "check_at_target" ? "The send ended without an answer. Look at the target, then say what you found." : f.taken_back ? <>{f.taken_back.live === false ? f.taken_back.sentence : "Look at the target first. Say so here once the change is gone from there."}{f.taken_back.by ? <> Recorded by {person(f.taken_back.by)}, <When iso={f.taken_back.at} />.</> : null}</> : d.why_not || d.after || "Nothing is left to decide here."}{decides && sent && undoable === false ? " This kind of fix cannot be taken back once it is sent." : ""}</p>}
        </div>
        {wait && may && <><Button kind="danger" icon="x" onClick={() => setVerb("rejected")} keys="r">Reject</Button><Button icon="undo" onClick={() => setVerb("sent_back")} keys="s">Send back</Button><Button kind="good" icon="check" onClick={() => setVerb("approved")} keys="a">Approve</Button></>}
        {decides && f.state === "check_at_target" && <Button kind="primary" icon="search" onClick={() => setVerb("at_target")}>Say what you found</Button>}
        {decides && f.state === "reverted" && f.taken_back && f.taken_back.live !== false && <Button kind="primary" icon="check" onClick={() => setVerb("undone")}>I undid it by hand</Button>}
        {decides && f.state === "failed" && <Button icon="arrow" onClick={() => setVerb("resend")}>Send again</Button>}
        {decides && sent && undoable === true && <Button icon="undo" onClick={() => setVerb("rollback")}>Take it back</Button>}
      </div>
      {verb && <Act verb={verb} f={{ ...f, unmet: d.unmet }} after={d.after} opened={[...opened.current]} reasons={lists?.sent_back_reasons} onClose={() => setVerb(null)} done={done} refused={() => { changed(); r.reload(); }} />}
    </div>
  );
}
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/* ---------- nothing open: what waits, and who stands in for whom ---------- */
function Delegations() {
  const r = useApi("/delegations"), me = useMe(), toast = useToast();
  const [open, setOpen] = useState(false), [who, setWho] = useState(""), [role, setRole] = useState("approver"), [until, setUntil] = useState(""), [from, setFrom] = useState("");
  if (!r.data) return r.error ? <p className="small faint">{r.error}</p> : null;
  const end = async (id: string) => { try { await post(`/delegations/${id}/end`); toast("Ended. New work stays with its own person."); r.reload(); } catch (e: any) { toast(e.message, "critical"); } };
  const list = (r.data.delegations || []).filter((x: any) => x.state !== "ended");
  return (
    <Glass label="Standing in">
      <Head title="Who stands in for whom" aside={<Button size="sm" icon="people" onClick={() => setOpen(true)}>Hand over my work</Button>}>While somebody is away, their assigned work goes to a colleague's list. It gives nobody a right: a colleague who is not an approver still cannot approve, and every approval carries the name of who gave it.</Head>
      {list.length ? <ul className="list">{list.map((x: any) => <li key={x.delegation_id} className="row between wrap"><span className="grow">{person(x.delegate)} for {person(x.person)}, as {says("role", x.role)} <span className="small faint">until <When iso={x.ends_at} exact /></span></span>{x.now ? <Chip tone="good" icon="check">Now</Chip> : <Chip>Not now</Chip>}{(x.yours || can(me, "admin")) && <Button size="sm" kind="ghost" onClick={() => end(x.delegation_id)}>End it</Button>}</li>)}</ul> : <p className="small faint">Nobody stands in for anybody now.</p>}
      {open && <Ask title="Hand over my work" go="Hand over" icon="people" reason={false} keep="delegate" ready={/.+@.+/.test(who) && !!until} onClose={() => setOpen(false)}
        send={async () => { await post("/delegations", { delegate: who.trim(), role, starts_at: from ? new Date(from).toISOString() : null, ends_at: new Date(until).toISOString() }); r.reload(); setWho(""); return `Your work goes to ${person(who.trim())} until then.`; }}>
        <Field label="Colleague's address"><input className="input" type="email" value={who} onChange={(e) => setWho(e.target.value)} autoComplete="off" placeholder="name@company.com" /></Field>
        <Field label="Which work"><select className="select" value={role} onChange={(e) => setRole(e.target.value)}>{["approver", "reviewer"].map((x) => <option key={x} value={x}>What I do as {says("role", x)}</option>)}</select></Field>
        <div className="grid cols-2"><Field label="From" hint="Empty: now"><input className="input" type="datetime-local" value={from} onChange={(e) => setFrom(e.target.value)} /></Field><Field label="Until" hint="At most 60 days"><input className="input" type="datetime-local" value={until} onChange={(e) => setUntil(e.target.value)} required /></Field></div>
        <Banner>This moves work to another list and gives no right. A colleague who is not an approver still cannot approve.</Banner>
      </Ask>}
    </Glass>
  );
}

function Resting({ d, go, set }: { d: any; go: (id: string) => void; set: (k: string, v: string) => void }) {
  const c = d.counts, me = useMe(), first = d.items[0];
  return (
    <div className="desk-item">
      <Glass label="What waits">
        <Head title={c.waiting ? `${count(c.waiting, "fix", "fixes")} waiting for a decision` : "Nothing waits for a decision"} aside={first && <Button kind="primary" icon="arrow" onClick={() => go(first.fix_id)}>Open the first</Button>}>Decide within {d.decide_hours} hours of the draft. Nothing leaves Arbiter without a decision and a written reason.</Head>
        <dl className="sums">
          <div><dt>Late</dt><dd><span className={`num ${c.overdue ? "bad" : ""}`}>{num(c.overdue)}</span>{c.overdue ? <> <button type="button" className="link small" onClick={() => set("overdue", "true")}>Show them</button></> : null}</dd></div>
          <div><dt>On your list</dt><dd><span className="num">{num(c.mine)}</span>{c.mine ? <> <button type="button" className="link small" onClick={() => set("assignee", "me")}>Show them</button></> : null}</dd></div>
          <div><dt>Approved by a person</dt><dd className="num">{num(c.approved_by_person)}</dd></div>
          <div><dt>Approved in auto mode</dt><dd className="num">{num(c.approved_auto)} <span className="small faint">auto mode is {d.auto_mode ? "on" : "off"}</span></dd></div>
          <div><dt>Rejected</dt><dd className="num">{num(c.rejected)}</dd></div>
          <div><dt>Sent back</dt><dd className="num">{num(c.sent_back)}</dd></div>
        </dl>
        <p className="small faint" style={{ marginTop: 16 }}>By keyboard, with the list or an open fix in focus: <kbd>j</kbd> next, <kbd>k</kbd> previous{can(me, "approver", "admin") ? <>, <kbd>a</kbd> approve, <kbd>s</kbd> send back, <kbd>r</kbd> reject</> : null}.</p>
      </Glass>
      {can(me, "admin", "approver", "reviewer") && <Delegations />}
    </div>
  );
}

/** Where the open fix stands in the list on the screen, with its filters and its order, and the way to the ones beside it.
    A decided fix leaves the list, and others leave it meanwhile: so its place is kept, and at each step the list is read
    again before anything is opened. What moved up into the place of a fix that is gone is the next one. */
const SIZE = 25;
function useWay(id: string | undefined, d: any, at: ((page: number) => string) | null, go: (id: string, page: number) => void, reload: () => void): Way {
  const toast = useToast(), kept = useRef<{ id: string; query: string; n: number } | null>(null), moving = useRef(false), open = useRef(id), query = at ? at(1) : kept.current?.query;
  open.current = id;
  useEffect(() => () => { open.current = undefined; }, []);
  const first = d ? (d.page - 1) * SIZE : 0, here = at && d && id ? d.items.findIndex((x: any) => x.fix_id === id) : -1;
  if (here >= 0) kept.current = { id: id!, query: query!, n: first + here };
  const stood = kept.current, place = stood && stood.id === id && stood.query === query ? stood.n : null, total = d?.total ?? 0;
  const gone = !!at && place != null && here < 0 && place >= first && place < first + SIZE;
  const step = async (by: 1 | -1) => {
    if (place == null || !at || moving.current) return;
    moving.current = true;
    try {
      const read = async (n: number) => ({ page: n, ...(await api(at(n))) }), page = Math.floor(place / SIZE) + 1;
      let got = await read(page), i = got.items.findIndex((x: any) => x.fix_id === id);
      for (const near of [page - 1, page + 1]) if (i < 0 && near >= 1 && near <= got.pages) { const other = await read(near), j = other.items.findIndex((x: any) => x.fix_id === id); if (j >= 0) { got = other; i = j; } }
      const to = i >= 0 ? (got.page - 1) * SIZE + i + by : by > 0 ? place : place - 1, on = Math.floor(to / SIZE) + 1;
      if (open.current !== id) return;      // somebody has gone elsewhere meanwhile
      const target = to >= 0 && to < got.total ? (on === got.page ? got : await read(on)).items[to % SIZE] : null;
      if (open.current !== id) return;
      if (target) { kept.current = { id: target.fix_id, query: at(1), n: to }; go(target.fix_id, on); }
      else toast(by > 0 ? "That was the last one in this list." : "That was the first one in this list.", "info");
      if (!target || on === d.page) reload();      // the list on the screen may be older than what was just read
    } catch (e: any) { toast(e.message, "critical"); }
    finally { moving.current = false; }
  };
  return { step, known: place != null || !at, back: place != null && place > 0, on: place != null && (gone ? place < total : place < total - 1) };
}

export function Desk() {
  const me = useMe(), { id } = useParams(), [q, setQ] = useSearchParams(), nav = useNavigate();
  const list = q.get("list") || "waiting", may = can(me, "approver", "admin");
  const page = pageOf(q), at = (n: number) => { const p = new URLSearchParams(q); p.set("list", list); p.set("page", String(n)); p.set("page_size", String(SIZE)); return `/desk/items?${p}`; };
  const path = at(page), r = useApi(path), d = r.data;
  const [picked, setPicked] = useState<Record<string, any>>({}), [together, setTogether] = useState<"approved" | "rejected" | null>(null), [refused, setRefused] = useState<Record<string, string>>({});
  const chosen = Object.values(picked), group = chosen[0]?.group;
  const go = (to: string | null, on = page) => { const n = new URLSearchParams(q); on > 1 ? n.set("page", String(on)) : n.delete("page"); nav({ pathname: to ? `/desk/${to}` : "/desk", search: n.toString() }); };
  const set = (k: string, v: string, replace = false) => { const n = new URLSearchParams(q); v ? n.set(k, v) : n.delete(k); if (k !== "page") n.delete("page"); if (k === "list") ["type", "verdict", "cause", "proof", "overdue"].forEach((x) => n.delete(x)); setPicked({}); setQ(n, { replace }); };
  const changed = () => { setPicked({}); r.reload(); me.refresh?.(); };
  const past = usePast(d, (n) => set("page", n > 1 ? String(n) : "", true));
  const way = useWay(id, d, r.from === path ? at : null, (to, on) => go(to, on), r.reload);
  const wrap = (children: ReactNode) => <div className="page"><PageHead title="Approval desk" under={d && <>{d.halted && <Chip tone="warning" icon="lock" title="Approved fixes wait under Approved, held">Nothing is sent: {d.halted}</Chip>}{!may && <Chip icon="lock">You can read the desk. Approvers decide.</Chip>}{d.some_withheld && <Chip icon="hidden" title="Fixes of cases that too few people asked about">Some are withheld: small groups</Chip>}</>}>Drafted fixes, one at a time: what each would change, whether it works, and what happens next.</PageHead>{children}</div>;
  if (!d) return wrap(pending(r, 4));
  const within = new URLSearchParams([["list", list], ...[...q].filter(([k]) => k !== "list" && k !== "page")]).toString();
  const filtered = [...DROPS, "assignee", "overdue", "asset"].some((k) => q.get(k)), alike = group ? d.items.filter((x: any) => x.group === group) : [];
  return wrap(
    <div className={`desk ${id ? "one" : "resting"}`}>
      <Glass pad={false} className="desk-list" label="Fixes">
        <div className="stack" style={{ padding: "14px 14px 12px" }}>
          <Segmented label="Which fixes" value={list} onChange={(v) => { set("list", v === "waiting" ? "" : v); if (id) nav(`/desk${v === "waiting" ? "" : `?list=${v}`}`); }} options={LISTS.filter(([v]) => v !== "check_at_target" || d.counts.check_at_target || list === v).map(([v, l]) => ({ value: v, label: `${l} ${num(d.counts[v])}` }))} />
          <details open={filtered || undefined}><summary>Filter and order</summary>
            <div className="stack">
              <div className="grid cols-2" style={{ gap: 8 }}>{DROPS.map((k) => <select key={k} className="select" aria-label={DROP_NAME[k]} value={q.get(k) || ""} onChange={(e) => set(k, e.target.value)}><option value="">{DROP_NAME[k]}</option>{(d.choices?.[k] || []).map((x: string) => <option key={x} value={x}>{typed(k, x)}</option>)}</select>)}
                <select className="select" aria-label="Assigned to" value={q.get("assignee") || ""} onChange={(e) => set("assignee", e.target.value)}><option value="">Assigned to anyone</option><option value="me">Assigned to me</option><option value="nobody">Assigned to nobody</option></select>
                <select className="select" aria-label="Order" value={q.get("order") || "priority"} onChange={(e) => set("order", e.target.value === "priority" ? "" : e.target.value)}><option value="priority">Highest priority first</option><option value="due">First due first</option></select></div>
              <div className="row between wrap"><label className="row"><input type="checkbox" checked={q.get("overdue") === "true"} onChange={(e) => set("overdue", e.target.checked ? "true" : "")} />Only what is late</label>{filtered && <button type="button" className="link small" onClick={() => setQ(list === "waiting" ? {} : { list })}>Clear the filters</button>}</div>
            </div></details>
          {chosen.length > 0 && <div className="well stack tight" role="status"><span className="small">{count(chosen.length, "fix", "fixes")} chosen. {alike.length > chosen.length ? <button type="button" className="link" onClick={() => setPicked(Object.fromEntries(alike.slice(0, 50).map((x: any) => [x.fix_id, x])))}>Choose the {alike.length} alike on this page</button> : "Only fixes that are alike can be decided together."}</span>
            <div className="row wrap"><Button size="sm" kind="good" icon="check" disabled={chosen.length < 2} onClick={() => setTogether("approved")}>Approve together</Button><Button size="sm" kind="danger" icon="x" disabled={chosen.length < 2} onClick={() => setTogether("rejected")}>Reject together</Button><Button size="sm" kind="ghost" onClick={() => setPicked({})}>Clear</Button></div></div>}
        </div>
        {d.items.length ? <ul className="list" aria-busy={r.loading}>{d.items.map((f: any) => {
          const alone = !f.group || f.group_size < 2;
          return (
            <li key={f.fix_id} className={`item ${f.fix_id === id ? "on" : ""}`}>
              {may && list === "waiting" ? <input type="checkbox" checked={!!picked[f.fix_id]} disabled={alone || (!!group && f.group !== group)} aria-label={`Choose: ${f.title}`} title={alone ? "This one is decided by itself" : `${f.group_size} are alike`} onChange={(e) => { const n = { ...picked }; e.target.checked ? (n[f.fix_id] = f) : delete n[f.fix_id]; setPicked(n); }} /> : <span />}
              <span className="body">
                <Link className="q" to={{ pathname: `/desk/${f.fix_id}`, search: q.toString() }} aria-current={f.fix_id === id ? "true" : undefined}><Coded>{f.title}</Coded></Link>
                <span className="small muted clip">{f.question || "The question was removed"}</span>
                <span className="meta"><span>{f.verdict ? says("verdict", f.verdict).replace(/^./, (c) => c.toUpperCase()) : "No verdict"}</span>{f.priority != null && <span>Priority <b className="num">{dec(f.priority)}</b></span>}{list === "waiting" && f.due_at && <span className={f.overdue ? "bad" : ""}>{cap(due(f.due_at))}</span>}{f.assignee && <span>{person(f.assignee)}</span>}{list === "decided" && <><FixState f={f} /><span><When iso={f.decided_at} /></span></>}{f.proof === "failed" && <span className="bad">Proof failed</span>}</span>
                {refused[f.fix_id] && <span className="small bad" role="alert">{refused[f.fix_id]}</span>}
              </span>
            </li>); })}</ul>
          : past ? <div className="pad"><Loading rows={2} /></div> : <Empty icon="desk">{filtered ? "Nothing matches these filters." : list === "waiting" ? "Nothing waits for a decision." : list === "held" ? "Nothing is held." : list === "check_at_target" ? "Every send had an answer." : "Nothing is decided yet."}</Empty>}
        <div style={{ padding: "12px 14px" }}><Pager page={d.page} pages={d.pages} total={d.total} size={d.page_size} onPage={(p) => set("page", p > 1 ? String(p) : "")} noun="fix" nouns="fixes" /></div>
      </Glass>
      {id ? <Item id={id} lists={d} go={go} way={way} within={within} changed={changed} /> : <Resting d={d} go={go} set={set} />}
      {together && chosen.length > 1 && <Together items={chosen} decision={together} onClose={() => setTogether(null)} done={(no) => { setRefused(no); changed(); if (id) r.reload(); }} />}
    </div>);
}
