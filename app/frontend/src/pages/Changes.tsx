import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { post, useApi } from "../api";
import { can, useMe } from "../App";
import { count, dec, num, pct, person } from "../format";
import { Ask, Banner, Button, Empty, Glass, Head, pending, Segmented, StateChip, When } from "../ui";
import { say, words } from "../words";
import { PageHead } from "./common";
import { Shown, title } from "./Learning";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
/** What a waiting change would do, one sentence for each part of it. `p` is the proposal behind a change of what Arbiter learned:
    the request itself holds only its id. */
export function sentences(r: any, p?: any): string[] {
  const c = r.change || {}, out: string[] = [];
  for (const [k, v] of Object.entries(c.flags || {})) out.push(`${say("flag", k)} would be turned ${v ? "on" : "off"}.`);
  if (r.action === "approval_mode") {
    const what = `${r.subject ? say("fix_type", r.subject) : "This kind of fix"}`;
    if (c.mode) out.push(`${what}: ${c.mode === "auto" ? "approved by fixed conditions, without a person" : "approved by a person"}.`);
    if (c.min_confidence != null) out.push(`${what}: the least confidence for auto mode would be ${pct(c.min_confidence)}.`);
    if (c.unlocked != null) out.push(`${what}: ${c.unlocked ? "auto mode would be unlocked" : "auto mode would be locked"}.`);
  }
  if (r.action === "stop_release") out.push("The stop switch would be released. Cases are investigated again, and what is approved is sent if sending is on.");
  if (r.action === "erase") out.push(`One person's records would be removed for good${r.subject ? `. Arbiter knows this person only as ${r.subject}: ask who asked for it that it is the right one` : ""}. The case keeps its outcome, without the person.`);
  for (const [k, v] of Object.entries(c.dependencies || {})) out.push(`${say("flag", k)}: the compliance check would be ${v ? "cleared" : v === null ? "taken back" : "refused"}.`);
  for (const [k, v] of Object.entries(c.other_checks || {})) out.push(`${say("clearance", k)}: ${v ? "marked as done" : "taken back"}.`);
  if (r.action === "proposal") { if (!p) return ["What it would change cannot be shown now."]; out.push(`${title(p)}.`); if (p.sentence) out.push(p.sentence); }
  if (!out.length) for (const [k, v] of Object.entries(c)) out.push(`${cap(words(k))}: ${typeof v === "number" ? dec(v, 2) : typeof v === "object" ? JSON.stringify(v) : String(v)}`);
  return out;
}

