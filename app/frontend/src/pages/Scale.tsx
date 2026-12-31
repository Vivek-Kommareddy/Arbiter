import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, clock, num, pct, useApi, VERDICTS, when } from "../api";
import { can, useMe } from "../App";
import { hypName, SlotBars, SlotLines } from "../charts";
import { Banner, Button, Chip, Dial, Empty, Glass, Loading, Meter, Problem, Segmented, Stat, useToast } from "../ui";
import { PageHead } from "./common";

const hourTick = (h: string) => new Date(h + ":00:00Z").toLocaleTimeString(undefined, { hour: "numeric" });
const fix1 = (v: number) => (v >= 100 ? Math.round(v).toLocaleString() : v.toFixed(1));

/* ------------------------------------------------------------------ System health */
export function Health() {
  const [hours, setHours] = useState("24");
  const { data, error, reload } = useApi(`/health?hours=${hours}`) as any;
  const me = useMe();
  const toast = useToast();
  const go = useNavigate();
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  const { intake, queue, latency, cost, targets, series, loadtest: lt } = data;
  const missed = targets.filter((t: any) => t.ok === false);
  const design = targets.find((t: any) => t.unit === "per hour")?.target;      // found by what it is, never by its place in the list
  const retry = async (id: string) => {
    try { await api(`/health/work/${id}/retry`, { method: "POST" }); toast("Put back in the queue.", "good"); reload(); } catch (e: any) { toast(e.message, "critical"); }
  };
  return (
    <div className="page">
      <PageHead title="System health" actions={<Segmented label="Window" value={hours} onChange={setHours} options={[{ value: "6", label: "6 hours" }, { value: "24", label: "24 hours" }, { value: "72", label: "3 days" }]} />}>
        Is Arbiter keeping up, and what is it costing? Every number here is computed from the work queue and the records Arbiter already writes, so it cannot drift from what happened.
      </PageHead>
      {missed.length ? <Banner tone="critical"><b>{missed.length} service target{missed.length === 1 ? " is" : "s are"} missed.</b> {missed.map((t: any) => t.name).join("; ")}.</Banner> : null}

      <Glass>
        <div className="row between" style={{ marginBottom: 16 }}><h2>Service targets</h2><span className="faint" style={{ fontSize: 12.5 }}>Set in the configuration file under <span className="mono">slo</span>. A missed target raises an alert once a day.</span></div>
        <div className="grid cols-5">
          {targets.map((t: any) => {
            const share = t.actual == null || !t.target ? (t.actual ? 1 : 0) : t.actual / t.target;
            const reading = t.actual == null ? "–" : t.unit === "share" ? pct(t.actual) : fix1(t.actual);
            return <Dial key={t.name} value={t.actual == null ? null : share} reading={reading} unit={t.unit === "share" ? undefined : t.unit} label={t.name} tone={t.ok == null ? "" : t.ok ? "good" : "critical"}
              sub={<>{t.ok == null ? "no data yet" : t.ok ? "✓ within" : "✕ over"} the limit of {t.unit === "share" ? pct(t.target) : num(t.target)}</>} />;
          })}
        </div>
      </Glass>

      <div className="grid cols-4">
        <Stat label="Responses taken in" value={num(intake.responses)} sub={`busiest hour ${num(intake.per_hour_peak)}`} icon="pulse" color="var(--s1)" />
        <Stat label="Problems opened" value={num(intake.cases_opened)} sub={intake.grouping_ratio ? `${intake.grouping_ratio} complaints per problem · ${intake.joined_by_similarity} joined by similarity` : "no complaints in this window"} icon="cases" color="var(--s3)" />
        <Stat label="Waiting in the queue" value={num(queue.queued)} sub={`${queue.leased} being worked · ${queue.retries} retries · ${queue.waiting_to_retry} waiting to retry`} icon="queue" color="var(--s4)" />
        <Stat label="Set aside for a person" value={num(queue.set_aside)} sub="failed every retry" icon="warn" color={queue.set_aside ? "var(--critical)" : "var(--s-neutral)"} />
      </div>

      <div className="grid cols-2">
        <Glass><h2 style={{ marginBottom: 4 }}>Responses in each hour</h2><p className="faint" style={{ fontSize: 12.5, marginBottom: 10 }}>By the time the response was given. The dashed line is the rate this deployment is sized for.</p>
          <SlotBars label="Responses per hour" unit="responses" data={series.map((s: any, i: number) => ({ key: clock(s.hour + ":00:00Z"), tick: i % Math.ceil(series.length / 8) === 0 ? hourTick(s.hour) : undefined, value: s.responses }))}
            reference={design ? { value: design, label: `sized for ${num(design)}` } : undefined} /></Glass>
        <Glass><h2 style={{ marginBottom: 4 }}>Problems opened and work finished</h2><p className="faint" style={{ fontSize: 12.5, marginBottom: 10 }}>If work finished falls behind problems opened for long, the queue grows.</p>
          <SlotLines label="Cases opened and work items finished per hour" unit="" slots={series.map((s: any) => hourTick(s.hour))}
            series={[{ name: "Problems opened", color: "var(--s1)", values: series.map((s: any) => s.cases) }, { name: "Work items finished", color: "var(--s2)", values: series.map((s: any) => s.worked) }]} /></Glass>
      </div>

      <div className="grid cols-2">
        <Glass>
          <h2 style={{ marginBottom: 14 }}>Speed and cost of one investigation</h2>
          <table className="t"><thead><tr><th>Measure</th><th className="r">Typical</th><th className="r">Slowest 5%</th></tr></thead><tbody>
            <tr><td>Time from a problem opening to its first verdict</td><td className="r num">{latency.time_to_verdict_p50_minutes == null ? "–" : `${fix1(latency.time_to_verdict_p50_minutes)} min`}</td><td className="r num">{latency.time_to_verdict_p95_minutes == null ? "–" : `${fix1(latency.time_to_verdict_p95_minutes)} min`}</td></tr>
            <tr><td>Working time of one investigation</td><td className="r num">{latency.work_p50_ms == null ? "–" : `${(latency.work_p50_ms / 1000).toFixed(2)} s`}</td><td className="r num">{latency.work_p95_ms == null ? "–" : `${(latency.work_p95_ms / 1000).toFixed(2)} s`}</td></tr>
            <tr><td>SQL statements sent for one investigation</td><td className="r num">{num(cost.statements_p50)}</td><td className="r num">{num(cost.statements_p95)}</td></tr>
          </tbody></table>
          <dl className="kv" style={{ marginTop: 16 }}>
            <dt>Investigations</dt><dd className="num">{num(cost.investigations)}</dd>
            <dt>Cost per investigation</dt><dd className="num">{cost.per_investigation == null ? "–" : `${cost.per_investigation} cost units`}</dd>
            <dt>Held for a person</dt><dd className="num">{pct(cost.held_for_person_share)}</dd>
          </dl>
        </Glass>
        <Glass>
          <h2 style={{ marginBottom: 12 }}>Set aside</h2>
          {data.set_aside.length ? <table className="t"><thead><tr><th>Case</th><th>Last error</th><th className="r">Tries</th><th /></tr></thead><tbody>
            {data.set_aside.map((w: any) => <tr key={w.work_id}><td><button className="chip" onClick={() => go(`/cases/${w.case_id}`)}>{w.case_id.slice(0, 13)}</button></td><td className="mono" style={{ whiteSpace: "normal" }}>{w.error}</td><td className="r num">{w.attempts}</td>
              <td className="r">{can(me, "admin") && <Button size="sm" icon="undo" onClick={() => retry(w.work_id)}>Retry</Button>}</td></tr>)}
          </tbody></table> : <Empty>Nothing is set aside. A case lands here only after every retry has failed, and an alert is raised when one does.</Empty>}
        </Glass>
      </div>

      <Glass>
        <div className="row between wrap" style={{ marginBottom: 6 }}><h2>Last load test</h2>{lt && <span className="row wrap"><Chip tone="accent" icon="info">Simulated, invented data</Chip>{lt.passed ? <Chip tone="good" icon="check">kept up</Chip> : <Chip tone="critical" icon="x">fell behind</Chip>}</span>}</div>
        {lt ? <>
          <p className="muted" style={{ fontSize: 13.5, maxWidth: "90ch", marginBottom: 14 }}>
            {num(lt.rate_per_hour)} responses an hour for {lt.hours} hours with {lt.workers} workers, with {lt.delay_per_statement_ms} ms added to every SQL statement and {lt.delay_per_platform_call_ms} ms to every platform call to stand in for a warehouse and Genie.
            Arbiter was busy for {pct(lt.busy_share_of_the_hour, 1)} of each hour. Run on {clock(lt.ran_at)}. This measures the simulator, not a real workspace.
          </p>
          <div className="grid cols-4" style={{ marginBottom: 14 }}>
            <div><h3>Could sustain</h3><div className="num" style={{ fontSize: 24, fontWeight: 660, letterSpacing: "-0.03em" }}>{num(lt.sustainable_per_hour_steady)}<span className="faint" style={{ fontSize: 12, fontWeight: 500 }}> responses / hour</span></div></div>
            <div><h3>Investigations</h3><div className="num" style={{ fontSize: 24, fontWeight: 660, letterSpacing: "-0.03em" }}>{num(lt.investigations_per_hour_capacity)}<span className="faint" style={{ fontSize: 12, fontWeight: 500 }}> / hour capacity</span></div></div>
            <div><h3>Verdicts matching the answer key</h3><div className="num" style={{ fontSize: 24, fontWeight: 660, letterSpacing: "-0.03em" }}>{lt.verdicts_right} of {lt.verdicts_checked}</div></div>
            <div><h3>Complaints into problems</h3><div className="num" style={{ fontSize: 24, fontWeight: 660, letterSpacing: "-0.03em" }}>{num(lt.complaints)} → {num(lt.cases_opened)}</div></div>
          </div>
          <table className="t"><thead><tr><th>Hour</th><th className="r">Responses</th><th className="r">Complaints</th><th className="r">Opened</th><th className="r">Joined</th><th className="r">Intake</th><th className="r">Queue</th><th className="r">Statements</th><th className="r">Failed tries</th></tr></thead><tbody>
            {lt.hours_detail.map((h: any) => <tr key={h.hour}><td>{h.hour}{h.hour === 1 ? <span className="faint"> (includes 30 days of backlog)</span> : null}</td><td className="r num">{num(h.responses)}</td><td className="r num">{h.complaints}</td><td className="r num">{h.cases_opened}</td><td className="r num">{h.cases_joined}</td>
              <td className="r num">{h.intake_seconds} s</td><td className="r num">{h.queue_seconds} s</td><td className="r num">{num(h.intake_statements + h.queue_statements)}</td><td className="r num">{h.failed}</td></tr>)}
          </tbody></table>
        </> : <Empty>No load test has been recorded. Run <span className="mono">python -m jobs.loadtest</span> on the simulator.</Empty>}
      </Glass>
    </div>
  );
}

