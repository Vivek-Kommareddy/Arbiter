import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { post, useApi } from "../api";
import { useMe } from "../App";
import { RangeBar } from "../charts";
import { clock, count, day, exactly, fig, figure, hours, num, pct } from "../format";
import { Coded, Ask, Button, Chip, Empty, Field, Glass, Head, Pager, pending, StateChip, usePast, useToast, When } from "../ui";
import { say, words } from "../words";
import { CaseItem, PageHead } from "./common";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
export const trustColor = (v: number) => (v < 0.6 ? "var(--critical)" : v < 0.75 ? "var(--warning)" : "var(--good)");

export function Inbox() {
  const r = useApi("/inbox"), d = r.data, [q, setQ] = useSearchParams(), [page, setPage] = useState(1), [more, setMore] = useState(false);
  const own = d?.owners?.find((o: any) => o.owner === q.get("owner")) || d?.owners?.[0], pages = Math.ceil((own?.cases?.length || 0) / 15);
  usePast(own && { page, pages }, setPage);
  const head = <PageHead title="Owner inbox">What each team that owns tables needs to know: their tables, the cases against them and the reports sent to them.</PageHead>;
  if (!d) return <div className="page">{head}{pending(r)}</div>;
  if (!d.owners.length) return <div className="page">{head}<Glass><Empty icon="inbox">Nothing waits for any owner.</Empty></Glass></div>;
  const cur = own, dig = d.digest?.owners.find((o: any) => o.owner === cur.owner), size = 15, cases = cur.cases.slice((page - 1) * size, page * size);
  return (
    <div className="page">{head}
      <Glass label="Owner" className="stack">
        <Field label="Owner"><select className="select" style={{ maxWidth: 360 }} value={cur.owner} onChange={(e) => { setQ({ owner: e.target.value }); setPage(1); setMore(false); }}>{d.owners.map((o: any) => <option key={o.owner} value={o.owner}>{cap(words(o.owner))}: {count(o.case_count ?? o.cases.length, "case")}</option>)}</select></Field>
        {dig && <div><h2 style={{ marginBottom: 10 }}>The nightly report of {day(d.digest.date)}</h2><p className="small faint" style={{ marginBottom: 10 }}>What happened in the 24 hours before it. It counts the cases of this team, the list below the cases about its tables, so the two can differ.</p><dl className="sums"><div><dt>Opened</dt><dd className="num">{num(dig.opened)}</dd></div><div><dt>Closed</dt><dd className="num">{num(dig.closed)}</dd></div><div><dt>Wait for a reviewer</dt><dd className="num">{num(dig.waiting_review)}</dd></div><div><dt>Open then</dt><dd className="num">{num(dig.open)}</dd></div></dl></div>}
      </Glass>
      <div className="grid cols-21">
        <Glass label="Cases" pad={false}><div style={{ padding: "20px 22px 4px" }}><Head title="Cases against these tables" /></div>{cases.length ? <><div className="list">{cases.map((c: any) => <CaseItem key={c.case_id} c={c} />)}</div><div style={{ padding: "12px 16px" }}><Pager page={page} pages={pages} total={cur.cases.length} size={size} onPage={setPage} />{cur.case_count > cur.cases.length && <p className="small faint">These are the {num(cur.cases.length)} that weigh most, of {num(cur.case_count)}.</p>}</div></> : <Empty icon="check">No open case.</Empty>}</Glass>
        <div className="grid">
          <Glass label="Tables"><Head title="Tables and agents they own" />{cur.assets.length ? <ul className="stack">{cur.assets.map((a: any) => (
            <li key={a.asset} className="stack tight"><div className="row between"><span className="mono small">{a.asset}</span><b className="num">{pct(a.trust, 0)}</b></div><RangeBar value={a.trust} low={a.low} high={a.high} color={trustColor(a.trust)} /><span className="small faint">{cap(words(a.type))}, {count(a.volume, "observation")}{a.fresh == null ? "" : a.fresh ? ", fresh" : `, ${hours(a.age_hours)} old: out of date`}</span></li>))}</ul> : <Empty>None has a score yet.</Empty>}</Glass>
          <Glass label="Reports"><Head title="Reports sent to them" aside={num(cur.incident_count ?? cur.incidents.length)} />{cur.incidents.length ? <><ul className="list">{cur.incidents.slice(0, more ? 60 : 8).map((i: any) => <li key={i.fix_id} style={{ padding: "9px 0" }} className="stack tight"><Link className="link plain" to={`/desk/${i.fix_id}`}><Coded>{i.title}</Coded></Link><span className="row wrap"><StateChip kind="fix_state" state={i.state} /><span className="small faint"><When iso={i.created_at} /></span></span></li>)}</ul>{cur.incidents.length > 8 && <button type="button" className="link" onClick={() => setMore(!more)}>{more ? "Show fewer" : cur.incidents.length > 60 ? "Show the latest 60" : `Show all ${cur.incidents.length}`}</button>}</> : <Empty>None.</Empty>}</Glass>
        </div>
      </div>
    </div>
  );
}

