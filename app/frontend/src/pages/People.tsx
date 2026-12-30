import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, clock, pct, useApi, VERDICTS, words } from "../api";
import { RangeBar } from "../charts";
import { Banner, Button, Chip, Empty, Glass, Loading, Problem, Segmented, StateChip, useToast } from "../ui";
import { CaseItem, PageHead } from "./common";

export function Inbox() {
  const { data, error, reload } = useApi("/inbox");
  const [owner, setOwner] = useState<string | null>(null);
  const go = useNavigate();
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  if (!data.owners.length) return <div className="page"><PageHead title="Owner inbox" /><Empty>No owner has anything waiting.</Empty></div>;
  const cur = data.owners.find((o: any) => o.owner === owner) || data.owners[0];
  const dig = data.digest.owners.find((o: any) => o.owner === cur.owner);
  return (
    <div className="page">
      <PageHead title="Owner inbox">What each owning team needs to know this morning: their assets, the cases against them and the incidents raised.</PageHead>
      <Segmented label="Owner" value={cur.owner} onChange={setOwner} options={data.owners.map((o: any) => ({ value: o.owner, label: `${words(o.owner)} (${o.cases.length})` }))} />
      {dig && <Glass><div className="row between wrap"><h2>Morning digest · {data.digest.date}</h2><div className="row wrap"><Chip>{dig.opened} opened in 24 h</Chip><Chip tone="good" icon="check">{dig.closed} closed</Chip><Chip tone="warning" icon="warn">{dig.waiting_review} waiting for review</Chip><Chip>{dig.open} open</Chip></div></div></Glass>}
      <div className="grid cols-12">
        <div className="grid" style={{ alignContent: "start" }}>
          <Glass><h2 style={{ marginBottom: 12 }}>Assets you own</h2>
            {cur.assets.length ? <div className="stack" style={{ gap: 12 }}>{cur.assets.map((a: any) => (
              <div key={a.asset}><div className="row between"><span className="mono" style={{ fontSize: 12, overflow: "hidden", textOverflow: "ellipsis" }}>{a.asset}</span><b className="num">{pct(a.trust)}</b></div>
                <div style={{ margin: "6px 0 4px" }}><RangeBar value={a.trust} low={a.low} high={a.high} color={a.trust < 0.6 ? "var(--critical)" : a.trust < 0.75 ? "var(--warning)" : "var(--good)"} /></div>
                <div className="faint" style={{ fontSize: 11.5 }}>{words(a.type)} · {a.volume} observations{a.fresh == null ? "" : a.fresh ? " · fresh" : ` · stale (${Math.round(a.age_hours)} h)`}</div></div>))}</div> : <Empty>No scored assets.</Empty>}
          </Glass>
          <Glass><h2 style={{ marginBottom: 12 }}>Data incidents</h2>
            {cur.incidents.length ? <div className="list">{cur.incidents.map((i: any) => <button key={i.fix_id} className="item" onClick={() => go(`/cases/${i.case_id}`)}><span className="q">{i.title}</span><span className="meta"><StateChip state={i.state} /><span>{clock(i.created_at)}</span></span></button>)}</div> : <Empty>No incident raised.</Empty>}
          </Glass>
        </div>
        <Glass><h2 style={{ marginBottom: 12 }}>Cases against your assets</h2>{cur.cases.length ? <div className="list">{cur.cases.slice(0, 30).map((c: any) => <CaseItem key={c.case_id} c={c} />)}</div> : <Empty>No open case.</Empty>}</Glass>
      </div>
    </div>
  );
}

export function MyFeedback() {
  const { data, error, reload } = useApi("/my-feedback");
  const go = useNavigate();
  const toast = useToast();
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  const ack = async (id: string) => { try { await api(`/recalls/${id}/acknowledge`, { method: "POST" }); toast("Thank you. Acknowledged."); reload(); } catch (e: any) { toast(e.message, "critical"); } };
  return (
    <div className="page">
      <PageHead title="My feedback">What happened to each thumb you gave. Only you can see this page.</PageHead>
      {data.recalls.map((r: any) => (
        <Banner key={r.recall_id} tone="warning" icon="recall"><b>An answer you received was wrong.</b> It said <span className="num" style={{ textDecoration: "line-through" }}>{r.wrong_value}</span>; the correct value is <b className="num">{r.corrected_value}</b>.
          {r.state === "notified" ? <button className="chip" style={{ marginLeft: 8 }} onClick={() => ack(r.recall_id)}>Acknowledge</button> : <Chip tone="good" icon="check">acknowledged</Chip>}</Banner>))}
      <Glass>
        {data.feedback.length ? <div className="list">{data.feedback.map((f: any) => (
          <div key={f.turn_id} className="item" style={{ cursor: f.case_id ? "pointer" : "default" }} onClick={() => f.case_id && go(`/cases/${f.case_id}`)}>
            <div className="row between"><span className="q">{f.question}</span><Chip tone={f.thumb === "down" ? "critical" : "good"} icon={f.thumb === "down" ? "thumbDown" : "check"}>thumbs {f.thumb}</Chip></div>
            <div className="meta"><span>{clock(f.time)}</span>{f.case_id ? <><span>·</span><StateChip state={f.state} />{f.verdict && <Chip color={VERDICTS[f.verdict]?.color}>{VERDICTS[f.verdict]?.label}</Chip>}</> : f.thumb === "down" ? <span>· being picked up</span> : <span>· thank you</span>}</div>
            {f.reply && <div className="draft" style={{ marginTop: 6 }}>{f.reply}</div>}
          </div>))}</div> : <Empty>You have not rated an answer yet. A thumbs-down in Genie One opens a case here.</Empty>}
      </Glass>
    </div>
  );
}
