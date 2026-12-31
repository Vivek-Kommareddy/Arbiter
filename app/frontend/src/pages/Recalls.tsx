import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { clock, useApi, VERDICTS, words } from "../api";
import { Empty, Glass, Loading, Pager, Pips, Problem, Segmented, Stat, StateChip } from "../ui";
import { PageHead } from "./common";

export function Recalls() {
  const [page, setPage] = useState(1);
  const [state, setState] = useState("");
  const { data, error, reload } = useApi(`/recalls?page=${page}${state ? `&state=${state}` : ""}`);
  const go = useNavigate();
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  const n = (s: string) => data.counts[s] || 0;
  return (
    <div className="page">
      <PageHead title="Recall register">When a cause is confirmed, Arbiter finds every earlier answer that was wrong for the same reason. Answers that were shared or scheduled get a notice after the owner signs off; the rest are corrected quietly.</PageHead>
      <div className="grid cols-4">
        <Stat label="Awaiting sign-off" value={n("awaiting_signoff")} color="var(--warning)" icon="desk" />
        <Stat label="Notified" value={n("notified")} color="var(--s1)" icon="recall" />
        <Stat label="Acknowledged" value={n("acknowledged")} color="var(--good)" icon="check" />
        <Stat label="Corrected without notice" value={n("corrected")} sub="low-impact answers" color="var(--s-neutral)" icon="info" />
      </div>
      <Glass>
        <div className="row between" style={{ marginBottom: 12 }}>
          <Segmented label="State" value={state} onChange={(v) => { setState(v); setPage(1); }} options={[{ value: "", label: "All" }, { value: "awaiting_signoff", label: "Awaiting sign-off" }, { value: "notified", label: "Notified" }, { value: "acknowledged", label: "Acknowledged" }, { value: "corrected", label: "Corrected quietly" }]} />
          <span className="faint num" style={{ fontSize: 12.5 }}>{data.total.toLocaleString()} answer{data.total === 1 ? "" : "s"}</span>
        </div>
        {data.recalls.length ? <div style={{ overflowX: "auto" }}><table className="t"><thead><tr><th>Question</th><th>Team</th><th>Answered</th><th>Was</th><th>Should be</th><th>Impact</th><th>Cause</th><th>State</th><th>Signed off by</th></tr></thead><tbody>
          {data.recalls.map((r: any) => (
            <tr key={r.recall_id} style={{ cursor: "pointer" }} onClick={() => go(`/cases/${r.case_id}`)}><td style={{ maxWidth: 300 }}>{r.question || "–"}</td><td>{words(r.team)}</td><td className="faint">{clock(r.answered_at)}</td>
              <td className="num" style={{ textDecoration: "line-through", color: "var(--ink3)" }}>{r.wrong_value ?? "–"}</td><td className="num"><b>{r.corrected_value ?? "–"}</b></td><td><Pips value={r.impact_tier} /></td>
              <td>{VERDICTS[r.cause]?.short || "–"}</td><td><StateChip state={r.state} /></td><td className="faint">{r.signed_off_by || "–"}</td></tr>))}
        </tbody></table><Pager page={data.page} pages={data.pages} total={data.total} size={data.page_size} onPage={setPage} noun="answer" /></div> : <Empty>No recalls yet. A recall is raised when a fix is confirmed and earlier answers share its cause. Outbound actions must be on for notices to be sent.</Empty>}
      </Glass>
    </div>
  );
}