const MOST = 1e15;      // the server keeps nothing larger
/* What became of a person's own feedback. They cannot reply in Genie One: nobody would read it. They can say here that
   the answer is still wrong, in three choices and no free text. */
function StillWrong({ f, about, onClose, done }: { f: any; about: string[]; onClose: () => void; done: () => void }) {
  const [what, setWhat] = useState(""), [dir, setDir] = useState(""), [value, setValue] = useState("");
  const typed = value.trim() !== "", n = figure(value), no = typed && (n == null || Math.abs(n) > MOST);
  return (
    <Ask title="It is still wrong" go="Tell Arbiter" icon="send" reason={false} keep={`still:${f.turn_id}`} ready={!!what && !no} onClose={onClose}
      send={async () => { await post(`/my-feedback/${f.turn_id}/still-wrong`, { about: what, direction: dir || null, expected_value: n }); done(); return `Thank you. The case is open again and a person reads it.${n == null ? "" : ` You said the right figure is about ${exactly(n)}.`}`; }}>
      <p className="muted">{f.question}</p>
      <fieldset className="choices"><legend>What is wrong with it</legend>{about.map((a) => <label key={a}><input type="radio" name="about" checked={what === a} onChange={() => setWhat(a)} /><span>{say("still_wrong", a)}</span></label>)}</fieldset>
      <div className="grid cols-2" style={{ gap: 12 }}><Field label="The right figure is" hint="If you know"><select className="select" value={dir} onChange={(e) => setDir(e.target.value)}><option value="">I do not know</option><option value="higher">Higher</option><option value="lower">Lower</option></select></Field>
        <Field label="About" hint={no ? "Write one plain figure" : "If you know"}><input className="input num" inputMode="decimal" value={value} aria-invalid={no || undefined} onChange={(e) => setValue(e.target.value)} placeholder="1,200.50" /></Field></div>
      <p className="small" role="status">{no ? <span className="bad">That is not a figure Arbiter can read. Write it in digits only, such as 1,200.50.</span> : n != null ? <>Arbiter reads this as <b className="num strong">{exactly(n)}</b>.</> : null}</p>
    </Ask>
  );
}

