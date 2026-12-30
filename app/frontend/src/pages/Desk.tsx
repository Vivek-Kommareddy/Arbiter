import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, clock, FIX_LABEL, pct, useApi, when, words } from "../api";
import { can, useMe } from "../App";
import { Banner, Button, Chip, Empty, Glass, Loading, Modal, Problem, ReasonBox, Segmented, Stat, StateChip, useToast, VerdictChip } from "../ui";
import { AutoChecks, PageHead, Proof } from "./common";

function DecideModal({ fix, decision, onClose, done }: { fix: any; decision: "approved" | "rejected" | "rollback" | "resend"; onClose: () => void; done: () => void }) {
  return decision === "resend" ? <ResendModal fix={fix} onClose={onClose} done={done} /> : <ReasonModal fix={fix} decision={decision} onClose={onClose} done={done} />;
}

// A send that failed, or stopped half-way, is sent again only by a person who has looked at the target first.
function ResendModal({ fix, onClose, done }: { fix: any; onClose: () => void; done: () => void }) {
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const interrupted = fix.handoff_ref === "interrupted";
  const send = async () => {
    setBusy(true);
    try {
      const r = await api(`/fixes/${fix.fix_id}/retry-handoff`, { method: "POST" });
      toast(r.state === "failed" ? "It failed again. Check the connector." : r.state === "approved" ? "Queued. A worker sends it at its next run, within 15 minutes." : "Sent.", r.state === "failed" ? "critical" : undefined);
      done();
    } catch (e: any) { toast(e.message, "critical"); } finally { setBusy(false); }
  };
  return (
    <Modal title="Send this fix again" onClose={onClose} footer={<><Button kind="ghost" onClick={onClose}>Cancel</Button><Button kind="primary" icon="check" disabled={busy} onClick={send}>Send again</Button></>}>
      <p>{interrupted
        ? "This fix was being sent when its worker stopped, so the target may already have it. Check the target first. Sending again could create a second ticket or message."
        : "Arbiter tried to send this fix three times and the connector failed each time. Fix the connector, then send it again."}</p>
      <div className="faint" style={{ marginTop: 10, fontSize: 12.5 }}>{fix.title} → {fix.target}</div>
    </Modal>
  );
}

function ReasonModal({ fix, decision, onClose, done }: { fix: any; decision: "approved" | "rejected" | "rollback"; onClose: () => void; done: () => void }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const title = decision === "approved" ? "Approve this fix" : decision === "rejected" ? "Reject this fix" : "Roll this fix back";
  const send = async () => {
    setBusy(true);
    try {
      let undone = true;
      if (decision === "rollback") undone = (await api(`/fixes/${fix.fix_id}/rollback`, { method: "POST", body: { reason } })).undone_at_target !== false;
      else await api(`/fixes/${fix.fix_id}/decide`, { method: "POST", body: { decision, reason } });
      toast(decision === "approved" ? "Approved. Your name and reason are on the record." : decision === "rejected" ? "Rejected and recorded." : undone ? "Rolled back. The case is back with a reviewer." : "Recorded, and the case is back with a reviewer. Arbiter could not undo this at the target: undo it there by hand.", undone ? undefined : "critical");
      done();
    } catch (e: any) { toast(e.message, "critical"); } finally { setBusy(false); }
  };
  return (
    <Modal title={title} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button>
      <Button kind={decision === "approved" ? "good" : "danger"} icon={decision === "approved" ? "check" : decision === "rejected" ? "x" : "undo"} disabled={busy || reason.trim().length < 10} onClick={send}>{decision === "approved" ? "Approve" : decision === "rejected" ? "Reject" : "Roll back"}</Button></>}>
      <div><div style={{ fontWeight: 580 }}>{fix.title}</div><div className="faint" style={{ fontSize: 12 }}>{FIX_LABEL[fix.type] || words(fix.type)} → {fix.target}</div></div>
      {decision === "approved" && <Banner>Approving hands the draft to its owner's review queue. Arbiter never edits Genie One, the ontology or a table directly.</Banner>}
      <ReasonBox value={reason} onChange={setReason} />
    </Modal>
  );
}

