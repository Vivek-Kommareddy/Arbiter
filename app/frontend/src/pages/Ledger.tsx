import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { pct, useApi, words } from "../api";
import { RangeBar, Spark, TrustMap } from "../charts";
import { Banner, Chip, Empty, Glass, Loading, Pips, Problem, Segmented, StateChip } from "../ui";
import { PageHead } from "./common";

const LEVEL: Record<string, any> = { high: "critical", medium: "warning", low: "good" };
export function Ledger() {
  const { data, error, reload } = useApi("/ledger");
  const [type, setType] = useState("all");
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading rows={4} />;
  const types = Array.from(new Set(data.assets.map((a: any) => a.asset_type))) as string[];
  const rows = data.assets.filter((a: any) => type === "all" || a.asset_type === type).sort((a: any, b: any) => a.trust - b.trust);
  return (
    <div className="page">
      <PageHead title="Trust ledger">A trust score for every table, metric and agent, with the range it could lie in. Scores come from verdicts and benchmark results, never from a single thumb.</PageHead>
      {data.alerts.map((a: any, i: number) => <Banner key={i} tone="warning"><b>{words(a.kind)}.</b> {a.message}</Banner>)}
      <div className="grid cols-21">
        <Glass><h2>Demand and trust by domain</h2><p className="muted" style={{ fontSize: 12.5, margin: "2px 0 10px" }}>Domains with fewer than {data.floor} people are not shown.</p><TrustMap data={data.demand} /></Glass>
        <Glass>
          <h2>Forecast</h2><p className="muted" style={{ fontSize: 12.5, margin: "2px 0 12px" }}>Where trust is most likely to fall next, from trend and recent table changes.</p>
          <div className="stack" style={{ gap: 10 }}>{data.forecast.map((f: any) => (
            <div key={f.domain} className="row between"><div><div style={{ fontWeight: 560, textTransform: "capitalize" }}>{f.domain}</div><div className="faint" style={{ fontSize: 12 }}>trend {f.trend > 0 ? "+" : ""}{(f.trend * 100).toFixed(1)} pts · {f.recent_changes} recent change{f.recent_changes === 1 ? "" : "s"}</div></div>
              <Chip tone={LEVEL[f.level]} icon={f.level === "low" ? "check" : "warn"}>{f.level} risk</Chip></div>))}</div>
        </Glass>
      </div>
      <Glass>
        <div className="row between wrap" style={{ marginBottom: 12 }}><h2>Assets, least trusted first</h2>
          <Segmented label="Asset type" value={type} onChange={setType} options={[{ value: "all", label: "All" }, ...types.map((t) => ({ value: t, label: words(t) }))]} /></div>
        {rows.length ? <div style={{ overflowX: "auto" }}><table className="t"><thead><tr><th>Asset</th><th>Type</th><th>Owner</th><th style={{ width: 230 }}>Trust and its range</th><th>Evidence</th><th>Trend</th><th>Freshness</th></tr></thead><tbody>
          {rows.map((a: any) => (
            <tr key={a.trust_id}><td className="mono" style={{ fontSize: 12.5 }}>{a.asset}</td><td>{words(a.asset_type)}</td><td>{words(a.owner) || "–"}</td>
              <td><div className="row"><b className="num" style={{ width: 42 }}>{pct(a.trust)}</b><div className="grow"><RangeBar value={a.trust} low={a.low} high={a.high} color={a.trust < 0.6 ? "var(--critical)" : a.trust < 0.75 ? "var(--warning)" : "var(--good)"} /></div></div></td>
              <td className="num">{a.volume}</td><td>{a.history.length > 1 ? <Spark values={a.history.map((h: any) => h.trust)} /> : <span className="faint">first reading</span>}</td>
              <td>{a.fresh == null ? <span className="faint">–</span> : <Chip tone={a.fresh ? "good" : "serious"} icon={a.fresh ? "check" : "warn"}>{a.fresh ? "fresh" : "stale"} · {Math.round(a.age_hours)} h</Chip>}</td></tr>))}
        </tbody></table></div> : <Empty>No asset has been scored yet. Run the ledger job from Operations.</Empty>}
        <p className="faint" style={{ fontSize: 12, marginTop: 10 }}>A wide range means few observations. Treat a score with a wide range as unknown, not as bad.</p>
      </Glass>
    </div>
  );
}

export function Regions() {
  const { data, error, reload } = useApi("/regions");
  const go = useNavigate();
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  return (
    <div className="page">
      <PageHead title="Failure regions">One complaint rarely stands alone. The Hunter reruns reworded and neighbouring questions to find how far each failure reaches.</PageHead>
      {data.regions.length ? <div className="grid cols-2">{data.regions.map((r: any) => (
        <Glass key={r.case_id} lift onClick={() => go(`/cases/${r.case_id}`)} style={{ cursor: "pointer" }}>
          <div className="row between"><div style={{ fontWeight: 580, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.question}</div><StateChip state={r.state} /></div>
          <div className="row wrap" style={{ margin: "8px 0 12px" }}><Chip>{r.domain}</Chip>{r.sub_cause && <Chip color="var(--s1)">{words(r.sub_cause)}</Chip>}<span className="row faint" style={{ fontSize: 12, gap: 5 }}>impact <Pips value={r.impact} /></span></div>
          <div className="row between faint" style={{ fontSize: 12, marginBottom: 6 }}><span><b className="num" style={{ color: "var(--ink)", fontSize: 15 }}>{r.failed}</b> of {r.tested} related questions fail</span><span>{r.kinds.map(words).join(" · ")}</span></div>
          <div className="row" style={{ gap: 3, flexWrap: "wrap" }} role="img" aria-label={`${r.failed} failing, ${r.tested - r.failed} passing`}>
            {r.failing.map((k: string) => <i key={"f" + k} title={`fails: ${k}`} style={{ width: 14, height: 14, borderRadius: 4, background: "var(--critical)" }} />)}
            {r.passing.map((k: string) => <i key={"p" + k} title={`passes: ${k}`} style={{ width: 14, height: 14, borderRadius: 4, background: "var(--field)", border: "1px solid var(--stroke-strong)" }} />)}
          </div>
          <div className="faint" style={{ fontSize: 11.5, marginTop: 8 }}>filled = fails · outlined = passes · {r.assets.join(", ")}</div>
        </Glass>))}</div> : <Empty>No failure region has been mapped. Regions need reruns, which an admin switches on.</Empty>}
    </div>
  );
}
