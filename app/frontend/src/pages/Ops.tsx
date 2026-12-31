import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, clock, num, pct, useApi, when, words } from "../api";
import { can, useMe } from "../App";
import { DayBars, LiquidGauge } from "../charts";
import { Banner, Button, Chip, Empty, Glass, Loading, Modal, Problem, ReasonBox, Stat, Switch, useToast } from "../ui";
import { PageHead } from "./common";

const JOB: Record<string, string> = { intake: "Read new turns and open cases", investigate: "Run the agents and decide verdicts", benchmark: "Re-verify the living benchmark", sentinel: "Watch tables for changes", ledger: "Recompute trust scores",
  watch: "Check fixes in real use", librarian: "Group patterns, write the digest", auditor: "Audit verdicts, plant test cases", retention: "Delete records past retention", pulse: "Health check", all: "Run everything in order" };

function StopModal({ on, onClose, done }: { on: boolean; onClose: () => void; done: () => void }) {
  const [reason, setReason] = useState("");
  const toast = useToast();
  const send = async () => { try { await api("/ops/stop", { method: "POST", body: { on, reason } }); toast(on ? "Stopped. Nothing leaves Arbiter." : "Stop switch released.", on ? "info" : "good"); done(); } catch (e: any) { toast(e.message, "critical"); } };
  return (
    <Modal title={on ? "Turn the stop switch on" : "Release the stop switch"} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button kind={on ? "danger" : "good"} icon={on ? "stop" : "play"} disabled={reason.trim().length < 10} onClick={send}>{on ? "Stop everything" : "Release"}</Button></>}>
      <Banner tone={on ? "critical" : "info"} icon={on ? "stop" : "info"}>{on ? "Reruns stop, auto mode stops, and no fix or notice is handed off. Intake keeps reading so nothing is lost." : "Held fixes are handed off again if outbound actions are on."}</Banner>
      <ReasonBox value={reason} onChange={setReason} />
    </Modal>
  );
}

