import { ReactNode, useState } from "react";
import { pct, words } from "../api";
import { Chip, Empty, Icon } from "../ui";
import "../depth.css";

/* The evidence dossier: what backs this verdict, in the order a reviewer asks about it.
   Everything here is built by the server from typed findings and recorded reruns (core/dossier.py). */

const fig = (v?: number | null) => (v == null ? "–" : Math.abs(v) >= 1000 || Number.isInteger(v) ? Math.round(v).toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 2 }));
const OUTCOME: Record<string, { tone: "good" | "critical" | "warning"; label: string; icon: string }> = {
  supports: { tone: "critical", label: "points to a cause", icon: "target" },
  refutes: { tone: "good", label: "ruled out", icon: "check" },
  inconclusive: { tone: "warning", label: "inconclusive", icon: "info" },
};
const KIND: Record<string, string> = { rewording: "Same question, other words", time_window: "Other time windows", segment: "Other segments", neighbor_metric: "Neighbouring metrics", original: "The original question" };

function Section({ n, title, aside, children }: { n: string; title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="ev-section">
      <header><span className="ev-n">{n}</span><h3>{title}</h3>{aside && <span className="ev-aside">{aside}</span>}</header>
      {children}
    </section>
  );
}

function Recompute({ r }: { r: any }) {
  const hi = Math.max(Math.abs(r.verified || 0), Math.abs(r.answered || 0), 1e-9);
  return (
    <div className="ev-recompute">
      <div className="ev-num"><span className="lab">Genie One answered</span><span className={`val num ${r.agrees ? "" : "bad"}`}>{fig(r.answered)}</span>
        <span className="ev-bar"><i style={{ width: `${(Math.abs(r.answered || 0) / hi) * 100}%`, background: r.agrees ? "var(--good)" : "var(--critical)" }} /></span></div>
      <div className="ev-num"><span className="lab">Recomputed from the certified route</span><span className="val num">{fig(r.verified)}</span>
        <span className="ev-bar"><i style={{ width: `${(Math.abs(r.verified || 0) / hi) * 100}%`, background: "var(--good)" }} /></span></div>
      <div className="ev-delta">
        <span className={`big num ${r.agrees ? "ok" : "bad"}`}>{r.difference == null ? (r.agrees ? "match" : "differs") : pct(r.difference, r.difference < 0.1 ? 1 : 0)}</span>
        <span className="faint">apart · tolerance {pct(r.tolerance ?? 0.02)}</span>
        <span className="faint">route: <span className="mono">{words(r.route)}</span>, without seeing the original SQL</span>
      </div>
    </div>
  );
}

