import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { post, useApi } from "../api";
import { can, useMe } from "../App";
import { count, dec, num, pct, person } from "../format";
import { Ask, Banner, Button, Empty, Glass, Head, pending, Segmented, StateChip, When } from "../ui";
import { say, words } from "../words";
import { PageHead } from "./common";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
/** What a waiting change would do, one sentence for each part of it. */
export function sentences(r: any): string[] {
  const c = r.change || {}, out: string[] = [];
  for (const [k, v] of Object.entries(c.flags || {})) out.push(`${say("flag", k)} would be turned ${v ? "on" : "off"}.`);
  if (r.action === "approval_mode") {
    const what = `${r.subject ? say("fix_type", r.subject) : "This kind of fix"}`;
    if (c.mode) out.push(`${what}: ${c.mode === "auto" ? "approved by fixed conditions, without a person" : "approved by a person"}.`);
    if (c.min_confidence != null) out.push(`${what}: the least confidence for auto mode would be ${pct(c.min_confidence)}.`);
    if (c.unlocked != null) out.push(`${what}: ${c.unlocked ? "auto mode would be unlocked" : "auto mode would be locked"}.`);
  }
  if (r.action === "stop_release") out.push("The stop switch would be released. Intake, investigation and sending start again.");
  if (r.action === "erase") out.push("One person's records would be removed for good. The case keeps its outcome, without the person.");
  for (const [k, v] of Object.entries(c.dependencies || {})) out.push(`${say("flag", k)}: the compliance check would be ${v ? "cleared" : v === null ? "taken back" : "refused"}.`);
  for (const [k, v] of Object.entries(c.other_checks || {})) out.push(`${say("clearance", k)}: ${v ? "marked as done" : "taken back"}.`);
  if (r.action === "proposal") out.push(c.sentence || (c.kind === "threshold" || c.to != null ? `The bar below which a person reads the verdict would go from ${pct(c.from)} to ${pct(c.to)}.` : `${say("proposal", c.kind) || "A proposed change"} would take effect.`));
  if (!out.length) for (const [k, v] of Object.entries(c)) out.push(`${cap(words(k))}: ${typeof v === "number" ? dec(v, 2) : typeof v === "object" ? JSON.stringify(v) : String(v)}`);
  return out;
}

export function Changes() {
  const me = useMe(), [q, setQ] = useSearchParams(), view = (q.get("show") as "waiting" | "all") || "waiting";
  const r = useApi(view === "waiting" ? "/changes?state=waiting" : "/changes"), d = r.data, admin = can(me, "admin");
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
            <ul className="stack tight strong">{sentences(x).map((s, i) => <li key={i}>{s}</li>)}</ul>
            <blockquote className="well quote"><span className="lab">The reason given</span><p>{x.reason || "None was needed."}</p></blockquote>
            {x.decided_at && <p className="small faint" style={{ marginTop: 10 }}>{say("change_state", x.state)} by {x.decided_by ? person(x.decided_by) : "Arbiter"}, <When iso={x.decided_at} />{x.decision_reason ? `: ${x.decision_reason}` : ""}</p>}
            {x.state === "waiting" && <div className="row between wrap" style={{ marginTop: 14 }}>
              <span className="small faint">{x.yours ? "You asked for it, so another admin has to approve it." : admin ? "Your name goes on the record beside the one who asked." : "Only an admin decides on it."}</span>
              {admin && (x.yours ? <Button icon="undo" onClick={() => setPick({ x, decision: "rejected" })}>Withdraw it</Button> : <span className="row"><Button kind="danger" icon="x" onClick={() => setPick({ x, decision: "rejected" })}>Refuse</Button><Button kind="good" icon="check" onClick={() => setPick({ x, decision: "approved" })}>Approve</Button></span>)}</div>}
          </Glass>))}</div>}
      {d && d.requests.length > 0 && <p className="small faint">{count(d.requests.length, "change")} shown</p>}
      {pick && <Ask title={pick.decision === "approved" ? "Approve this change" : pick.x.yours ? "Withdraw your request" : "Refuse this change"} go={pick.decision === "approved" ? "Approve" : pick.x.yours ? "Withdraw" : "Refuse"} kind={pick.decision === "approved" ? "good" : "danger"} icon={pick.decision === "approved" ? "check" : "x"} keep={`change:${pick.x.request_id}:${pick.decision}`} onClose={() => setPick(null)}
        send={async (reason) => { const a = await post(`/changes/${pick.x.request_id}/decide`, { decision: pick.decision, reason }); done(); const s = a.request?.state; return s === "failed" ? { text: "Approved, but it could not be carried out. The change says why.", tone: "critical" } : pick.decision === "approved" ? "Approved. It is in effect." : "It will not happen."; }}>
        <ul className="stack tight strong">{sentences(pick.x).map((s, i) => <li key={i}>{s}</li>)}</ul>
        {pick.decision === "approved" && <p className="small faint">It takes effect at once. If what it would change has changed since, Arbiter refuses and it has to be asked for again.</p>}</Ask>}
    </div>
  );
}
