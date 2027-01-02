import { useState } from "react";
import { Link } from "react-router-dom";
import { call, post, useApi } from "../api";
import { can, useMe } from "../App";
import { HeatGrid } from "../charts";
import { count, day, fig, num, person } from "../format";
import { Ask, Banner, Button, Chip, Empty, Field, Glass, Head, pending, Segmented, useKept, When } from "../ui";
import { words } from "../words";
import { PageHead, shortId, Table } from "./common";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export function Beliefs() {
  const r = useApi("/beliefs"), d = r.data;
  const head = <PageHead title="Belief gaps">Sometimes the answer is right and the expectation is not. This is where shared knowledge has a gap, by team and topic, never by person.</PageHead>;
  if (!d) return <div className="page">{head}{pending(r)}</div>;
  const cell = (t: string, p: string) => d.cells.find((c: any) => words(c.team) === t && words(c.topic) === p)?.count || 0;
  return (
    <div className="page">{head}
      <Banner icon="lock">{d.note} Groups of fewer than {d.floor} people are not shown{d.rounded_down_to ? `, and every count is rounded down to a multiple of ${d.rounded_down_to}` : ""}.</Banner>
      <Glass label="Belief gaps"><Head title="Where people expect another figure than the certified one">A stronger colour means more cases. A person reads every such verdict before an explanation is sent.</Head>
        {d.cells.length ? <HeatGrid rows={d.teams.map(words)} cols={d.topics.map(words)} cell={cell} rowLabel="Team" colLabel="topic" none={d.floor ? `Under ${d.floor}` : "Not shown"} /> : <Empty icon="belief">No gap is recorded for a group large enough to be shown.</Empty>}</Glass>
    </div>
  );
}

const SUMMED: Record<string, string> = { sum: "the sum", avg: "the average", count: "the count", max: "the highest", min: "the lowest", count_distinct: "the number of different values" };
/** One certified definition as the sentence of a ruling. */
const written = (m: any, x: any) => `${cap(m.metric ? m.label || words(m.metric) : "This figure")} means ${x.id}${x.measure ? `: ${x.aggregate ? `${SUMMED[x.aggregate] || words(x.aggregate)} of ` : ""}${x.measure}` : ""}${x.source ? ` from ${x.source}` : ""}.`;

/* A ruling: which definition holds. It decides nothing before it is approved. */
function Rule({ m, onClose, done }: { m: any; onClose: () => void; done: () => void }) {
  const [text, setText, forget] = useKept(`rule:${m.metric || m.cases[0]}`, ""), [wide, setWide] = useState(false), [from, setFrom] = useState(""), [until, setUntil] = useState("");
  const only = m.ruling_scope?.kind === "pattern", iso = (d: string) => (d ? new Date(d + "T00:00:00").toISOString() : null);
  return (
    <Ask title={`Which definition of ${m.label || words(m.metric)} holds`} go="Put it to an admin" icon="scale" keep={`ruling:${m.metric || m.cases[0]}`} ready={text.trim().length >= 10} onClose={onClose} wide
      send={async (reason) => {
        const r = only ? (await call(`/contested/${m.cases[0]}/decide`, { method: "POST", body: { decision: text.trim(), reason, expires_at: iso(until) } })).body : await post("/governance/rulings", { metric: m.metric, domain: wide ? null : m.domain, decision: text.trim(), reason, effective_from: iso(from), expires_at: iso(until) });
        forget(); done(); return r?.sentence || "Recorded. It decides nothing before it is approved."; }}>
      {m.ruling_scope?.sentence && <Banner tone={only ? "warning" : "info"}>{only && <b>Only this exact question is settled. </b>}{m.ruling_scope.sentence}</Banner>}
      {m.definitions.length > 1 && <fieldset className="choices"><legend>Choose one, or write your own below</legend>{m.definitions.map((x: any) => { const said = written(m, x); return (
        <label key={x.id}><input type="radio" name="definition" checked={text === said} onChange={() => setText(said)} /><span><b className="strong">{x.id}</b>{x.value != null ? <>, gives <b className="num">{fig(x.value)}</b></> : null}<br /><small className="muted">{[x.measure && `${x.aggregate ? `${SUMMED[x.aggregate] || words(x.aggregate)} of ` : ""}${x.measure}`, x.source && `from ${x.source}`].filter(Boolean).join(", ")}</small></span></label>); })}</fieldset>}
      {m.look_in && <Banner tone="warning" icon="search">{m.look_in}</Banner>}
      <Field label="The definition that holds from now on"><textarea className="textarea" value={text} onChange={(e) => setText(e.target.value)} placeholder="For example: net revenue is after refunds, from the certified table." rows={3} maxLength={4000} /></Field>
      <div className="grid cols-2" style={{ gap: 12 }}>{!only && <Field label="Holds from" hint="Empty: at once"><input className="input" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></Field>}<Field label="Holds until" hint="Empty: until replaced"><input className="input" type="date" value={until} onChange={(e) => setUntil(e.target.value)} /></Field></div>
        {!only && m.domain && <label className="row"><input type="checkbox" checked={wide} onChange={(e) => setWide(e.target.checked)} />For every subject area, not only {words(m.domain)}</label>}
    </Ask>
  );
}

