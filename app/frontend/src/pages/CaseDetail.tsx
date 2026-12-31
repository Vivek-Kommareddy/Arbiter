import { Investigation } from "./Agents";
import { EvidenceDossier } from "./Evidence";
import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, clock, FIX_LABEL, pct, useApi, VERDICTS, VERDICT_ORDER, words } from "../api";
import { can, useMe } from "../App";
import { RangeBar } from "../charts";
import { Banner, Button, Chip, Empty, Glass, Loading, Meter, Modal, Pips, Problem, ReasonBox, Segmented, StateChip, useToast, VerdictChip } from "../ui";
import { AutoChecks, Lifecycle, PageHead, Proof, TRIGGER } from "./common";

const SUBS = ["wrong_source", "wrong_metric_definition", "wrong_time_window", "wrong_agent", "missing_knowledge", "should_have_asked", "access_gap", "tool_error"];
const AGENT_COLOR: Record<string, string> = { intake: "var(--s-neutral)", rules: "var(--accent-2)", approvals: "var(--warning)" };
const SIGNALS: [string, string][] = [["rephrase", "rephrased"], ["cancel", "cancelled"], ["abandon", "abandoned"], ["clarifying_question", "asked to clarify"], ["stated_expectation", "stated an expectation"], ["share", "shared"], ["schedule", "scheduled"], ["artifact", "saved as an artifact"], ["notification", "notification"]];

function ReviewModal({ c, verdict, onClose, done }: { c: any; verdict: any; onClose: () => void; done: () => void }) {
  const [outcome, setOutcome] = useState("confirmed");
  const [reason, setReason] = useState("");
  const [to, setTo] = useState("data_wrong");
  const [sub, setSub] = useState(SUBS[0]);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const send = async () => {
    setBusy(true);
    try {
      await api(`/cases/${c.case_id}/review`, { method: "POST", body: { outcome, reason, verdict: outcome === "overturned" ? to : null, sub_cause: outcome === "overturned" && to === "ai_wrong" ? sub : null } });
      toast(outcome === "confirmed" ? "Verdict confirmed." : outcome === "overturned" ? "Verdict overturned and recorded." : "Case closed with no action.");
      done();
    } catch (e: any) { toast(e.message, "critical"); } finally { setBusy(false); }
  };
  return (
    <Modal title="Review this verdict" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button kind="primary" icon="check" disabled={busy || reason.trim().length < 10} onClick={send}>Record review</Button></>}>
      <div className="row"><span className="muted">Current verdict</span><VerdictChip verdict={verdict.verdict} sub={verdict.sub_cause} /></div>
      <Segmented label="Outcome" value={outcome} onChange={setOutcome} options={[{ value: "confirmed", label: "Confirm" }, { value: "overturned", label: "Overturn" }, { value: "closed_no_action", label: "Close, no action" }]} />
      {outcome === "overturned" && (
        <div className="grid cols-2">
          <div className="field"><label>The right verdict</label><select className="select" value={to} onChange={(e) => setTo(e.target.value)}>{VERDICT_ORDER.filter((v) => v !== verdict.verdict).map((v) => <option key={v} value={v}>{VERDICTS[v].label}</option>)}</select></div>
          {to === "ai_wrong" && <div className="field"><label>Sub-cause</label><select className="select" value={sub} onChange={(e) => setSub(e.target.value)}>{SUBS.map((s) => <option key={s} value={s}>{words(s)}</option>)}</select></div>}
        </div>
      )}
      {outcome === "overturned" && <Banner tone="warning">Overturning a verdict returns any auto-approved fix type on this case to manual approval.</Banner>}
      <ReasonBox value={reason} onChange={setReason} />
    </Modal>
  );
}