/* ------------------------------------------------------------------ Quality */
export function Quality() {
  const { data, error, reload } = useApi("/quality") as any;
  const me = useMe();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  const m = data.current?.metrics;
  const run = async () => {
    setBusy(true);
    try { const r = await api("/quality/run", { method: "POST" }); toast(r.passed ? `Scored. ${r.set.added} newly confirmed case${r.set.added === 1 ? "" : "s"} added to the set.` : `Worse than the last accepted run: ${r.reasons.join("; ")}`, r.passed ? "good" : "critical"); reload(); }
    catch (e: any) { toast(e.message, "critical"); }
    setBusy(false);
  };
  const tick = (t: number) => t.toFixed(2);
  return (
    <div className="page">
      <PageHead title="Quality" actions={can(me, "admin") ? <Button kind="primary" icon="play" disabled={busy} onClick={run}>{busy ? "Scoring…" : "Freeze and score now"}</Button> : undefined}>
        No change to how verdicts are reached ships without a scorecard. Confirmed cases are frozen into a labelled set with the evidence the agents had at the time. Every candidate change is replayed over that set, and it is blocked if accuracy drops or if more wrong verdicts would skip review.
      </PageHead>
      {data.current && !data.current.passed ? <Banner tone="critical"><b>The latest run is worse than the last accepted one.</b> {data.current.reasons.join("; ")}.</Banner> : null}
      {data.set.size < data.set.min_items ? <Banner tone="info">The labelled set has {data.set.size} case{data.set.size === 1 ? "" : "s"}. Below {data.set.min_items}, there is too little to judge a change, so nothing is blocked yet.</Banner> : null}

      <div className="grid cols-5">
        <Stat label="Labelled cases" value={num(data.set.size)} sub={data.set.newest ? `newest added ${when(data.set.newest)}` : "none yet"} icon="quality" color="var(--s-neutral)" />
        <Stat label="Verdict accuracy" value={pct(m?.accuracy, 1)} sub={`cause exactly right ${pct(m?.cause_accuracy, 1)}`} icon="target" color="var(--s1)" />
        <Stat label="Escaped errors" value={m ? m.escaped : "–"} sub="wrong and not sent to a person" icon="warn" color={m?.escaped ? "var(--critical)" : "var(--s3)"} />
        <Stat label="Sent to a person" value={pct(m?.review_rate, 1)} sub={`review threshold ${data.threshold}`} icon="user" color="var(--s4)" />
        <Stat label="Calibration error" value={m?.calibration_error == null ? "–" : pct(m.calibration_error, 1)} sub="stated confidence against how often it was right" icon="scale" color="var(--s-neutral)" />
      </div>

      <div className="grid cols-2">
        <Glass>
          <h2 style={{ marginBottom: 4 }}>By verdict</h2><p className="faint" style={{ fontSize: 12.5, marginBottom: 10 }}>Precision: of the cases given this verdict, how many deserved it. Recall: of the cases that deserved it, how many got it.</p>
          {m && Object.keys(m.per_verdict).length ? <table className="t"><thead><tr><th>Verdict</th><th className="r">Labelled</th><th>Precision</th><th>Recall</th></tr></thead><tbody>
            {Object.entries(m.per_verdict).map(([v, r]: any) => <tr key={v}><td><Chip color={VERDICTS[v]?.color}>{VERDICTS[v]?.label || v}</Chip></td><td className="r num">{r.support}</td>
              <td><div className="row"><div style={{ width: 56 }}><Meter value={r.precision ?? 0} color="var(--s1)" /></div><span className="num">{pct(r.precision)}</span></div></td>
              <td><div className="row"><div style={{ width: 56 }}><Meter value={r.recall ?? 0} color="var(--s1)" /></div><span className="num">{pct(r.recall)}</span></div></td></tr>)}
          </tbody></table> : <Empty>No run yet.</Empty>}
          {m?.wrong?.length ? <><h3 style={{ margin: "18px 0 8px" }}>Cases it gets wrong</h3><table className="t"><thead><tr><th>Case</th><th>A person said</th><th>The rules say</th><th>Reviewed</th></tr></thead><tbody>
            {m.wrong.map((w: any) => <tr key={w.case_id}><td className="mono">{w.case_id.slice(0, 13)}</td><td>{hypName(w.label)}</td><td>{hypName(w.got)}</td><td>{w.reviewed ? <Chip tone="good" icon="check">yes</Chip> : <Chip tone="critical" icon="x">no: escaped</Chip>}</td></tr>)}
          </tbody></table></> : null}
        </Glass>
        <Glass>
          <h2 style={{ marginBottom: 4 }}>What a different review threshold would do</h2>
          <p className="faint" style={{ fontSize: 12.5, marginBottom: 10 }}>The same labelled set replayed at each threshold. A higher threshold sends more cases to a person and lets fewer errors escape. The current threshold is the solid bar.</p>
          {data.sweep.length ? <>
            <h3 style={{ marginBottom: 4 }}>Share sent to a person</h3>
            <SlotBars height={130} label="Review rate by threshold" unit="of cases" format={(v) => `${Math.round(v * 100)}%`} data={data.sweep.map((s: any) => ({ key: `Threshold ${tick(s.threshold)}`, tick: tick(s.threshold), value: s.review_rate, mark: s.current }))} />
            <h3 style={{ margin: "12px 0 4px" }}>Wrong verdicts that escape review</h3>
            {data.sweep.some((x: any) => x.escaped) ? <SlotBars height={130} label="Escaped errors by threshold" unit="escaped" color="var(--s2)" data={data.sweep.map((x: any) => ({ key: `Threshold ${tick(x.threshold)}`, tick: tick(x.threshold), value: x.escaped, mark: x.current }))} />
              : <p className="muted" style={{ fontSize: 13 }}>None at any threshold from 0.50 to 0.95: on this set, every verdict the rules get wrong is already sent to a person. On the simulator the set is small and clean; expect this chart to fill in on real traffic.</p>}
          </> : <Empty>The labelled set is empty.</Empty>}
        </Glass>
      </div>

      <div className="grid cols-21">
        <Glass>
          <h2 style={{ marginBottom: 12 }}>Run history</h2>
          {data.history.length ? <div style={{ overflow: "auto", maxHeight: 560 }}><table className="t"><thead><tr><th>When</th><th>What was scored</th><th className="r">Cases</th><th className="r">Accuracy</th><th className="r">Escaped</th><th className="r">To a person</th><th>Result</th></tr></thead><tbody>
            {data.history.map((r: any) => <tr key={r.run_id}><td className="num" style={{ whiteSpace: "nowrap" }}>{clock(r.time)}</td><td style={{ minWidth: 190 }}>{r.label}<div className="faint" style={{ fontSize: 11.5 }}>{r.reasons.join("; ")}</div></td>
              <td className="r num">{r.n}</td><td className="r num">{pct(r.accuracy, 1)}</td><td className="r num">{r.escaped}</td><td className="r num">{pct(r.review_rate, 1)}</td>
              <td>{r.passed ? <Chip tone="good" icon="check">{r.kind === "current" ? "accepted" : "may ship"}</Chip> : <Chip tone="critical" icon="x">{r.kind === "current" ? "regression" : "blocked"}</Chip>}</td></tr>)}
          </tbody></table></div> : <Empty>No run yet. The nightly job scores the current rules; an admin can also run it from here.</Empty>}
        </Glass>
        <Glass>
          <h2 style={{ marginBottom: 12 }}>What is in the set</h2>
          {data.set.labels.length ? <div className="stack" style={{ gap: 9 }}>{data.set.labels.map((l: any) => (
            <div key={l.label} className="row" style={{ fontSize: 13 }}><span className="grow">{hypName(l.label)}</span><div style={{ width: 90 }}><Meter value={l.n / data.set.labels[0].n} color="var(--s-neutral)" label={`${l.n} cases`} /></div><b className="num" style={{ width: 26, textAlign: "right" }}>{l.n}</b></div>))}</div> : <Empty>Empty.</Empty>}
          <h3 style={{ margin: "18px 0 8px" }}>Where the labels came from</h3>
          <dl className="kv">{data.set.sources.map((s: any) => <><dt key={s.source}>{s.source === "answer_key" ? "Invented answer key (simulator only)" : s.source.replace(/_/g, " ")}</dt><dd className="num">{s.n}</dd></>)}</dl>
          <p className="faint" style={{ fontSize: 12, marginTop: 12 }}>A change passes if accuracy falls by no more than {pct(data.tolerance)} and escaped errors do not rise, against the last accepted run.</p>
        </Glass>
      </div>
    </div>
  );
}
