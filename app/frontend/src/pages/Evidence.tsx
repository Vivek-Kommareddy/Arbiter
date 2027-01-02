import { Fragment, ReactNode, useState } from "react";
import { count, fig, long, num, pct, units } from "../format";
import { Coded, Banner, Chip, Empty, Icon } from "../ui";
import { agent, cause, say, says, words } from "../words";
import { Table } from "./common";

const up = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
/* The evidence behind a verdict, in the order a reviewer asks about it. All of it is built by the server from typed
   findings and recorded reruns. What could not be read or checked is said to be so: it is never a match and never a zero. */

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const Section = ({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) =>
  <section className="ev-section"><header><h3>{title}</h3>{aside && <span className="ev-aside">{aside}</span>}</header>{children}</section>;

/* ---------- the figure, and what the gap is made of ---------- */
const PART_COLOR = ["var(--s1)", "var(--s4)", "var(--s5)", "var(--s3)", "var(--s7)", "var(--s2)"];
function Figure({ r, gap }: { r: any; gap: any }) {
  const parts: any[] = gap?.parts || [], whole = parts.reduce((s, p) => s + Math.abs(p.value || 0), 0) + Math.abs(gap?.unexplained || 0);
  return (
    <div className="stack">
      {r && <div className="pair">
        <div><span className="lab">Genie One answered</span><div className={`val num ${r.agrees ? "" : "bad"}`}>{fig(r.answered)}</div></div>
        <div><span className="lab">Worked out from the certified tables</span><div className="val num">{fig(r.verified)}</div></div>
        <div className="apart"><span className="lab">Apart</span><div className="big num">{r.difference == null ? (r.agrees ? "They match" : "They differ") : pct(r.difference)}</div><span className="small faint">Up to {pct(r.tolerance ?? 0.02)} counts as the same</span></div>
      </div>}
      {gap && whole > 0 && <div className="stack tight">
        <span className="lab">What the gap of {fig(Math.abs(gap.difference))} is made of</span>
        <div className="gapbar" role="img" aria-label={parts.map((p) => `${say("gap_part", p.part)} ${pct(p.share)}`).join(", ")}>
          {parts.map((p, i) => <i key={p.part} style={{ flex: Math.abs(p.value || 0) / whole, "--c": PART_COLOR[i % 6] } as any} />)}
          {gap.unexplained ? <i style={{ flex: Math.abs(gap.unexplained) / whole, "--c": "var(--s-neutral)" } as any} /> : null}</div>
        <ul className="list">{parts.map((p, i) => <li key={p.part} className="row between top"><span className="row top"><i className="dot-key" style={{ background: PART_COLOR[i % 6] }} /><span><b className="strong">{say("gap_part", p.part)}</b><br /><span className="small muted">{p.sentence}</span></span></span><span className="num nowrap">{fig(p.value)} <span className="faint">({pct(p.share)})</span></span></li>)}
          {gap.unexplained ? <li className="row between"><span className="row"><i className="dot-key" style={{ background: "var(--s-neutral)" }} />Not explained by any part that was tried</span><span className="num">{fig(gap.unexplained)}</span></li> : null}</ul>
      </div>}
    </div>
  );
}

/* ---------- the SQL, part by part ---------- */
/* A long name breaks after a dot, a dash or a blank, never inside a word. */
const value = (v: any): ReactNode => (v == null || v === "" ? null : (Array.isArray(v) ? v.join(", ") : String(v)).split(/(?<=[._:])/).map((x, i) => <Fragment key={i}>{i > 0 && <wbr />}{/^[\d-]+( to [\d-]+)?$/.test(x) ? x.split(" ").map((d, k) => <Fragment key={k}>{k > 0 && " "}<span className="nowrap">{d}</span></Fragment>) : x}</Fragment>));
function Statement({ parts, sql, statement }: { parts: any[]; sql: any; statement?: string | null }) {
  const rows = parts?.length ? parts : (sql?.rows || []).map((r: any) => ({ part: r.dimension, label: r.label, expected: r.expected, found: r.found, outcome: r.match == null ? "cannot_tell" : r.match ? "same" : "different" }));
  const marks = rows.filter((r: any) => r.outcome === "different" && r.found).map((r: any) => String(r.found)), unread = rows.filter((r: any) => r.outcome === "cannot_tell").length;
  const bits = statement && marks.length ? statement.split(new RegExp(`(${marks.map((m: string) => m.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi")) : [statement || ""];
  return (
    <div className="stack">
      {rows.length ? <Table stacks label="The SQL compared with the certified definition" head={["Part", "Certified definition", "What ran", "Compared"]}>{rows.map((r: any, i: number) => (
        <tr key={i} role="row" className={r.outcome === "different" ? "differs" : r.outcome === "cannot_tell" ? "unread" : ""}>
          <td role="cell" className="strong">{r.label || say("sql_part", r.part)}</td><td role="cell" className="mono" data-of="Certified">{value(r.expected) ?? <span className="faint">{r.outcome === "same" ? "None" : "Not set"}</span>}</td><td role="cell" className="mono" data-of="What ran">{r.outcome === "cannot_tell" ? <span className="faint">Not read</span> : value(r.found) ?? <span className="faint">None</span>}</td>
          <td role="cell">{r.outcome === "same" ? <Chip tone="good" icon="check">{say("sql_outcome", "same")}</Chip> : r.outcome === "different" ? <Chip tone="critical" icon="x">{r.relation ? up(say("sql_relation", r.relation)) : say("sql_outcome", "different")}</Chip> : <Chip icon="hidden">{say("sql_outcome", "cannot_tell")}</Chip>}{r.sentence && r.outcome === "different" && <div className="small faint" style={{ marginTop: 4 }}><Coded>{r.sentence}</Coded></div>}</td></tr>))}</Table>
        : <p className="muted">The statement could not be compared part by part.</p>}
      {unread > 0 && <p className="small faint">{cap(count(unread, "part"))} could not be read. That is neither a match nor a difference, and nothing was concluded from {unread === 1 ? "it" : "them"}.</p>}
      {sql && <div className="meta"><span>{count(sql.tables?.length || 0, "table")} read</span><span>{count(sql.joins ?? 0, "join")}</span><span>{count(sql.filters ?? 0, "filter")}</span>{sql.aggregates?.length ? <span>Worked out with <span className="mono">{sql.aggregates.join(", ")}</span></span> : null}</div>}
      {statement ? <pre className="draft mono sql short" tabIndex={0} aria-label="The SQL Genie One ran">{bits.map((p, i) => (marks.some((m: string) => m.toLowerCase() === p.toLowerCase()) ? <mark key={i}>{p}</mark> : p))}</pre>
        : <p className="small faint row"><Icon name="lock" size={14} />The statement itself is shown to reviewers only.</p>}
    </div>
  );
}

/* ---------- how far it reaches ---------- */
function Reach({ reach }: { reach: any }) {
  const [open, setOpen] = useState(false), shown = open ? reach.variants : reach.variants.slice(0, 6);
  return (
    <div className="stack">
      <dl className="sums">{reach.by_kind.map((k: any) => <div key={k.kind}><dt>{say("rows_kind", k.kind)}</dt><dd className="small">{num(k.failed)} of {num(k.tested)} fail</dd><div className="dots" aria-hidden="true">{Array.from({ length: Math.min(30, k.tested) }).map((_, i) => <i key={i} className={i < k.failed ? "bad" : ""} />)}</div></div>)}</dl>
      <Table label="The questions asked again" head={["Question asked again", { name: "Answered", r: true }, { name: "Expected", r: true }, { name: "Runs wrong", r: true }]}>{shown.map((v: any, i: number) => <tr key={i}><td>{v.question}</td><td className={`r num ${v.fails ? "bad" : ""}`}>{fig(v.answer)}</td><td className="r num">{fig(v.expected)}</td><td className="r num">{v.failed} of {v.runs}</td></tr>)}</Table>
      {reach.variants.length > 6 && <div><button type="button" className="link" onClick={() => setOpen(!open)}>{open ? "Show fewer" : `Show all ${reach.variants.length} questions`}</button></div>}
      <p className="small faint">Each question is asked several times under a service identity and the majority counts, because the answers of Genie One vary from run to run.</p>
    </div>
  );
}

const TRIAL: Record<string, { tone: "critical" | "good" | "warning"; label: string; icon: string }> = { supports: { tone: "critical", label: "Points to a cause", icon: "target" }, refutes: { tone: "good", label: "Ruled out", icon: "check" }, inconclusive: { tone: "warning", label: "Not settled", icon: "info" } };
/* Asking again points to no cause. It only says whether the failure can be seen a second time. */
const AGAIN: Record<string, { label: string }> = { supports: { label: "It fails again" }, refutes: { label: "It does not fail again" }, inconclusive: { label: "It fails some of the time" } };
const sound = (s: any) => s.healthy ? "Fresh and unchanged when the answer was given" : s.check === "freshness" ? `Out of date: loaded ${long(s.age_hours == null ? null : s.age_hours * 3600)} before the answer` : s.check === "changed_just_before" ? `Changed ${long(s.age_hours == null ? null : s.age_hours * 3600)} before the answer` : `Failed a check: ${s.check ? words(s.check) : "quality"}`;

/* The parts of the SQL that one agent found to be the same make one line. The table above shows each of them. */
function gathered(all: any[]) {
  const end = ": the same as in the certified route.", same = (s: any) => s.claim === "sql_part" && s.sentence.endsWith(end), rows = all.filter(same), part = (s: any) => s.sentence.slice(0, -end.length), low = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);
  return rows.length < 3 ? all : all.flatMap((s) => !same(s) ? [s] : s === rows[0] ? [{ ...s, confidence: Math.min(...rows.map((r) => r.confidence)), sentence: `${[part(s), ...rows.slice(1, -1).map((r) => low(part(r)))].join(", ")} and ${low(part(rows[rows.length - 1]))}: the same as in the certified route.` }] : []);
}

export function EvidenceDossier({ ev, statement }: { ev: any; statement?: string | null }) {
  if (!ev) return <Empty icon="search">Nothing has been found yet. The agents have not worked on this case.</Empty>;
  const d = ev.decision, spent = (ev.cost?.findings || 0) + (ev.cost?.rerun_cost || 0), statements: any[] = ev.statements || [], told = gathered(statements);
  const kinds = ev.sql_parts?.length ? [...new Set<string>(ev.sql_parts.filter((p: any) => p.outcome === "different").map((p: any) => says("sql_part", p.part)))] : ev.sql && ev.sql.kind !== "none" ? [says("sql_part", ev.sql.kind)] : [];
  /* A check against a table that was wrong itself shows only that the answer was read from it. */
  const sick = (ev.sources || []).filter((s: any) => !s.healthy && s.material !== "no").map((s: any) => s.check || "other")[0] as string | undefined;
  return (
    <div className="ev">
      {ev.visibility && ev.visibility.state !== "full" && <Banner tone="info" icon="hidden">{ev.visibility.sentence}</Banner>}
      {(ev.recompute || ev.gap) && <Section title="Was the answer wrong?" aside={ev.recompute ? (!ev.recompute.agrees ? "The figure is wrong" : sick ? "It matches what the table held" : "The figure is right") : undefined}><Figure r={ev.recompute} gap={ev.gap} />{ev.recompute?.agrees && sick && <p className="muted" style={{ marginTop: 12 }}>It matches what the table held. The table was {sick === "freshness" ? "out of date" : "not sound"}, so this does not show that the figure is right.</p>}</Section>}
      {(ev.sql || ev.sql_parts?.length > 0) && <Section title="What did the SQL do?" aside={kinds.length ? `Departs in: ${kinds.join(", ")}` : "No difference was found"}><Statement parts={ev.sql_parts} sql={ev.sql} statement={statement} /></Section>}
      {ev.experiments?.length > 0 && <Section title="What was tried" aside={count(ev.experiments.length, "test")}>
        <ol className="trials">{ev.experiments.map((e: any, i: number) => { const o = { ...(TRIAL[e.outcome] || TRIAL.inconclusive), ...(e.name === "baseline" ? AGAIN[e.outcome] : null) }; return (
          <li key={i}><div><b className="strong">{e.label || say("experiment", e.name)}</b>{e.points_to && <span className="faint small"> tests for: {says("cause", e.points_to.replace("ai_wrong:", ""))}</span>}<p className="muted small">{e.asks}</p><p><Coded>{e.sentence}</Coded></p></div><div><Chip tone={o.tone} icon={o.icon}>{o.label}</Chip></div></li>); })}</ol></Section>}
      {ev.sources?.length > 0 && <Section title="Were the tables sound?"><ul className="ticks">{ev.sources.map((s: any, i: number) => <li key={i} className={s.healthy ? "yes" : "no"}><Icon name={s.healthy ? "check" : "x"} /><span><span className="mono">{s.asset}</span><small>{sound(s)}</small></span></li>)}</ul></Section>}
      {ev.reach && <Section title="How far does it reach?" aside={`${num(ev.reach.failed)} of ${num(ev.reach.tested)} related questions fail`}><Reach reach={ev.reach} /></Section>}
      {(ev.impact || ev.expectation || ev.split) && <Section title="Who relied on it?">
        <dl className="kv">
          {ev.impact && <><dt>Use of the answer</dt><dd>{[count(ev.impact.similar_turns, "similar question"), count(ev.impact.follow_ups, "follow-up"), ev.impact.shared && "shared with others", ev.impact.scheduled && "runs on a schedule", ev.impact.artifact && "saved in a document", ev.impact.notified && "sent as a notification"].filter(Boolean).join(", ")}</dd></>}
          {ev.expectation?.direction === "none" ? <><dt>The person said next</dt><dd>Something about the {words(ev.expectation.about || "answer")}, and not which figure they expected</dd></> : ev.expectation && <><dt>The person expected</dt><dd>A {words(ev.expectation.direction)} figure{ev.expectation.expected_value != null ? <>, about <b className="num">{fig(ev.expectation.expected_value)}</b></> : null}</dd></>}
          {ev.split && <><dt>Ratings</dt><dd>{count(ev.split.ratings, "rating")}, {ev.split.follows_team_lines ? "divided by team" : "not divided by team"}</dd></>}
        </dl></Section>}
      {ev.debate?.length > 0 && <Section title="Where the agents disagreed" aside={count(ev.debate.length, "objection")}><ul className="list">{ev.debate.map((x: any, i: number) => <li key={i} style={{ padding: "9px 0" }}><p><b className="strong">{agent(x.sender)}</b> to {says("agent", x.recipient)}: <Coded>{x.asks}</Coded></p><p className="muted"><b className="strong">{agent(x.recipient)}</b>: <Coded>{x.answers}</Coded></p></li>)}</ul></Section>}
      {d?.belief?.length > 0 && <Section title="What else could it have been?" aside={count(d.steps, "step of evidence", "steps of evidence")}>
        <div className="beliefs">{d.belief.map((b: any) => <div key={b.hypothesis}><span>{cause(b.hypothesis)}</span><div className="meter" style={{ "--c": "var(--accent-deep)" } as any} aria-hidden="true"><i style={{ width: `${Math.max(0.5, b.p * 100)}%` }} /></div><span className="num">{pct(b.p)}</span></div>)}</div>
        <p className="small faint" style={{ marginTop: 10 }}>The belief decides which test comes next and warns when it disagrees. It never gives the verdict: fixed rules do.{d.earlier?.length ? ` This case was decided ${num(d.earlier.length + 1)} times.` : ""}</p></Section>}
      <Section title="What every agent stated" aside={`${count(statements.length, "finding")}, ${count(ev.cost?.reruns || 0, "rerun")}${spent ? `, ${units(spent)}` : ""}`}>
        <div>{told.map((s: any, i: number) => <div key={i} className={`said ${s.stance === "for" ? "for" : s.stance === "against" ? "against" : ""}`}><b>{agent(s.agent)}</b><span className="what"><Coded>{s.sentence}</Coded>{s.stance === "for" ? <span className="sr"> (the verdict rests on this)</span> : s.stance === "against" ? <span className="sr"> (this speaks against the verdict)</span> : null}</span><span className="num faint" title="How sure the agent is">{pct(s.confidence)}</span></div>)}</div>
        <p className="small faint" style={{ marginTop: 8 }}>Green at the left: the verdict rests on it. Amber: it speaks against the verdict.</p></Section>
      {ev.gaps?.length > 0 && <Section title="What this does not show"><ul className="ticks">{ev.gaps.map((g: string, i: number) => <li key={i} className="open"><Icon name="info" />{g}</li>)}</ul></Section>}
    </div>
  );
}