export function CaseDetail() {
  const { id } = useParams();
  const go = useNavigate();
  const me = useMe();
  const { data, error, reload } = useApi(`/cases/${id}`);
  const [review, setReview] = useState(false);
  const [tab, setTab] = useState("dossier");
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading rows={4} />;
  const c = data.case, verdict = data.verdicts.find((v: any) => !v.superseded) || data.verdicts[0], r = data.restricted, first = data.turns[0];
  const color = c.cause ? VERDICTS[c.cause]?.color : "var(--s-neutral)";
  return (
    <div className="page">
      <PageHead title={c.question || "Case"} actions={<><Button icon="back" onClick={() => go(-1)}>Back</Button>
        {can(me, "reviewer") && verdict && !["close", "learn"].includes(c.state) && <Button kind="primary" icon="check" onClick={() => setReview(true)}>Review verdict</Button>}</>}>
        <span className="row wrap" style={{ marginTop: 4 }}><VerdictChip verdict={c.cause} sub={c.sub_cause} /><Chip>{TRIGGER[c.trigger] || words(c.trigger)}</Chip><Chip>{c.domain || "no domain"}</Chip>
          <Chip>owner {words(c.owner) || "unassigned"}</Chip>{c.planted && <Chip tone="accent">planted test</Chip>}{c.reopened ? <Chip tone="serious" icon="undo">reopened {c.reopened}×</Chip> : null}<span className="mono faint">{c.case_id}</span></span>
      </PageHead>

      <Glass><Lifecycle state={c.state} /></Glass>

      <div className="grid cols-4">
        <Glass className="stat" style={{ "--c": color } as any}><div className="label">Cause</div><div><div style={{ fontSize: 19, fontWeight: 600 }}>{c.cause ? VERDICTS[c.cause].label : "Not decided yet"}</div><div className="sub">{c.sub_cause ? words(c.sub_cause) : verdict ? `rule: ${words(verdict.rule)}` : "under investigation"}</div></div></Glass>
        <Glass className="stat"><div className="label">Reach</div><div><div className="value num">{c.reach}</div><div className="sub">related questions that also fail · {c.members} report{c.members === 1 ? "" : "s"} joined</div></div></Glass>
        <Glass className="stat"><div className="label">Impact</div><div><div className="row"><div className="value num">{c.impact}</div><Pips value={c.impact} /></div><div className="sub">how far the answer travelled (shared, scheduled, saved)</div></div></Glass>
        <Glass className="stat"><div className="label">Priority</div><div><div className="value num">{c.priority?.toFixed(1)}</div><div className="sub">cause × reach × impact</div></div></Glass>
      </div>

      <div className="grid cols-21">
        <div className="grid">
          <Glass>
            <div className="row between" style={{ marginBottom: 12 }}><h2>The case file</h2>
              <Segmented label="Evidence view" value={tab} onChange={setTab} options={[{ value: "dossier", label: "Evidence" }, { value: "evidence", label: "The answer" }, { value: "findings", label: `Findings (${data.findings.length})` }, { value: "turns", label: `Reports (${data.turns.length})` }, ...(me.roles.length ? [{ value: "investigation", label: "Investigation" }] : [])]} /></div>
            {tab === "investigation" && <Investigation caseId={c.case_id} />}
            {tab === "dossier" && <EvidenceDossier ev={data.evidence} statement={r?.sql} />}
            {tab === "evidence" && (
              <div className="stack" style={{ gap: 12 }}>
                {r ? <Banner><b>Restricted evidence.</b> Shown with your reviewer rights; this view is written to the activity log.</Banner> : <Banner icon="lock">You are seeing the redacted record. The original question, answer and SQL are for reviewers only.</Banner>}
                <dl className="kv">
                  <dt>Question</dt><dd>{(r || first)?.question}</dd>
                  <dt>Answer</dt><dd>{(r || first)?.answer || <span className="faint">no answer recorded</span>}</dd>
                  {r?.error && <><dt>Error</dt><dd style={{ color: "var(--critical-ink)" }}>{r.error}</dd></>}
                  <dt>Agent</dt><dd className="mono">{(r || first)?.agent || "–"}</dd>
                  <dt>Cited assets</dt><dd className="row wrap">{((r || first)?.cited_assets || []).map((a: string) => <Chip key={a} icon="db"><span className="mono">{a}</span></Chip>)}{!((r || first)?.cited_assets || []).length && <span className="faint">none</span>}</dd>
                  {r?.tools?.length ? <><dt>Tools called</dt><dd className="row wrap">{r.tools.map((t: any, i: number) => <Chip key={i}>{t.name}</Chip>)}</dd></> : null}
                  <dt>Asked</dt><dd>{clock((r || first)?.time)} · {first?.channel} · team {words(first?.team)}</dd>
                </dl>
                {r?.sql && <div><h3 style={{ marginBottom: 6 }}>SQL Genie One ran</h3><pre className="draft mono" style={{ margin: 0 }}>{r.sql}</pre></div>}
              </div>
            )}
            {tab === "findings" && (data.findings.length ? (
              <div style={{ overflowX: "auto" }}><table className="t"><thead><tr><th>Agent</th><th>Claim</th><th>Detail</th><th style={{ width: 130 }}>Confidence</th></tr></thead><tbody>
                {data.findings.map((f: any) => (
                  <tr key={f.finding_id}><td style={{ textTransform: "capitalize", fontWeight: 540 }}>{f.agent}</td><td><Chip>{words(f.claim)}</Chip></td>
                    <td className="mono faint" style={{ fontSize: 11.5, maxWidth: 340, overflowWrap: "anywhere" }}>{Object.entries(f.value || {}).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : typeof v === "object" ? JSON.stringify(v) : v}`).join(" · ") || "–"}</td>
                    <td><div className="row"><Meter value={f.confidence} /><span className="num faint" style={{ fontSize: 12 }}>{pct(f.confidence)}</span></div></td></tr>
                ))}</tbody></table>
                <p className="faint" style={{ fontSize: 12, marginTop: 10 }}>Agents write typed claims from a closed list, never free text. The verdict is decided from these rows by fixed rules.</p></div>
            ) : <Empty>No findings yet. The agents have not run on this case.</Empty>)}
            {tab === "turns" && <div className="list">{data.turns.map((t: any) => (
              <div key={t.turn_id} className="item" style={{ cursor: "default" }}>
                <div className="row between"><span className="q">{t.question}</span><span className="faint" style={{ fontSize: 12, flexShrink: 0 }}>{clock(t.time)}</span></div>
                <div className="muted" style={{ fontSize: 13 }}>{t.answer || "no answer"}</div>
                <div className="meta">
                  {t.signals?.thumb && <Chip tone={t.signals.thumb === "down" ? "critical" : "good"} icon={t.signals.thumb === "down" ? "thumbDown" : "check"}>thumbs {t.signals.thumb}</Chip>}
                  {SIGNALS.filter(([k]) => t.signals?.[k]).map(([k, l]) => <Chip key={k}>{l}</Chip>)}
                  <span>team {words(t.team)}</span><span>·</span><span>{t.channel}</span>
                  {t.score && <span className="row" style={{ gap: 8, marginLeft: "auto", minWidth: 190 }}>satisfaction {pct(t.score.satisfaction)}<span style={{ width: 80 }}><RangeBar value={t.score.satisfaction} low={t.score.low} high={t.score.high} /></span></span>}
                </div>
              </div>))}</div>}
          </Glass>

          <Glass>
            <h2 style={{ marginBottom: 12 }}>Fixes</h2>
            {data.fixes.length ? <div className="stack" style={{ gap: 14 }}>{data.fixes.map((f: any) => (
              <div key={f.fix_id} className="glass flat pad" style={{ padding: 16 }}>
                <div className="row between wrap" style={{ marginBottom: 8 }}><div><div style={{ fontWeight: 580 }}>{f.title}</div><div className="faint" style={{ fontSize: 12 }}>{FIX_LABEL[f.type] || words(f.type)} → {f.target}</div></div>
                  <div className="row">{f.mode && <Chip tone={f.mode === "auto" ? "accent" : ""} icon={f.mode === "auto" ? "auto" : "user"}>{f.mode}</Chip>}<StateChip state={f.state} /></div></div>
                <div className="draft">{f.draft}</div>
                <div className="grid cols-2" style={{ marginTop: 12 }}><div><h3 style={{ marginBottom: 8 }}>Proof by rerun</h3><Proof proof={f.proof} /></div>
                  <div><h3 style={{ marginBottom: 8 }}>{f.approver ? "Decision" : "Auto-mode conditions"}</h3>
                    {!f.approver && !(f.auto_checks || []).length && <div className="faint" style={{ fontSize: 12.5 }}>Checked when the fix is submitted for approval.</div>}
                    {f.approver ? <dl className="kv"><dt>By</dt><dd>{f.approver}</dd><dt>When</dt><dd>{clock(f.decided_at)}</dd><dt>Reason</dt><dd>{f.reason}</dd>{f.handoff_ref && <><dt>Handed off</dt><dd className="mono">{f.handoff_ref}</dd></>}</dl> : <AutoChecks checks={f.auto_checks} />}</div></div>
                {f.state === "awaiting_approval" && <div className="row" style={{ marginTop: 12, justifyContent: "flex-end" }}><Button size="sm" icon="desk" onClick={() => go("/desk")}>Decide on the approval desk</Button></div>}
              </div>))}</div> : <Empty>No fix has been drafted yet.</Empty>}
          </Glass>
        </div>

        <div className="grid" style={{ alignContent: "start" }}>
          <Glass>
            <h2 style={{ marginBottom: 10 }}>Verdict</h2>
            {verdict ? (
              <div className="stack" style={{ gap: 12 }}>
                <VerdictChip verdict={verdict.verdict} sub={verdict.sub_cause} />
                <div><div className="row between faint" style={{ fontSize: 12, marginBottom: 5 }}><span>Confidence</span><span className="num">{pct(verdict.confidence)}</span></div><Meter value={verdict.confidence} color={color} /></div>
                <dl className="kv"><dt>Decided by</dt><dd>rule <span className="mono">{verdict.rule}</span></dd><dt>Rules version</dt><dd className="mono">{verdict.rules_version}</dd>
                  <dt>Supported by</dt><dd className="row wrap">{(verdict.support?.for || []).map((s: string) => <Chip key={s} tone="good">{words(s)}</Chip>)}</dd>
                  {(verdict.support?.against || []).length ? <><dt>Against</dt><dd className="row wrap">{verdict.support.against.map((s: string) => <Chip key={s} tone="serious">{words(s)}</Chip>)}</dd></> : null}
                  {(verdict.precedents || []).length ? <><dt>Precedents</dt><dd className="mono">{verdict.precedents.join(", ")}</dd></> : null}</dl>
                {verdict.reviewer ? <Banner tone={verdict.review_outcome === "overturned" ? "warning" : "info"} icon={verdict.review_outcome === "overturned" ? "undo" : "check"}><b>{words(verdict.review_outcome)}</b> by {verdict.reviewer}. {verdict.review_reason}</Banner>
                  : <div className="faint" style={{ fontSize: 12.5 }}>Not yet reviewed by a person. The verdict was reached by fixed rules, not by a model.</div>}
                {data.verdicts.length > 1 && <div className="faint" style={{ fontSize: 12 }}>{data.verdicts.length - 1} earlier verdict{data.verdicts.length > 2 ? "s" : ""} superseded.</div>}
              </div>
            ) : <Empty>No verdict yet.</Empty>}
          </Glass>
          {data.recalls.length > 0 && <Glass><h2 style={{ marginBottom: 10 }}>Recalls</h2><div className="stack">{data.recalls.map((x: any) => <div key={x.recall_id} className="row between"><span>Tier {x.impact_tier} answer</span><StateChip state={x.state} /></div>)}</div></Glass>}
          <Glass>
            <h2 style={{ marginBottom: 12 }}>Activity</h2>
            <div className="timeline">{data.timeline.map((t: any) => (
              <div key={t.activity_id} className="tl" style={{ "--c": AGENT_COLOR[t.actor] } as any}>
                <div className="a">{words(t.action.replace(/\./g, " · "))}</div>
                <div className="t">{t.actor} · {clock(t.time)}{t.cost ? ` · ${+t.cost.toFixed(2)} units` : ""}</div>
              </div>))}</div>
          </Glass>
        </div>
      </div>
      {review && verdict && <ReviewModal c={c} verdict={verdict} onClose={() => setReview(false)} done={() => { setReview(false); reload(); }} />}
    </div>
  );
}
