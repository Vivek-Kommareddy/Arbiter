import { useEffect, useState } from "react";
import { useApi, VERDICTS, VERDICT_ORDER } from "../api";
import { Empty, Glass, Loading, Pager, Problem, Segmented, Switch } from "../ui";
import { CaseItem, PageHead } from "./common";

export function Cases() {
  const [state, setState] = useState("open");
  const [cause, setCause] = useState("");
  const [domain, setDomain] = useState("");
  const [q, setQ] = useState("");
  const [planted, setPlanted] = useState(false);
  const [page, setPage] = useState(1);
  const [typed, setTyped] = useState("");
  useEffect(() => { const t = setTimeout(() => setQ(typed), 250); return () => clearTimeout(t); }, [typed]);   // search runs in the store: wait for a pause in typing
  useEffect(() => setPage(1), [state, cause, domain, q, planted]);
  const qs = new URLSearchParams({ page: String(page), page_size: "50" });
  if (state !== "all") qs.set("state", state);
  if (cause) qs.set("cause", cause);
  if (domain) qs.set("domain", domain);
  if (q.trim()) qs.set("q", q.trim());
  if (planted) qs.set("planted", "true");
  const { data, error, reload } = useApi(`/cases?${qs}`);
  return (
    <div className="page">
      <PageHead title="Cases">One case per distinct problem. Reports of the same question join the same case, so the count is problems, not complaints.</PageHead>
      <Glass>
        <div className="row wrap">
          <Segmented label="State" value={state} onChange={setState} options={[{ value: "open", label: "Open" }, { value: "review", label: "Needs review" }, { value: "prove", label: "Proving" }, { value: "learn", label: "Closed and learned" }, { value: "all", label: "All" }]} />
          <select className="select" style={{ width: 210 }} value={cause} onChange={(e) => setCause(e.target.value)} aria-label="Verdict">
            <option value="">Any verdict</option>{VERDICT_ORDER.map((v) => <option key={v} value={v}>{VERDICTS[v].label}</option>)}
          </select>
          <select className="select" style={{ width: 170 }} value={domain} onChange={(e) => setDomain(e.target.value)} aria-label="Domain">
            <option value="">Any domain</option>{(data?.domains || []).map((d: string) => <option key={d}>{d}</option>)}
          </select>
          <input className="input grow" style={{ minWidth: 180, flex: 1 }} placeholder="Search questions or a case id" value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="Search" />
          <label className="row faint" style={{ fontSize: 12.5 }}><Switch on={planted} onChange={setPlanted} label="Show planted test cases" />Planted tests</label>
        </div>
      </Glass>
      {error && !data ? <Problem error={error} retry={reload} /> : !data ? <Loading /> : data.cases.length ? (
        <><Pager page={data.page} pages={data.pages} total={data.total} size={data.page_size} onPage={setPage} />
          <div className="list">{data.cases.map((c: any) => <CaseItem key={c.case_id} c={c} />)}</div>
          {data.pages > 1 && <Pager page={data.page} pages={data.pages} total={data.total} size={data.page_size} onPage={setPage} />}</>
      ) : <Empty>No case matches these filters.</Empty>}
    </div>
  );
}
