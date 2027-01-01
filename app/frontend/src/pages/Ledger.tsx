import { useState } from "react";
import { Link } from "react-router-dom";
import { useApi } from "../api";
import { RangeBar, Spark, TrustMap } from "../charts";
import { count, dec, hours, num, pct } from "../format";
import { Banner, Chip, Empty, Glass, Head, Pager, pending, Pips, StateChip } from "../ui";
import { cause, say, words } from "../words";
import { PageHead, Table } from "./common";
import { trustColor } from "./People";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const LEVEL: Record<string, any> = { high: "critical", medium: "warning", low: "good" };
export function Ledger() {
  const r = useApi("/ledger"), d = r.data, [type, setType] = useState("");
  const head = <PageHead title="Trust ledger">How far every table, metric and agent can be trusted, with the range it could lie in. The scores come from verdicts and benchmarks, never from a single thumb.</PageHead>;
  if (!d) return <div className="page">{head}{pending(r, 4)}</div>;
  const types = [...new Set(d.assets.map((a: any) => a.asset_type))] as string[], rows = d.assets.filter((a: any) => !type || a.asset_type === type).sort((a: any, b: any) => a.trust - b.trust);
  return (
    <div className="page">{head}
      {d.alerts.map((a: any, i: number) => <Banner key={i} tone="warning"><b>{say("alert", a.kind)}.</b> {a.message}</Banner>)}
      <Glass label="Scores"><Head title="Least trusted first" aside={types.length > 1 && <select className="select" style={{ width: 200 }} aria-label="Kind" value={type} onChange={(e) => setType(e.target.value)}><option value="">Every kind</option>{types.map((t) => <option key={t} value={t}>{cap(words(t))}</option>)}</select>}>A wide range means few observations: read it as not known yet, not as bad.</Head>
        {rows.length ? <Table stacks label="Trust in each table, metric and agent" head={["Name", "Owner", { name: "Trust and its range", width: 220 }, { name: "Observations", r: true }, "Trend", "Fresh"]}>{rows.map((a: any) => (
          <tr key={a.trust_id} role="row"><td role="cell"><span className="mono strong">{a.asset}</span><div className="small faint">{cap(words(a.asset_type))}</div></td><td role="cell" data-of="Owner">{a.owner ? cap(words(a.owner)) : <span className="faint">Nobody</span>}</td>
            <td role="cell" data-of="Trust" className="mid"><div className="row"><b className="num" style={{ width: 44 }}>{pct(a.trust, 0)}</b><div className="grow"><RangeBar value={a.trust} low={a.low} high={a.high} color={trustColor(a.trust)} /></div></div></td>
            <td role="cell" data-of="Observations" className="r num">{num(a.volume)}</td><td role="cell" data-of="Trend" className="mid">{a.history.length > 1 ? <Spark values={a.history.map((h: any) => h.trust)} /> : <span className="faint">First reading</span>}</td>
            <td role="cell">{a.fresh == null || a.age_hours == null ? <span className="faint">Not known</span> : a.fresh ? <Chip tone="good" icon="check">{hours(a.age_hours)} old</Chip> : <Chip tone="serious" icon="warn">Out of date: {hours(a.age_hours)}</Chip>}</td></tr>))}</Table> : <Empty icon="ledger">Nothing has a score yet. The ledger job works them out.</Empty>}</Glass>
      <div className="grid cols-21">
        <Glass label="Demand and trust"><Head title="Demand and trust">By subject area. Areas that fewer than {d.floor} people asked about are not shown.</Head><TrustMap data={d.demand} /></Glass>
        <Glass label="Outlook"><Head title="Where trust may fall next">From the trend and from changes to the tables.</Head><ul className="list">{d.forecast.map((f: any) => <li key={f.domain} className="row between"><div><b className="strong">{cap(words(f.domain))}</b><div className="small faint">{f.trend > 0 ? "+" : ""}{dec(f.trend * 100)} points, {count(f.recent_changes, "recent change")}</div></div><Chip tone={LEVEL[f.level]} icon={f.level === "low" ? "check" : "warn"}>{cap(f.level)} risk</Chip></li>)}</ul></Glass>
      </div>
    </div>
  );
}

export function Regions() {
  const r = useApi("/regions"), d = r.data, [page, setPage] = useState(1), size = 12;
  const head = <PageHead title="Failure regions">One complaint rarely stands alone. The Hunter asks reworded and neighbouring questions again, to find how far each failure reaches.</PageHead>;
  if (!d) return <div className="page">{head}{pending(r)}</div>;
  const list = d.regions.slice((page - 1) * size, page * size);
  return (
    <div className="page">{head}
      {list.length ? <><div className="grid cols-2">{list.map((x: any) => (
        <Glass key={x.case_id} className="stack goes"><div className="row between top"><h2 className="clip"><Link className="cover" to={`/cases/${x.case_id}`}>{x.question || "The question was removed"}</Link></h2><StateChip state={x.state} /></div>
          <p><b className="big num">{x.failed}</b> <span className="muted">of {x.tested} related questions fail</span></p>
          <div className="dots" aria-hidden="true">{Array.from({ length: Math.min(60, x.tested) }).map((_, i) => <i key={i} className={i < x.failed ? "bad" : ""} />)}</div>
          <div className="meta">{x.domain && <span>{cap(words(x.domain))}</span>}{x.sub_cause && <span>{cause(x.sub_cause)}</span>}<span className="row" style={{ gap: 5 }}>Impact <Pips value={x.impact} /></span><span>Tried: {x.kinds.map((k: string) => say("rows_kind", k).toLowerCase()).join(", ")}</span></div>
          {x.assets.length > 0 && <p className="mono small faint">{x.assets.join(", ")}</p>}</Glass>))}</div>
        <Pager page={page} pages={Math.ceil(d.regions.length / size)} total={d.regions.length} size={size} onPage={setPage} noun="region" /></> : <Glass><Empty icon="region">No region has been mapped. That takes reruns, which an admin turns on.</Empty></Glass>}
    </div>
  );
}
