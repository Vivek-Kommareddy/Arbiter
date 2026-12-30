import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, useApi, words } from "../api";
import { can, useMe } from "../App";
import { HeatGrid } from "../charts";
import { Banner, Button, Chip, Empty, Glass, Loading, Modal, Problem, ReasonBox, StateChip, useToast } from "../ui";
import { PageHead } from "./common";

export function Beliefs() {
  const { data, error, reload } = useApi("/beliefs");
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  const cell = (t: string, p: string) => data.cells.find((c: any) => c.team === t && c.topic === p)?.count || 0;
  return (
    <div className="page">
      <PageHead title="Belief gaps">Sometimes the answer is right and the expectation is not. These are gaps in shared knowledge, shown by team and topic only.</PageHead>
      <Banner icon="lock">{data.note} Groups smaller than {data.floor} people are never shown{data.hidden_small_groups ? `; ${data.hidden_small_groups} group${data.hidden_small_groups === 1 ? " is" : "s are"} hidden for that reason` : ""}.</Banner>
      <Glass>
        <h2 style={{ marginBottom: 12 }}>Where expectations and certified answers differ</h2>
        {data.cells.length ? <HeatGrid rows={data.teams} cols={data.topics} cell={cell} rowLabel="Team" colLabel="Topic" /> : <Empty>No belief gap has been recorded.</Empty>}
        <p className="faint" style={{ fontSize: 12, marginTop: 10 }}>Darker means more cases. Every belief verdict is reviewed by a person before any explanation is sent.</p>
      </Glass>
    </div>
  );
}

function RulingModal({ item, onClose, done }: { item: any; onClose: () => void; done: () => void }) {
  const [decision, setDecision] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const send = async () => {
    setBusy(true);
    try { await api(`/contested/${item.case_id}/decide`, { method: "POST", body: { decision, reason } }); toast("Decision recorded. It binds later cases about this metric."); done(); }
    catch (e: any) { toast(e.message, "critical"); } finally { setBusy(false); }
  };
  return (
    <Modal title={`Settle the definition of ${words(item.metric)}`} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button kind="primary" icon="scale" disabled={busy || decision.trim().length < 10 || reason.trim().length < 10} onClick={send}>Record the decision</Button></>}>
      <div className="field"><label>The decision <span className="faint">(the definition that holds from now on)</span></label><textarea className="textarea" value={decision} onChange={(e) => setDecision(e.target.value)} placeholder="For example: campaign ROI is net revenue over spend, attributed on last touch." /></div>
      <ReasonBox value={reason} onChange={setReason} />
    </Modal>
  );
}

export function Contested() {
  const me = useMe();
  const go = useNavigate();
  const { data, error, reload } = useApi("/contested");
  const [open, setOpen] = useState<string | null>(null);
  const [ruling, setRuling] = useState<any>(null);
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  return (
    <div className="page">
      <PageHead title="Contested definitions">When teams rate the same answer differently, the AI is not wrong and neither is the data: the organization has two definitions. Arbiter does not pick one. It writes a brief and data governance decides.</PageHead>
      {data.items.length ? <div className="grid">{data.items.map((i: any) => (
        <Glass key={i.case_id}>
          <div className="row between wrap"><div><div style={{ fontWeight: 600, fontSize: 16 }}>{words(i.metric) || i.question}</div><div className="faint" style={{ fontSize: 12.5 }}>{i.question} · {i.ratings} ratings · {i.definitions} definitions in use</div></div>
            <div className="row">{i.decision ? <Chip tone="good" icon="check">decided</Chip> : <Chip tone="warning" icon="scale">awaiting governance</Chip>}<StateChip state={i.state} /></div></div>
          <div className="grid cols-2" style={{ marginTop: 14 }}>
            <div><h3 style={{ marginBottom: 8 }}>Teams that accept the answer</h3><div className="row wrap">{i.teams_accept.map((t: string) => <Chip key={t} tone="good">{words(t)}</Chip>)}{!i.teams_accept.length && <span className="faint">none shown</span>}</div></div>
            <div><h3 style={{ marginBottom: 8 }}>Teams that reject it</h3><div className="row wrap">{i.teams_reject.map((t: string) => <Chip key={t} tone="serious">{words(t)}</Chip>)}{!i.teams_reject.length && <span className="faint">none shown</span>}</div></div>
          </div>
          {i.decision && <div style={{ marginTop: 14 }}><Banner icon="scale"><b>Governance decision.</b> {typeof i.decision === "string" ? i.decision : i.decision.decision || i.decision.summary || JSON.stringify(i.decision)}</Banner></div>}
          {open === i.case_id && i.brief && <div className="draft" style={{ marginTop: 14 }}>{i.brief.draft}</div>}
          <div className="row between wrap" style={{ marginTop: 14 }}>
            <div className="row">{i.brief && <Button size="sm" kind="ghost" onClick={() => setOpen(open === i.case_id ? null : i.case_id)}>{open === i.case_id ? "Hide the brief" : "Read the decision brief"}</Button>}<Button size="sm" kind="ghost" icon="arrow" onClick={() => go(`/cases/${i.case_id}`)}>Open the case</Button></div>
            {can(me, "governance") && !i.decision && <Button kind="primary" icon="scale" onClick={() => setRuling(i)}>Record a decision</Button>}
          </div>
        </Glass>))}</div> : <Empty>No definition is contested.</Empty>}
      <p className="faint" style={{ fontSize: 12, paddingLeft: 4 }}>Teams with fewer than {data.floor} raters are not named.</p>
      {ruling && <RulingModal item={ruling} onClose={() => setRuling(null)} done={() => { setRuling(null); reload(); }} />}
    </div>
  );
}