export function Ops() {
  const me = useMe();
  const go = useNavigate();
  const toast = useToast();
  const { data, error, reload } = useApi("/ops");
  const [stop, setStop] = useState<boolean | null>(null);
  const [running, setRunning] = useState<string | null>(null);
  const [result, setResult] = useState<any>(null);
  const admin = can(me, "admin");
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading rows={4} />;
  const p = data.pulse, a = data.audit, checks = Object.entries(p.checks) as [string, any][];
  const run = async (name: string) => {
    setRunning(name);
    try { const r = await api(`/ops/jobs/${name}`, { method: "POST" }); setResult(r); toast(`${name} finished.`); reload(); } catch (e: any) { toast(e.message, "critical"); } finally { setRunning(null); }
  };
  const challenger = async () => { try { setResult(await api("/ops/challenger", { method: "POST" })); } catch (e: any) { toast(e.message, "critical"); } };
  return (
    <div className="page">
      <PageHead title="Operations" actions={admin && <div className="row"><span className="muted" style={{ fontSize: 13 }}>Stop switch</span><Switch danger on={p.stopped} onChange={(v) => setStop(v)} label="Stop switch" /></div>}>
        The system's own health: its pulse, what it spends, how often people overturn it, and everything it has done.</PageHead>
      {p.stopped && <Banner tone="critical" icon="stop"><b>Stopped.</b> Nothing leaves Arbiter until the stop switch is released.</Banner>}
      {p.safe_mode && <Banner tone="warning"><b>Safe mode.</b> A critical check failed. Reruns and outbound actions are paused until it passes again.</Banner>}
      {data.alerts.some((x: any) => !x.seen) && (
        <Glass><h2 style={{ marginBottom: 10 }}>Alerts not seen yet <span className="faint num" style={{ fontWeight: 400 }}>· {data.alerts.filter((x: any) => !x.seen).length}</span></h2>
          <div style={{ maxHeight: 220, overflowY: "auto" }}><table className="t"><tbody>
            {data.alerts.filter((x: any) => !x.seen).map((x: any) => <tr key={x.id}><td style={{ whiteSpace: "nowrap", fontWeight: 560 }}>{words(x.kind)}</td><td>{x.message}</td><td className="faint r" style={{ whiteSpace: "nowrap" }}>{when(x.time)}</td></tr>)}
          </tbody></table></div></Glass>)}
      {can(me, "admin") && data.alerts.some((x: any) => !x.seen) && <div><Button size="sm" onClick={async () => { await api("/ops/alerts/seen", { method: "POST" }); reload(); }}>Mark alerts as seen</Button></div>}

      <div className="grid cols-4">
        <Stat label="Pulse" value={p.ok ? "Healthy" : "Degraded"} sub={`${checks.filter(([, c]) => c.ok).length} of ${checks.length} checks pass`} color={p.ok ? "var(--good)" : "var(--critical)"} icon="pulse" />
        <Stat label="Spend today" value={num(p.spent_today)} sub={`of a cap of ${num(p.spend_cap)} units`} color="var(--s1)" icon="bolt"><LiquidGauge value={p.spend_cap ? p.spent_today / p.spend_cap : 0} size={70} label="Share of today's cap used" /></Stat>
        <Stat label="Verdicts overturned" value={pct(a.overturn_rate)} sub={`${a.overturned} of ${a.reviewed} reviewed`} color={a.alarm ? "var(--critical)" : "var(--s3)"} icon="scale" />
        <Stat label="Planted cases caught" value={`${a.planted_caught} / ${a.planted_done}`} sub={`${a.planted} planted · ${a.planted_missed} missed`} color="var(--accent-2)" icon="flag" />
      </div>

      <div className="grid cols-2">
        <Glass>
          <h2 style={{ marginBottom: 12 }}>Health checks</h2>
          <div className="stack" style={{ gap: 8 }}>{checks.map(([name, c]) => (
            <div key={name} className="row between"><div className="row"><Chip tone={c.ok ? "good" : c.critical ? "critical" : "warning"} icon={c.ok ? "check" : "warn"}>{c.ok ? "ok" : "failing"}</Chip><span className="mono" style={{ fontSize: 12.5 }}>{name}</span>{c.critical && <span className="faint" style={{ fontSize: 11 }}>critical</span>}</div>
              <span className="faint" style={{ fontSize: 12 }}>{c.detail}</span></div>))}</div>
        </Glass>
        <div className="grid" style={{ alignContent: "start" }}>
          <Glass><h2>Spend per day</h2><p className="muted" style={{ fontSize: 12.5, margin: "2px 0 8px" }}>Cost units for reruns and independent checks, last 14 days.</p><DayBars data={data.cost} label="Spend per day in cost units" /></Glass>
          <Glass><h2 style={{ marginBottom: 10 }}>Agents</h2>
            <table className="t"><thead><tr><th>Agent</th><th>Runs</th><th>Cost</th><th>Last ran</th></tr></thead><tbody>{data.agents.map((g: any) => <tr key={g.agent}><td style={{ textTransform: "capitalize", fontWeight: 540 }}>{g.agent}</td><td className="num">{g.runs}</td><td className="num">{g.cost.toFixed(1)}</td><td className="faint">{when(g.last)}</td></tr>)}</tbody></table>
          </Glass>
        </div>
      </div>

      <div className="grid cols-2">
        <Glass>
          <h2>Jobs</h2><p className="muted" style={{ fontSize: 12.5, margin: "2px 0 12px" }}>These run on a schedule in the workspace. An admin can run one now.</p>
          <div className="stack" style={{ gap: 8 }}>{[...data.jobs, "all"].filter((j, i, l) => l.indexOf(j) === i).map((j: string) => (
            <div key={j} className="row between"><div><span style={{ fontWeight: 560, textTransform: "capitalize" }}>{j}</span> <span className="faint" style={{ fontSize: 12 }}>{JOB[j]}</span></div>
              <Button size="sm" icon="play" disabled={!admin || !!running} onClick={() => run(j)}>{running === j ? "Running…" : "Run now"}</Button></div>))}</div>
          <div className="divider" style={{ margin: "14px 0" }} />
          <div className="row between"><div><span style={{ fontWeight: 560 }}>Champion and challenger</span> <span className="faint" style={{ fontSize: 12 }}>Replay past cases through a proposed rule set</span></div><Button size="sm" icon="scale" disabled={!admin} onClick={challenger}>Compare</Button></div>
          {result && <pre className="draft mono" style={{ marginTop: 12, fontSize: 11.5 }}>{JSON.stringify(result, null, 2)}</pre>}
        </Glass>
        <div className="grid" style={{ alignContent: "start" }}>
          <Glass>
            <h2 style={{ marginBottom: 10 }}>Auditor</h2>
            {a.alarm && <Banner tone="critical">The overturn rate is above its threshold. Review the rules before trusting new verdicts.</Banner>}
            <dl className="kv" style={{ marginTop: 6 }}><dt>Living benchmark</dt><dd className="num">{data.benchmark.active} active · {data.benchmark.retired} retired</dd><dt>Known patterns</dt><dd className="num">{data.patterns.length}</dd><dt>Second-look queue</dt><dd className="num">{a.second_look_queue.length}</dd></dl>
            {a.second_look_queue.length > 0 && <div className="row wrap" style={{ marginTop: 10 }}>{a.second_look_queue.map((c: string) => <button key={c} className="chip" onClick={() => go(`/cases/${c}`)}>{c}</button>)}</div>}
            {a.by_rule.length > 0 && <table className="t" style={{ marginTop: 10 }}><thead><tr><th>Rule</th><th>Reviewed</th><th>Overturned</th></tr></thead><tbody>{a.by_rule.map((r: any) => <tr key={r.rule}><td className="mono">{r.rule}</td><td className="num">{r.reviewed}</td><td className="num">{r.overturned}</td></tr>)}</tbody></table>}
          </Glass>
          <Glass><h2 style={{ marginBottom: 10 }}>Known patterns</h2>
            {data.patterns.length ? <div className="stack">{data.patterns.slice(0, 6).map((g: any, i: number) => <div key={i} className="row between"><span>{words(g.cause)}{g.sub_cause ? ` · ${words(g.sub_cause)}` : ""} <span className="faint">· {g.domain}</span></span><Chip>{g.cases} cases</Chip></div>)}</div> : <Empty>No pattern yet. Patterns form from confirmed, closed cases.</Empty>}
          </Glass>
        </div>
      </div>

      <Glass>
        <h2 style={{ marginBottom: 12 }}>Activity log</h2>
        <div style={{ overflowX: "auto", maxHeight: 420, overflowY: "auto" }}><table className="t"><thead><tr><th>When</th><th>Who</th><th>Action</th><th>Subject</th><th>Cost</th></tr></thead><tbody>
          {data.activity.map((x: any) => <tr key={x.activity_id}><td className="faint" style={{ whiteSpace: "nowrap" }}>{clock(x.time)}</td><td>{x.actor}</td><td><Chip>{x.action}</Chip></td><td className="mono faint" style={{ fontSize: 12 }}>{x.subject}</td><td className="num">{x.cost ? x.cost.toFixed(2) : "–"}</td></tr>)}
        </tbody></table></div>
        <p className="faint" style={{ fontSize: 12, marginTop: 10 }}>The log is append-only: rows cannot be changed or deleted, by people or by agents.</p>
      </Glass>
      {stop !== null && <StopModal on={stop} onClose={() => setStop(null)} done={() => { setStop(null); reload(); }} />}
    </div>
  );
}