/* A ruling that should no longer hold. The cases it settled stay as they are. */
function End({ id, onClose, done }: { id: string; onClose: () => void; done: () => void }) {
  return <Ask title="End this ruling" go="End it" icon="scale" keep={`end:${id}`} onClose={onClose} send={async (reason) => { const r = await post(`/governance/rulings/${id}/end`, { reason }); done(); return r?.sentence || "Ended."; }}>
    <p>It stops at once. Cases that are closed do not change.</p></Ask>;
}

export function Metrics() {
  const [over, setOver] = useState("");
  const me = useMe(), r = useApi("/governance/metrics"), d = r.data, [pick, setPick] = useState<any>(null), [show, setShow] = useState<"open" | "all">("open");
  const head = <PageHead title="Metric definitions" actions={d && <Segmented label="Which metrics" value={show} onChange={setShow} options={[{ value: "open", label: "Not settled" }, { value: "all", label: "All" }]} />}>When teams rate the same answer differently, neither the answer nor the data is wrong: the organization has two definitions. Arbiter does not pick one. Data governance rules, and admins approve the ruling.</PageHead>;
  if (!d) return <div className="page">{head}{pending(r)}</div>;
  const list = d.metrics.filter((m: any) => show === "all" || !m.ruling);
  return (
    <div className="page">{head}
      {list.length ? list.map((m: any) => (
        <Glass key={m.cases[0] || `${m.metric}:${m.domain}`} label={m.label || words(m.metric)} className="stack">
          <Head title={cap(m.label || words(m.metric))} aside={m.ruling ? <Chip tone="good" icon="check">Settled</Chip> : m.waiting ? <Chip tone="warning" icon="clock">Waits for an admin</Chip> : <Chip tone="warning" icon="scale">Waits for a ruling</Chip>}>{(m.domains || [m.domain]).filter(Boolean).length ? `${cap((m.domains || [m.domain]).filter(Boolean).map(words).join(", "))}. ` : ""}{count(m.case_count, "case")}, {num(m.open_cases)} open{m.last_seen ? <>. Last seen <When iso={m.last_seen} /></> : null}</Head>
          {m.ruling && <Banner tone="good" icon="scale"><b>{m.ruling.decision}</b> Since {day(m.ruling.effective_from || m.ruling.decided_at)}{m.ruling.expires_at ? `, until ${day(m.ruling.expires_at)}` : ""}{m.ruling.domain ? `, for ${words(m.ruling.domain)}` : ", for every subject area"}. {can(me, "admin") && <button type="button" className="link" onClick={() => setOver(m.ruling.precedent_id)}>End this ruling</button>}</Banner>}
          {m.questions_settled?.map((x: any) => <Banner key={x.case_id} tone="info" icon="scale"><b>{x.decision}</b> Settled for one exact question only, <When iso={x.decided_at} />{x.expires_at ? `, until ${day(x.expires_at)}` : ""}. {can(me, "admin") && <><button type="button" className="link" onClick={() => setOver(x.precedent_id)}>End this ruling</button>. </>}<Link className="link" to={`/cases/${x.case_id}`}>The case it was about</Link></Banner>)}
          {m.waiting && <Banner tone="warning" icon="clock"><b>{m.waiting.decision}</b> Proposed by {person(m.waiting.proposed_by)}, <When iso={m.waiting.created_at} />. <Link className="link" to="/learning">An admin decides on the learning page</Link></Banner>}
          <div className="grid cols-21" style={{ alignItems: "start" }}>
            <div><h3 style={{ marginBottom: 8 }}>{m.definitions_sentence || "The definitions"}</h3>
              {m.definitions.length > 0 && <Table label="Certified definitions" head={["The definition, and how it is worked out", { name: "Gives", r: true }, "Owner"]}>{m.definitions.map((x: any) => <tr key={x.id}><td style={{ overflowWrap: "anywhere" }}><b className="strong mono">{x.id}</b><div>{x.measure ? <>{x.aggregate ? `${cap(SUMMED[x.aggregate] || words(x.aggregate))} of ` : ""}<span className="mono">{x.measure}</span></> : <span className="faint">How it is worked out is not written down</span>}</div><div className="small faint">{x.source ? <>From <span className="mono">{x.source}</span></> : "Its table is not written down"}</div>{x.is_default && <div><Chip tone="accent">Used unless told otherwise</Chip></div>}</td><td className="r num">{x.value == null ? <span className="faint">Not worked out</span> : fig(x.value)}</td><td>{x.owner ? words(x.owner) : <span className="faint">Nobody named</span>}</td></tr>)}</Table>}</div>
            <div><h3 style={{ marginBottom: 8 }}>How teams rated it</h3>{m.teams.length > 0 && <ul className="list">{m.teams.map((t: any) => <li key={t.team} className="row between"><span>{cap(words(t.team))}</span><Chip tone={t.accepts && t.rejects ? "warning" : t.accepts ? "good" : "serious"}>{t.accepts && t.rejects ? "Both ways" : t.accepts ? "Accepts it" : "Rejects it"}</Chip></li>)}</ul>}<p className="small faint" style={{ marginTop: 6 }}>{m.teams_sentence}</p></div>
          </div>
          {m.look_in && !m.ruling && <Banner tone="warning" icon="search">{m.look_in}</Banner>}
          <div className="row between wrap"><details><summary>{count(m.case_count, "case")} about it</summary><p className="row wrap">{m.cases.map((c: string) => <Link key={c} className="link mono small" to={`/cases/${c}`}>{shortId(c)}</Link>)}{m.case_count > m.cases.length && <span className="small faint">and {num(m.case_count - m.cases.length)} more</span>}</p></details>
            {can(me, "governance", "admin") && !m.waiting && <Button kind={m.ruling || !m.ready ? "" : "primary"} icon="scale" onClick={() => setPick(m)}>{m.ruling ? "Rule again" : m.ready ? "Rule on it" : "Rule without them"}</Button>}</div>
        </Glass>)) : <Glass><Empty icon="scale">{show === "open" ? "Every metric with two definitions is settled." : "No metric has two definitions."}</Empty></Glass>}
      <p className="small faint">Teams with fewer than {d.floor} raters are not named.{d.some_withheld ? " Some metrics are left out: too few people asked." : ""}</p>
      {over && <End id={over} onClose={() => setOver("")} done={r.reload} />}
      {pick && <Rule m={pick} onClose={() => setPick(null)} done={r.reload} />}
    </div>
  );
}