function SqlCompare({ sql, statement }: { sql: any; statement?: string | null }) {
  const marks = sql.rows.filter((r: any) => r.match === false).map((r: any) => r.found).filter(Boolean) as string[];
  const parts = statement && marks.length ? statement.split(new RegExp(`(${marks.map((m) => m.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi")) : [statement || ""];
  return (
    <div className="stack" style={{ gap: 12 }}>
      {sql.rows.length ? (
        <table className="t ev-compare"><thead><tr><th>Part of the statement</th><th>Certified route</th><th>What ran</th><th style={{ width: 110 }} /></tr></thead><tbody>
          {sql.rows.map((r: any) => (
            <tr key={r.dimension} className={r.match === false ? "miss" : ""}><td>{r.label}</td><td className="mono">{words(r.expected) || <span className="faint">not set</span>}</td>
              <td className="mono">{r.found ? words(r.found) : <span className="faint">not found</span>}</td>
              <td>{r.match == null ? <Chip>not compared</Chip> : r.match ? <Chip tone="good" icon="check">matches</Chip> : <Chip tone="critical" icon="x">differs</Chip>}</td></tr>
          ))}</tbody></table>
      ) : <p className="faint" style={{ fontSize: 13 }}>The statement could not be compared part by part.</p>}
      <div className="row wrap faint" style={{ fontSize: 12 }}>
        <span>{sql.tables.length} table{sql.tables.length === 1 ? "" : "s"} read</span><span>·</span><span>{sql.joins ?? 0} join{sql.joins === 1 ? "" : "s"}</span><span>·</span>
        <span>{sql.filters ?? 0} filter{sql.filters === 1 ? "" : "s"}</span>{sql.aggregates?.length ? <><span>·</span><span>aggregates: <span className="mono">{sql.aggregates.join(", ")}</span></span></> : null}
      </div>
      {statement
        ? <pre className="draft mono ev-sql">{parts.map((p, i) => (marks.some((m) => m.toLowerCase() === p.toLowerCase()) ? <mark key={i}>{p}</mark> : p))}</pre>
        : <p className="faint" style={{ fontSize: 12 }}><Icon name="lock" size={13} /> The statement itself is shown to reviewers only.</p>}
    </div>
  );
}

function Reach({ reach }: { reach: any }) {
  const [open, setOpen] = useState(false);
  const shown = open ? reach.variants : reach.variants.slice(0, 8);
  return (
    <div className="stack" style={{ gap: 12 }}>
      <div className="ev-kinds">
        {reach.by_kind.map((k: any) => (
          <div key={k.kind} className="ev-kind"><div className="lab">{KIND[k.kind] || words(k.kind)}</div>
            <div className="dots">{Array.from({ length: k.tested }).map((_, i) => <i key={i} className={i < k.failed ? "bad" : "ok"} />)}</div>
            <div className="num faint" style={{ fontSize: 12 }}>{k.failed} of {k.tested} fail</div></div>
        ))}
      </div>
      <table className="t"><thead><tr><th>Question asked again</th><th>Kind</th><th className="r">Answered</th><th className="r">Expected</th><th className="r">Runs wrong</th></tr></thead><tbody>
        {shown.map((v: any, i: number) => (
          <tr key={i}><td>{v.question}</td><td className="faint">{words(v.kind)}</td><td className={`r num ${v.fails ? "ev-bad" : ""}`}>{fig(v.answer)}</td><td className="r num">{fig(v.expected)}</td>
            <td className="r num">{v.failed} of {v.runs}</td></tr>
        ))}</tbody></table>
      {reach.variants.length > 8 && <button className="ev-more" onClick={() => setOpen(!open)}>{open ? "Show fewer" : `Show all ${reach.variants.length} questions`}</button>}
      <p className="faint" style={{ fontSize: 12 }}>Each question is asked several times under a service identity and the majority counts, because Genie One's answers vary from run to run.</p>
    </div>
  );
}

export function EvidenceDossier({ ev, statement }: { ev: any; statement?: string | null }) {
  if (!ev) return <Empty>No evidence yet. The agents have not run on this case.</Empty>;
  const d = ev.decision;
  let n = 0;
  const next = () => String(++n).padStart(2, "0");
  return (
    <div className="ev">
      {d && (
        <div className="ev-verdictline">
          <div><div className="lab">Decided by</div><div className="mono">rule {d.rule}</div><div className="faint" style={{ fontSize: 12 }}>rules {d.rules_version}{d.precedents ? ` · ${d.precedents} precedent${d.precedents === 1 ? "" : "s"}` : ""}</div></div>
          <div><div className="lab">Rests on</div><div className="row wrap">{d.for.length ? d.for.map((s: string) => <Chip key={s} tone="good">{words(s.replace(".", ": "))}</Chip>) : <span className="faint">nothing named</span>}</div></div>
          <div><div className="lab">Weighs against</div><div className="row wrap">{d.against.length ? d.against.map((s: string) => <Chip key={s} tone="warning">{words(s.replace(".", ": "))}</Chip>) : <span className="faint">nothing on the board</span>}</div></div>
          <div><div className="lab">Reviewed</div>{d.reviewer ? <div><Chip tone={d.review_outcome === "overturned" ? "serious" : "good"}>{d.review_outcome}</Chip><div className="faint" style={{ fontSize: 12, marginTop: 4 }}>{d.review_reason}</div></div> : <span className="faint">by no person yet</span>}</div>
        </div>
      )}

      {ev.recompute && <Section n={next()} title="Was the answer wrong?" aside={ev.recompute.agrees ? "the figure is right" : "the figure is wrong"}><Recompute r={ev.recompute} /></Section>}

      {ev.sql && <Section n={next()} title="What did the SQL do?" aside={ev.sql.kind === "none" ? "follows the certified route" : `departs at the ${words(ev.sql.kind)}`}><SqlCompare sql={ev.sql} statement={statement} /></Section>}

      {ev.experiments.length > 0 && (
        <Section n={next()} title="What was tried, and what each trial showed" aside={`${ev.experiments.length} experiment${ev.experiments.length === 1 ? "" : "s"}`}>
          <ol className="ev-trials">
            {ev.experiments.map((e: any, i: number) => {
              const o = OUTCOME[e.outcome] || OUTCOME.inconclusive;
              return (
                <li key={i} className={e.outcome}><span className="dot" />
                  <div className="row between" style={{ alignItems: "flex-start", gap: 14 }}>
                    <div><div className="name">{e.label}{e.points_to ? <span className="faint"> · tests {words(e.points_to.replace("ai_wrong:", ""))}</span> : null}</div>
                      <div className="asks">{e.asks}</div><div className="says">{e.sentence}</div></div>
                    <Chip tone={o.tone}>{o.label}</Chip>
                  </div>
                </li>
              );
            })}
          </ol>
        </Section>
      )}

      {ev.sources.length > 0 && (
        <Section n={next()} title="Were the sources sound?">
          <div className="ev-sources">{ev.sources.map((s: any, i: number) => (
            <div key={i} className={`ev-source ${s.healthy ? "ok" : "bad"}`}><Icon name="db" size={15} /><span className="mono">{s.asset}</span>
              <span className="faint">{s.healthy ? "fresh and unchanged when the answer was given" : s.check === "freshness" ? `stale: loaded ${fig(s.age_hours)} hours earlier` : s.check === "changed_just_before" ? `changed ${fig(s.age_hours)} hours before the answer` : s.check === "quality" || !s.check ? "failed a quality check" : `failed a check: ${words(s.check)}`}</span></div>
          ))}</div>
        </Section>
      )}

      {ev.reach && <Section n={next()} title="How far does it reach?" aside={`${ev.reach.failed} of ${ev.reach.tested} related questions fail`}><Reach reach={ev.reach} /></Section>}

      {(ev.impact || ev.expectation || ev.split) && (
        <Section n={next()} title="Who relied on it, and what did they expect?">
          <div className="ev-facts">
            {ev.impact && <div><div className="lab">Use of the answer</div><div className="row wrap">
              <Chip>{ev.impact.similar_turns} similar question{ev.impact.similar_turns === 1 ? "" : "s"}</Chip><Chip>{ev.impact.follow_ups} follow-up{ev.impact.follow_ups === 1 ? "" : "s"}</Chip>
              {ev.impact.shared && <Chip tone="serious">shared</Chip>}{ev.impact.scheduled && <Chip tone="serious">scheduled</Chip>}{ev.impact.artifact && <Chip tone="serious">saved</Chip>}{ev.impact.notified && <Chip tone="serious">sent as a notification</Chip>}</div></div>}
            {ev.expectation && <div><div className="lab">The person expected</div><div>a {words(ev.expectation.direction)} figure{ev.expectation.expected_value != null ? <>, about <b className="num">{fig(ev.expectation.expected_value)}</b></> : null}</div></div>}
            {ev.split && <div><div className="lab">Ratings</div><div>{ev.split.ratings} ratings, split {ev.split.follows_team_lines ? "along team lines" : "but not along team lines"}</div></div>}
          </div>
        </Section>
      )}

      {ev.debate?.length > 0 && (
        <Section n={next()} title="Where the agents disagreed" aside={`${ev.debate.length} objection${ev.debate.length === 1 ? "" : "s"}`}>
          <div className="ev-debate">{ev.debate.map((x: any, i: number) => (
            <div key={i} className={x.outcome}>
              <p><b>{x.sender}</b> to {x.recipient}: {x.asks}</p>
              <p className="reply"><b>{x.recipient}</b>: {x.answers}</p>
            </div>
          ))}</div>
        </Section>
      )}

      {d && d.belief.length > 0 && (
        <Section n={next()} title="What else could it have been?" aside={`${d.steps} belief updates`}>
          <div className="ev-belief">{d.belief.map((b: any) => (
            <div key={b.hypothesis} className="row"><span className="h">{b.hypothesis === "no_fault" ? "Nobody at fault" : words(b.hypothesis.replace("ai_wrong:", "AI: "))}</span>
              <span className="track"><i style={{ width: `${Math.max(0.5, b.p * 100)}%` }} /></span><span className="num">{pct(b.p, b.p < 0.1 ? 1 : 0)}</span></div>
          ))}</div>
          <p className="faint" style={{ fontSize: 12, marginTop: 8 }}>Belief orders the work and flags disagreement. It never issues the verdict: fixed rules do.{d.earlier.length ? ` This case was decided ${d.earlier.length + 1} times; the earlier verdicts are in the activity record.` : ""}</p>
        </Section>
      )}

      <Section n={next()} title="What every agent stated" aside={`${ev.statements.length} findings · ${ev.cost.reruns} reruns · ${ev.cost.findings + ev.cost.rerun_cost > 0 ? (ev.cost.findings + ev.cost.rerun_cost).toFixed(2) + " cost units" : "no cost"}`}>
        <div className="ev-statements">{ev.statements.map((s: any, i: number) => (
          <div key={i} className={`ev-st ${s.stance}`}><span className="ev-who">{words(s.agent)}</span><span className="what">{s.sentence}</span>
            <span className="conf num">{pct(s.confidence)}</span></div>
        ))}</div>
      </Section>

      {ev.gaps.length > 0 && (
        <Section n={next()} title="What this evidence does not show">
          <ul className="ev-gaps">{ev.gaps.map((g: string, i: number) => <li key={i}>{g}</li>)}</ul>
        </Section>
      )}
    </div>
  );
}