function FixCard({ f, onDecide, canDecide }: { f: any; onDecide: (d: any) => void; canDecide: boolean }) {
  const [open, setOpen] = useState(false);
  const go = useNavigate();
  const met = (f.auto_checks || []).filter((c: any) => c.ok).length;
  return (
    <Glass lift>
      <div className="row between wrap">
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ fontWeight: 600, fontSize: 15 }}>{f.title}</div>
          <div className="faint" style={{ fontSize: 12, marginTop: 2 }}>{FIX_LABEL[f.type] || words(f.type)} → {f.target} · drafted {when(f.created_at)}</div>
        </div>
        <div className="row wrap"><VerdictChip verdict={f.verdict?.verdict} sub={f.verdict?.sub_cause} /><Chip tone={f.mode === "auto" ? "accent" : ""} icon={f.mode === "auto" ? "auto" : "user"}>{f.mode} approval</Chip><StateChip state={f.state} /></div>
      </div>
      {f.case && <button className="item" style={{ marginTop: 12 }} onClick={() => go(`/cases/${f.case_id}`)}>
        <span className="q">{f.case.question}</span>
        <span className="meta"><span>priority <b className="num" style={{ color: "var(--ink)" }}>{f.case.priority?.toFixed(1)}</b></span><span>·</span><span>reach {f.case.reach}</span><span>·</span><span>impact {f.case.impact}</span><span>·</span><span>{f.case.domain}</span><span>·</span><span>verdict confidence {pct(f.verdict?.confidence)}</span>{f.verdict?.reviewer && <Chip tone="good" icon="check">verdict {words(f.verdict.review_outcome)}</Chip>}</span>
      </button>}
      <div className="grid cols-2" style={{ marginTop: 14 }}>
        <div><h3 style={{ marginBottom: 8 }}>Proof by rerun</h3><Proof proof={f.proof} /></div>
        <div><h3 style={{ marginBottom: 8 }}>Auto-mode conditions · {met} of {(f.auto_checks || []).length} met</h3><AutoChecks checks={f.auto_checks} /></div>
      </div>
      {open && <div className="draft" style={{ marginTop: 14 }}>{f.draft}</div>}
      {f.approver && <dl className="kv" style={{ marginTop: 14 }}><dt>Decided by</dt><dd>{f.approver} · {clock(f.decided_at)}</dd><dt>Reason</dt><dd>{f.reason}</dd>{f.handoff_ref && <><dt>Handed off</dt><dd className="mono">{f.handoff_ref}</dd></>}
        {f.watch_result && <><dt>Watch</dt><dd>{f.watch_result.helped === false ? "did not help; reopened" : f.watch_result.helped ? "confirmed in real use" : "watching"}</dd></>}</dl>}
      <div className="row between wrap" style={{ marginTop: 14 }}>
        <Button size="sm" kind="ghost" onClick={() => setOpen(!open)}>{open ? "Hide the draft" : "Read the draft"}</Button>
        {canDecide && f.state === "awaiting_approval" && <div className="row"><Button kind="danger" icon="x" onClick={() => onDecide({ fix: f, decision: "rejected" })}>Reject</Button><Button kind="good" icon="check" onClick={() => onDecide({ fix: f, decision: "approved" })}>Approve with a reason</Button></div>}
        {canDecide && f.state === "failed" && <Button size="sm" icon="undo" onClick={() => onDecide({ fix: f, decision: "resend" })}>Send again</Button>}
        {canDecide && ["handed_off", "watching", "confirmed"].includes(f.state) && f.policy?.undoable && <Button size="sm" icon="undo" onClick={() => onDecide({ fix: f, decision: "rollback" })}>Roll back</Button>}
      </div>
    </Glass>
  );
}

export function Desk() {
  const me = useMe();
  const { data, error, reload } = useApi("/desk");
  const [tab, setTab] = useState("waiting");
  const [type, setType] = useState("");
  const [modal, setModal] = useState<any>(null);
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading rows={4} />;
  const all: any[] = data[tab] || [];
  const types = Array.from(new Set(all.map((f) => f.type)));
  const list = all.filter((f) => !type || f.type === type);
  return (
    <div className="page">
      <PageHead title="Approval desk">Nothing leaves Arbiter without a decision. In manual mode a named person approves with a written reason. In auto mode the same five conditions are checked and logged the same way.</PageHead>
      {data.halted && <Banner tone="critical" icon="stop"><b>Halted.</b> The stop switch or safe mode is on, so approved fixes are held and nothing is handed off.</Banner>}
      {!data.outbound && <Banner icon="lock"><b>Outbound actions are switched off.</b> You can approve fixes now; they wait under “Held” and are handed off when an admin switches outbound on.</Banner>}
      <div className="grid cols-4">
        <Stat label="Waiting for a decision" value={data.counts.waiting} color="var(--warning)" icon="desk" />
        <Stat label="Approved, held" value={data.counts.held} sub={data.outbound ? "being handed off" : "until outbound is on"} color="var(--s1)" icon="lock" />
        <Stat label="Approved by a person" value={data.counts.manual} color="var(--s3)" icon="user" />
        <Stat label="Passed in auto mode" value={data.counts.auto_passed} sub={data.auto_mode ? "auto mode is on" : "auto mode is off"} color="var(--accent-2)" icon="auto" />
      </div>
      <div className="row wrap">
        <Segmented label="Queue" value={tab} onChange={(t) => { setTab(t); setType(""); }} options={[{ value: "waiting", label: `Waiting (${data.waiting.length})` }, { value: "held", label: `Held (${data.held.length})` }, { value: "decided", label: `Decided (${data.decided.length})` }]} />
        <select className="select" style={{ width: 240 }} value={type} onChange={(e) => setType(e.target.value)} aria-label="Fix type"><option value="">Every fix type</option>{types.map((t) => <option key={t} value={t}>{FIX_LABEL[t] || words(t)}</option>)}</select>
        {!can(me, "approver") && <Chip icon="lock">You can read the desk; only approvers decide.</Chip>}
      </div>
      {list.length ? <div className="grid">{list.map((f) => <FixCard key={f.fix_id} f={f} onDecide={setModal} canDecide={can(me, "approver")} />)}</div> : <Empty>{tab === "waiting" ? "Nothing is waiting for a decision." : tab === "held" ? "Nothing is held." : "No decisions yet."}</Empty>}
      {modal && <DecideModal {...modal} onClose={() => setModal(null)} done={() => { setModal(null); reload(); }} />}
    </div>
  );
}
