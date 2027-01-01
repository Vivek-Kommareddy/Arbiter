import { useSearchParams } from "react-router-dom";
import { Link } from "react-router-dom";
import { useApi } from "../api";
import { clock, fig, num, person } from "../format";
import { Empty, Glass, pageOf, Pager, pending, Pips, Stat, StateChip, usePast } from "../ui";
import { codes, say, words } from "../words";
import { PageHead, Table, teamName } from "./common";

const STATES: [string, string, string, string][] = [["awaiting_signoff", "Wait for sign-off", "desk", "var(--warning)"], ["notified", "Told", "recall", "var(--s1)"], ["acknowledged", "Read by the person", "check", "var(--good)"], ["corrected", "Recorded, nobody told", "info", "var(--s-neutral)"]];
export function Recalls() {
  const [q, setQ] = useSearchParams(), state = q.get("state") || "", page = pageOf(q);
  const r = useApi(`/recalls?page=${page}${state ? `&state=${state}` : ""}`), d = r.data;
  const set = (n: Record<string, string>, replace = false) => setQ(Object.fromEntries(Object.entries({ state, page: "1", ...n }).filter(([k, v]) => v && !(k === "page" && v === "1"))), { replace });
  const past = usePast(d, (p) => set({ page: String(p) }, true));
  const head = <PageHead title="Recall register">When a cause is confirmed, Arbiter finds every earlier answer that was wrong for the same reason. People who shared or scheduled one get a notice once its owner has signed it off. The rest are recorded here only.</PageHead>;
  if (!d || past) return <div className="page">{head}{pending({ ...r, data: null })}</div>;
  return (
    <div className="page">{head}
      <div className="grid cols-4">{STATES.map(([k, label, icon, color]) => <Stat key={k} label={label} value={d.counts[k] || 0} color={color} icon={icon} />)}</div>
      <Glass label="Recalled answers" className="stack">
        <div className="row between wrap"><select className="select" style={{ width: 280 }} aria-label="State" value={state} onChange={(e) => set({ state: e.target.value })}><option value="">Every state</option>{codes("recall_state").map((s) => <option key={s} value={s}>{say("recall_state", s)}{d.counts[s] ? ` (${num(d.counts[s])})` : ""}</option>)}</select></div>
        {d.recalls.length ? <>
          <Table stacks label="Recalled answers" head={["Question", { name: "It said", r: true }, "It should be", "Impact", "Signed off by", "State"]}>{d.recalls.map((x: any) => (
            <tr key={x.recall_id} role="row"><td role="cell" className="wide"><Link className="link plain" to={`/cases/${x.case_id}`}>{x.question || "The question was removed"}</Link><div className="small faint">{clock(x.answered_at)}{x.team ? `, ${teamName(x.team).toLowerCase()}` : ""}</div></td>
              <td role="cell" data-of="It said" className="r num"><span className={x.corrected_value == null ? undefined : "struck"}>{fig(x.wrong_value)}</span></td><td role="cell" data-of="It should be" className="wide"><div>{x.corrected_value != null && <b className="num">{fig(x.corrected_value)}</b>}{(x.sentence || x.corrected_value == null) && <div className="small faint">{x.sentence || say("recall_reason", x.reason || "unknown")}</div>}</div></td>
              <td role="cell" data-of="Impact"><Pips value={x.impact_tier} /></td><td role="cell" data-of="Signed off by">{x.signed_off_by ? person(x.signed_off_by) : <span className="faint">{x.state === "awaiting_signoff" ? "Nobody yet" : "Not needed"}</span>}</td><td role="cell"><StateChip kind="recall_state" state={x.state} /></td></tr>))}</Table>
          <Pager page={d.page} pages={d.pages} total={d.total} size={d.page_size} onPage={(p) => set({ page: String(p) })} noun="answer" /></>
          : <Empty icon="recall">{state ? "No answer is in this state." : "Nothing was recalled yet. A recall begins when a cause is confirmed and earlier answers share it. Notices leave only while sending is on."}</Empty>}
      </Glass>
    </div>
  );
}
