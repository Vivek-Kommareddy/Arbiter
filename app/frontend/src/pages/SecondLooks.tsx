import { useState } from "react";
import { Link } from "react-router-dom";
import { useApi } from "../api";
import { useMe } from "../App";
import { num, pct } from "../format";
import { Coded, Button, Chip, Empty, Glass, Head, Loading, Pager, pending, usePast, VerdictChip } from "../ui";
import { SecondLook } from "./CaseDetail";
import { PageHead, shortId } from "./common";

/** How many verdicts that nobody read are wrong, from the second looks. Never the same thing as the overturn rate. */
export function Escapes({ e }: { e: any }) {
  if (!e) return <p className="faint">Not measured yet.</p>;
  const x = (v: number) => `${Math.min(100, v * 100 * scale)}%`, scale = Math.max(1, Math.floor(1 / Math.max(e.high ?? 0.2, (e.target ?? 0.05) * 2, 0.05)));
  return (
    <div className="stack">
      <p><Coded>{e.sentence}</Coded></p>
      {e.rate != null && e.low != null && e.high != null && <><div className="span" role="img" aria-label={`Between ${pct(e.low)} and ${pct(e.high)}, best estimate ${pct(e.rate)}, target ${pct(e.target)}`} style={{ "--c": e.high <= e.target ? "var(--good)" : e.low > e.target ? "var(--critical)" : "var(--warning)" } as any}>
        <i className="axis-line" /><i className="range" style={{ left: x(e.low), width: `calc(${x(e.high)} - ${x(e.low)})` }} /><i className="point" style={{ left: x(e.rate) }} />{e.target != null && <i className="zero" style={{ left: x(e.target) }} />}</div>
        <p className="small faint">The bar is the range the true share lies in, the thick mark the best estimate, the thin line the target of {pct(e.target)}.</p></>}
      <dl className="sums"><div><dt>Drawn at random</dt><dd className="num">{num(e.sampled)}</dd></div><div><dt>Read again</dt><dd className="num">{num(e.decided)}</dd></div><div><dt>Found wrong</dt><dd className="num">{num(e.wrong)}</dd></div>{e.needs ? <div><dt>Still needed</dt><dd className="num">{num(e.needs)}</dd></div> : null}</dl>
    </div>
  );
}

/** The cases drawn for a second look, a page at a time. Each is read as a row of the case list: opening the case itself would
    put the reviewer down as having read the original question of every one of them. */
export function SecondLooks() {
  const me = useMe(), [page, setPage] = useState(1), r = useApi(`/second-looks?page=${page}&page_size=10`), d = r.data, [pick, setPick] = useState<any>(null), past = usePast(d, setPage);
  return (
    <div className="page">
      <PageHead title="Second looks">Every week the Auditor draws verdicts that nobody has read, at random. A second pair of eyes says whether each one is right. That is the only honest measure of what slips through.</PageHead>
      {!d ? pending(r) : <div className="grid cols-21 top">
        <Glass label="Cases to read" pad={false}><div style={{ padding: "18px 20px 0" }}><Head title="Drawn for a second look" aside={`${num(d.total)} waiting`}>{d.may_look ? "You cannot be the second pair of eyes on a case you reviewed or whose fix you decided on." : "A reviewer says whether each one is right. You can read which cases were drawn and what was found."}</Head></div>
          {!d.total ? <Empty icon="eye">Nothing is drawn now. The Auditor draws again at its next run.</Empty> : past ? <div className="pad"><Loading rows={2} /></div> : <>
            <ul className="list">{d.cases.map((c: any) => (
              <li key={c.case_id} className="item"><div className="row between top wrap"><Link className="q grow link plain" to={`/cases/${c.case_id}`}>{c.question || "The question was removed"}</Link>{d.may_look && <Button size="sm" kind="primary" icon="eye" onClick={() => setPick(c)}>Say if it is right</Button>}</div>
                <div className="row wrap"><VerdictChip verdict={c.cause} sub={c.sub_cause} withheld={c.withheld} />{c.confidence != null && <Chip>Confidence {pct(c.confidence)}</Chip>}<span className="mono small faint">{shortId(c.case_id)}</span></div></li>))}</ul>
            <div style={{ padding: "12px 16px" }}><Pager page={page} pages={d.pages} total={d.total} size={d.page_size} onPage={setPage} /></div></>}</Glass>
        <Glass label="What slips through"><Head title="What slips through">Wrong verdicts that no person read.</Head><Escapes e={d.escapes} /></Glass></div>}
      {pick && <SecondLook c={pick} onClose={() => setPick(null)} done={() => { r.reload(); me.refresh?.(); }} refused={r.reload} />}
    </div>
  );
}