const TONE: Record<string, any> = { fixed: "good", thanks: "good", answer_was_right: "accent", with_person: "warning", table_was_wrong: "serious", not_settled: "warning", wrong_again: "warning", known_before: "warning", not_fixed: "warning" };
export function MyFeedback() {
  const r = useApi("/my-feedback"), d = r.data, me = useMe(), toast = useToast(), [pick, setPick] = useState<any>(null);
  const staff = me.roles.length > 0;
  const head = <PageHead title="My feedback">What became of every thumb you gave. Only you can see this page.</PageHead>;
  if (!d) return <div className="page">{head}{pending(r)}</div>;
  const seen = async (id: string) => { try { await post(`/recalls/${id}/acknowledge`); toast("Thank you. Marked as read."); r.reload(); } catch (e: any) { toast(e.message, "critical"); } };
  const plain = (f: any) => f.status === "thanks" && !f.reply && !f.may_say_still_wrong && !f.still_wrong && !f.note, ups: any[] = d.feedback.filter(plain), rest: any[] = d.feedback.filter((f: any) => !plain(f));
  return (
    <div className="page">{head}
      {d.recalls.map((x: any) => (
        <Glass key={x.recall_id} label="A wrong answer you received" className="stack recall">
          <Head title="An answer you received was wrong" aside={x.state === "notified" ? <Button size="sm" icon="check" onClick={() => seen(x.recall_id)}>I have read this</Button> : <StateChip kind="recall_state" state={x.state} />}>{x.question || "The question was removed when its time was up."}{x.notified_at ? <> Told <When iso={x.notified_at} />.</> : null}</Head>
          <div className="row wrap" style={{ gap: 28 }}>{x.wrong_value != null && <div><span className="lab">It said</span><div className={x.corrected_value == null ? "big num" : "big num struck"}>{fig(x.wrong_value)}</div></div>}{x.corrected_value != null && <div><span className="lab">It should be</span><div className="big num">{fig(x.corrected_value)}</div></div>}</div>
          {x.sentence && <p><Coded>{x.sentence}</Coded></p>}
        </Glass>))}
      {d.feedback.length ? rest.map((f: any) => (
        <Glass key={f.turn_id} label={f.question || "Your feedback"} className="stack">
          <Head title={f.question || "The question was removed when its time was up"} aside={<Chip tone={f.thumb === "down" ? "serious" : "good"} icon={f.thumb === "down" ? "thumbDown" : "check"}>You gave a thumbs {f.thumb}</Chip>}>{clock(f.time)}</Head>
          <div className="row top"><Chip tone={TONE[f.status] || "accent"}>{say("feedback", f.status || f.state)}</Chip><div className="grow">{f.sentence && <p>{f.sentence}</p>}{f.next && <p className="muted small">{f.next}</p>}</div></div>
          {f.reply && <div><span className="lab">What was sent to you{f.reply_at ? <>, <When iso={f.reply_at} /></> : null}</span><div className="draft" style={{ marginTop: 6 }}>{f.reply}</div></div>}
          {f.note && <p className="muted small">{f.note}</p>}
          {(f.may_say_still_wrong || f.still_wrong || (staff && f.case_id)) && <div className="row wrap">{f.may_say_still_wrong && <Button icon="undo" onClick={() => setPick(f)}>{f.status === "question_for_you" ? "Answer it" : "It is still wrong"}</Button>}{f.still_wrong && <span className="small faint">You said it is still wrong{f.still_wrong.about ? `: ${say("still_wrong", f.still_wrong.about).toLowerCase()}` : ""}{f.still_wrong.expected_value != null ? `. The right figure is about ${exactly(f.still_wrong.expected_value)}` : ""}.</span>}{staff && f.case_id && <Link className="link" to={`/cases/${f.case_id}`}>Open the case</Link>}</div>}
        </Glass>)) : <Glass><Empty icon="me">You have not rated an answer yet. A thumbs-down in Genie One is followed up here.</Empty></Glass>}
      {ups.length > 0 && <Glass label="Answers you gave a thumbs up" className="stack">
        <Head title="Answers you gave a thumbs up" aside={<Chip tone="good" icon="check">{num(ups.length)}</Chip>}>Thank you for telling us.</Head>
        <ul className="list thanks">{ups.map((f: any) => <li key={f.turn_id} className="row between"><span>{f.question || "The question was removed when its time was up"}</span><span className="faint small nowrap">{clock(f.time)}</span></li>)}</ul></Glass>}
      {pick && <StillWrong f={pick} about={d.about || []} onClose={() => setPick(null)} done={r.reload} />}
    </div>
  );
}