export function Changes() {
  const me = useMe(), [q, setQ] = useSearchParams(), view = (q.get("show") as "waiting" | "all") || "waiting";
  const r = useApi(view === "waiting" ? "/changes?state=waiting" : "/changes"), d = r.data, admin = can(me, "admin");
  /* Nobody agrees to what they cannot read: a proposal is looked up, and without it there is nothing to approve. */
  const learned = useApi(d?.requests.some((x: any) => x.action === "proposal") ? "/learning" : null), of = (x: any) => (x.action === "proposal" ? learned.data?.proposals.find((p: any) => p.proposal_id === x.subject) : null), dark = (x: any) => x.action === "proposal" && !of(x);
  const [pick, setPick] = useState<{ x: any; decision: "approved" | "rejected" } | null>(null);
  const done = () => { r.reload(); me.refresh?.(); };
  return (
    <div className="page">
      <PageHead title="Changes" actions={<Segmented label="Which changes" value={view} onChange={(v) => setQ(v === "all" ? { show: "all" } : {})} options={[{ value: "waiting", label: `Waiting${d ? ` ${num(d.waiting)}` : ""}` }, { value: "all", label: "All" }]} />}>
        Anything that lets more leave Arbiter, or sends less to a person, takes two admins: one asks, another decides. Turning things off is always at once.</PageHead>
      {d && !d.two_person && <Banner tone="warning"><b>One admin is enough at the moment.</b> The rule that asks for a second one is switched off in the settings of this installation.</Banner>}
      {!d ? pending(r) : !d.requests.length ? <Glass><Empty icon="changes">{view === "waiting" ? "No change waits for a second admin." : "Nobody has asked for a change yet."}</Empty></Glass>
        : <div className="grid">{d.requests.map((x: any) => (
          <Glass key={x.request_id} label={say("change", x.action)}>
            <Head title={say("change", x.action)} aside={<StateChip kind="change_state" state={x.state} />}>Asked by {x.yours ? "you" : person(x.requested_by)}, <When iso={x.created_at} />{x.state === "waiting" && x.expires_at ? <>. Lapses <When iso={x.expires_at} /></> : null}</Head>
            <ul className="stack tight strong">{dark(x) && learned.loading ? <li className="faint" aria-busy="true">Reading the proposal…</li> : sentences(x, of(x)).map((s, i) => <li key={i}>{s}</li>)}</ul>
            {of(x) && <div className="stack" style={{ marginTop: 12 }}><Shown p={of(x)} /><p><Link className="link" to="/learning">The proposal on the learning page</Link></p></div>}
            {dark(x) && !learned.loading && <Banner tone="warning" live>{learned.error || "The proposal is not among those you may see."} It cannot be approved without it. <button type="button" className="link" onClick={learned.reload}>Try again</button></Banner>}
            <blockquote className="well quote"><span className="lab">The reason given</span><p>{x.reason || "None was needed."}</p></blockquote>
            {x.decided_at && <p className="small faint" style={{ marginTop: 10 }}>{say("change_state", x.state)} by {x.decided_by ? person(x.decided_by) : "Arbiter"}, <When iso={x.decided_at} />{x.decision_reason ? `: ${x.decision_reason}` : ""}</p>}
            {x.state === "waiting" && <div className="row between wrap" style={{ marginTop: 14 }}>
              <span className="small faint">{x.yours ? "You asked for it, so another admin has to approve it." : admin ? "Your name goes on the record beside the one who asked." : "Only an admin decides on it."}</span>
              {admin && (x.yours ? <Button icon="undo" onClick={() => setPick({ x, decision: "rejected" })}>Withdraw it</Button> : <span className="row"><Button kind="danger" icon="x" onClick={() => setPick({ x, decision: "rejected" })}>Refuse</Button><Button kind="good" icon="check" disabled={dark(x)} onClick={() => setPick({ x, decision: "approved" })}>Approve</Button></span>)}</div>}
          </Glass>))}</div>}
      {d && d.requests.length > 0 && <p className="small faint">{count(d.requests.length, "change")} shown</p>}
      {pick && <Ask title={pick.decision === "approved" ? "Approve this change" : pick.x.yours ? "Withdraw your request" : "Refuse this change"} go={pick.decision === "approved" ? "Approve" : pick.x.yours ? "Withdraw" : "Refuse"} kind={pick.decision === "approved" ? "good" : "danger"} icon={pick.decision === "approved" ? "check" : "x"} keep={`change:${pick.x.request_id}:${pick.decision}`} onClose={() => setPick(null)}
        send={async (reason) => { const a = await post(`/changes/${pick.x.request_id}/decide`, { decision: pick.decision, reason }); done(); const s = a.request?.state; return s === "failed" ? { text: "Approved, but it could not be carried out. The change says why.", tone: "critical" } : pick.decision === "approved" ? "Approved. It is in effect." : "It will not happen."; }} refused={done}>
        <ul className="stack tight strong">{sentences(pick.x, of(pick.x)).map((s, i) => <li key={i}>{s}</li>)}</ul>
        {pick.decision === "approved" && <p className="small faint">It takes effect at once. If what it would change has changed since, Arbiter refuses and it has to be asked for again.</p>}</Ask>}
    </div>
  );
}
