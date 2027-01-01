import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, useApi } from "../api";
import { can, useMe } from "../App";
import { count, num, pct } from "../format";
import { Banner, Coded, Button, Chip, Empty, Glass, Head, Loading, Pager, pending, usePast, VerdictChip } from "../ui";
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

const SIZE = 10;
/** The cases drawn for a second look, a page at a time. Each is read as a row of the case list: opening the case itself would
    put the reviewer down as having read the original question of every one of them. */
export function SecondLooks() {
  const me = useMe(), r = useApi("/ops"), queue: string[] = r.data?.audit?.second_look_queue || [], [page, setPage] = useState(1), pages = Math.max(1, Math.ceil(queue.length / SIZE));
  const ids = queue.slice((page - 1) * SIZE, page * SIZE), key = ids.join(), [got, setGot] = useState<{ key: string; rows: Record<string, any>; failed: string | null } | null>(null), [pick, setPick] = useState<any>(null), [again, setAgain] = useState(0);
  const past = usePast(r.data && { page, pages }, setPage);
  useEffect(() => {
    if (!key) return;
    let live = true, failed: string | null = null;
    Promise.all(key.split(",").map((id) => api(`/cases?q=${encodeURIComponent(id)}&page_size=1`).then((x) => [id, x.cases.find((c: any) => c.case_id === id) || null], (e) => { failed = e.message; return [id, undefined]; })))
      .then((all) => live && setGot({ key, rows: Object.fromEntries(all), failed }));
    return () => { live = false; };
  }, [key, again, r.data]);
  const rows = got?.key === key ? got.rows : null, failed = rows && got!.failed;
  return (
    <div className="page">
      <PageHead title="Second looks">Every week the Auditor draws verdicts that nobody has read, at random. A second pair of eyes says whether each one is right. That is the only honest measure of what slips through.</PageHead>
      {!r.data ? pending(r) : <div className="grid cols-21">
        <Glass label="Cases to read" pad={false}><div style={{ padding: "18px 20px 0" }}><Head title="Drawn for a second look" aside={`${num(queue.length)} waiting`}>You cannot be the second pair of eyes on a case you reviewed or whose fix you decided on.</Head></div>
          {!queue.length ? <Empty icon="eye">Nothing is drawn now. The Auditor draws again at its next run.</Empty> : !rows || past ? <div className="pad"><Loading rows={2} /></div> : <>
            {failed && <div className="pad"><Banner tone="critical" live><b>{count(ids.filter((id) => rows[id] === undefined).length, "case")} could not be read.</b> {failed} <button type="button" className="link" onClick={() => setAgain(again + 1)}>Try again</button></Banner></div>}
            <ul className="list">{ids.map((id) => { const c = rows[id]; return (
              <li key={id} className="item"><div className="row between top wrap"><Link className="q grow link plain" to={`/cases/${id}`}>{c ? c.question || "The question was removed" : <>Case <span className="mono">{shortId(id)}</span></>}</Link>{c && can(me, "reviewer", "admin") && <Button size="sm" kind="primary" icon="eye" onClick={() => setPick(c)}>Say if it is right</Button>}</div>
                {c ? <div className="row wrap"><VerdictChip verdict={c.cause} sub={c.sub_cause} withheld={c.withheld} />{c.confidence != null && <Chip>Confidence {pct(c.confidence)}</Chip>}<span className="mono small faint">{shortId(id)}</span></div> : <p className="small faint">{c === null ? "It is not in the list of cases any more. Open it to see what is left." : "It could not be read just now."}</p>}</li>); })}</ul>
            <div style={{ padding: "12px 16px" }}><Pager page={page} pages={pages} total={queue.length} size={SIZE} onPage={setPage} /></div></>}</Glass>
        <Glass label="What slips through"><Head title="What slips through">Wrong verdicts that no person read.</Head><Escapes e={r.data.audit?.escapes} /></Glass></div>}
      {pick && <SecondLook c={pick} onClose={() => setPick(null)} done={() => { r.reload(); me.refresh?.(); }} refused={r.reload} />}
    </div>
  );
}
