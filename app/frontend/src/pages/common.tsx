import { ReactNode, useEffect } from "react";
import { Link } from "react-router-dom";
import { STATES, verdictColor } from "../api";
import { count, dec, day, num, pct, units } from "../format";
import { Chip, Icon, Pips, StateChip, VerdictChip, When } from "../ui";
import { agent, say, says, words } from "../words";

/** The top of a page: its one main heading, one or two sentences, and what can be done here. Names the window too. */
export function PageHead({ title, name, children, actions, under }: { title: string; name?: string; children?: ReactNode; actions?: ReactNode; under?: ReactNode }) {
  useEffect(() => { document.title = `${name || title} · Arbiter`; }, [title, name]);
  return (
    <div className="page-head">
      <div className="grow"><h1>{title}</h1>{children && <p>{children}</p>}{under && <div className="row wrap under">{under}</div>}</div>
      {actions && <div className="row wrap">{actions}</div>}
    </div>
  );
}

/** A table that scrolls inside its pane on a narrow window, and can be reached with the keyboard when it does.
    `stacks`: on a phone each row becomes a block of its own; the roles are written out because such a row is no table row to a reader. */
export function Table({ label, head, stacks, children }: { label: string; stacks?: boolean; head: (string | { name: string; r?: boolean; hide?: boolean; width?: number })[]; children: ReactNode }) {
  return (
    <div className="table" role="region" aria-label={`${label}, table`} tabIndex={0}><table role="table" className={stacks ? "stacks" : undefined}>
      <thead role="rowgroup"><tr role="row">{head.map((h, i) => { const c = typeof h === "string" ? { name: h } : h; return <th key={i} role="columnheader" scope="col" className={(c as any).r ? "r" : undefined} style={(c as any).width ? { width: (c as any).width } : undefined}>{(c as any).hide ? <span className="sr">{c.name}</span> : c.name}</th>; })}</tr></thead>
      <tbody role="rowgroup">{children}</tbody></table></div>
  );
}

export const shortId = (id?: string | null) => (id ? id.replace(/^[a-z]+_/, "").slice(0, 8) : "–");

/* A team too small to name comes as `a small team`. */
export const teamName = (t: string) => (/^a /.test(t) ? "A" + words(t).slice(1) : `Team ${words(t)}`);
export function CaseItem({ c, stale }: { c: any; stale?: boolean }) {
  const hidden = c.withheld === "small_group";
  return (
    <Link className="item edged" style={{ "--c": hidden ? "var(--s-neutral)" : verdictColor(c.cause) } as any} to={`/cases/${c.case_id}`}>
      <span className="row between top wrap"><span className="q grow">{c.question || "The question was removed when its time was up"}</span>
        <span className="row wrap">{c.awaiting_approval ? <Chip tone="warning" icon="desk">{count(c.awaiting_approval, "decision")} waiting</Chip> : null}<StateChip state={c.state} /></span></span>
      <span className="row wrap"><VerdictChip verdict={c.cause} sub={c.sub_cause} withheld={c.withheld} />{c.reopened ? <Chip tone="serious" icon="undo">Reopened{c.reopened > 1 ? ` ${c.reopened} times` : ""}</Chip> : null}{c.planted ? <Chip tone="accent" icon="target">Planted test</Chip> : null}{c.alike ? <Chip icon="region" title="The same metric with the same cause">{count(c.alike, "more case")} alike</Chip> : null}</span>
      <span className="meta">
        <span>{say("trigger", c.trigger)}</span><span>{c.domain ? words(c.domain) : "No subject area"}</span>{c.team ? <span>{teamName(c.team)}</span> : null}<span>{count(c.members, "report")}</span>
        {!hidden && c.reach != null && <span>Reach <b className="num">{c.reach}</b></span>}
        {!hidden && c.impact != null && <span className="row" style={{ gap: 5 }}>Impact <Pips value={c.impact} /></span>}
        {!hidden && c.priority != null && <span>Priority <b className="num">{dec(c.priority)}</b></span>}
        {c.updated_at || c.opened_at ? <span>{stale ? "Since " : ""}<When iso={c.updated_at || c.opened_at} /></span> : null}
      </span>
    </Link>
  );
}

/* The life of a case. For one case: filled as far as it has come. For all of them: how many stand at each step. */
export function Lifecycle({ state, counts }: { state?: string; counts?: Record<string, number> }) {
  const done = state === "settled", at = done ? STATES.length : state ? STATES.indexOf(state) : -1, n = STATES.length;
  return (
    <div className="flow-wrap" tabIndex={0} role="group" aria-label={state ? "Where this case is" : "Cases at each step"}>
      <ol className={`flow ${state ? "one" : ""}`} style={{ "--n": n } as any}>
        {state && at > 0 && <i className="fill" aria-hidden="true" style={{ width: `${(Math.min(at, n - 1) / n) * 100}%` }} />}
        {STATES.map((s, i) => (
          <li key={s} className={state ? (i < at ? "done" : i === at ? "now" : "") : counts?.[s] ? "done" : ""} aria-current={i === at ? "step" : undefined}>
            <span className={`drop num ${counts && !counts[s] ? "zero" : ""}`}>{counts ? counts[s] ?? 0 : i < at ? <Icon name="check" size={15} /> : i + 1}</span><span>{say("case_step", s)}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

const share = (v: any): number | null => (typeof v === "number" ? v : Array.isArray(v) && v[1] ? v[0] / v[1] : null);

/** What a rerun proof showed: the sentence first, then the range it was seen in. Takes the shape of the desk and the one stored with a fix. */
export function Proof({ proof, brief }: { proof: any; brief?: boolean }) {
  const p = proof?.status ? proof : null;
  if (!p || p.status === "none") return <p className="small faint">This kind of fix changes no behaviour, so there is nothing to ask again.</p>;
  const f = p.failing || {}, runs = f.runs || {};
  const before = p.before ?? share(runs.before), after = p.after ?? share(runs.after), low = p.gain_low ?? f.low, high = p.gain_high ?? f.high, gain = p.gain ?? f.gain;
  const b = p.benchmark ? { total: p.benchmark.total, before: p.benchmark.before ?? p.benchmark.before_pass, after: p.benchmark.after ?? p.benchmark.after_pass, regressions: p.benchmark.regressions, unclear: p.benchmark.unclear || 0, unsettled: p.benchmark.unsettled || 0 } : null;
  const open = b ? b.unclear + b.unsettled : 0;
  const questions = p.questions && !Array.isArray(p.questions) ? p.questions : f.total;
  return (
    <div className="stack">
      <div className="row wrap"><StateChip kind="proof" state={p.status} />{b && <Chip tone={b.regressions ? "critical" : open ? "warning" : "good"} icon={b.regressions ? "x" : open ? "info" : "check"}>{b.regressions ? `${count(b.regressions, "right answer")} got worse` : open ? `${num(open)} of ${num(b.total)} not settled` : "Nothing got worse"}</Chip>}</div>
      {(p.sentence || p.reason) && <p>{p.sentence || cap(p.reason) + "."}</p>}
      {(before != null || after != null) && <Range before={before} after={after} low={low} high={high} gain={gain} />}
      {!brief && <div className="meta">{questions ? <span>{count(questions, "question")} asked again</span> : null}{p.runs || runs.after?.[1] ? <span>{count(p.runs || runs.after?.[1], "run")} each way</span> : null}{b && b.after != null ? <span>Benchmark: {b.after} of {b.total} right with the fix{b.before != null ? `, ${b.before} without` : ""}</span> : null}{p.cost ? <span>Cost {units(p.cost)}</span> : null}</div>}
      {p.caution && <p className="small faint">{p.caution}</p>}
    </div>
  );
}
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** Right answers without and with the fix, and how large the gain may really be. */
function Range({ before, after, low, high, gain }: { before: number | null; after: number | null; low?: number | null; high?: number | null; gain?: number | null }) {
  const x = (v: number) => `${((v + 1) / 2) * 100}%`;
  return (
    <div className="stack tight">
      <dl className="sums"><div><dt>Right without the fix</dt><dd className="num">{pct(before)}</dd></div><div><dt>Right with the fix</dt><dd className="num">{pct(after)}</dd></div>{gain != null && <div><dt>Gain</dt><dd className="num">{gain > 0 ? "+" : ""}{Math.round(gain * 100)} points</dd></div>}</dl>
      {low != null && high != null && <>
        <div className="span" role="img" aria-label={`The gain is between ${Math.round(low * 100)} and ${Math.round(high * 100)} points`} style={{ "--c": low > 0 ? "var(--good)" : high < 0 ? "var(--critical)" : "var(--warning)" } as any}>
          <i className="axis-line" /><i className="range" style={{ left: x(low), width: `${Math.max(0.5, ((high - low) / 2) * 100)}%` }} /><i className="zero" style={{ left: "50%" }} />{gain != null && <i className="point" style={{ left: x(gain) }} />}</div>
        <div className="row between small faint"><span>worse</span><span>The real gain is likely between {Math.round(low * 100)} and {Math.round(high * 100)} points</span><span>better</span></div></>}
    </div>
  );
}

export function AutoChecks({ checks }: { checks: any[] }) {
  return <ul className="ticks">{(checks || []).map((c) => <li key={c.name} className={c.ok ? "yes" : "open"}><Icon name={c.ok ? "check" : "x"} /><span>{say("check", c.name)}<small>{c.ok ? "Met" : "Not met"}: {c.detail}</small></span></li>)}</ul>;
}

/** The sentences of a text that tells somebody something, each with whether it is true now. */
export function Claims({ claims }: { claims?: any[] }) {
  if (!claims?.length) return null;
  return <ul className="ticks">{claims.map((c, i) => <li key={i} className={c.true === true ? "yes" : c.true === false ? "no" : "open"}><Icon name={c.true === true ? "check" : c.true === false ? "x" : "info"} /><span>{c.sentence}<small>{c.true === true ? "True now" : c.true === false ? "Not true now" : "Nothing to check"}{c.why ? `: ${c.why}` : ""}</small></span></li>)}</ul>;
}

/** What a sent fix did in real use. */
export function Watch({ watch }: { watch: any }) {
  if (!watch) return null;
  const v = watch.verdict || (watch.helped === true ? "helped" : watch.helped === false ? "harmed" : "inconclusive");
  return <div className="stack tight"><div className="row wrap"><StateChip kind="watch" state={v} />{watch.final === false && <span className="small faint">The watch is not over</span>}</div>{watch.sentence && <p>{watch.sentence}</p>}{(watch.note || watch.reason) && !watch.sentence && <p className="small faint">{watch.note || watch.reason}</p>}
    {watch.before != null && watch.after != null && <div className="meta"><span>Failing before <b className="num">{pct(watch.before)}</b></span><span>after <b className="num">{pct(watch.after)}</b></span>{watch.control_before != null && <span>Other questions: {pct(watch.control_before)}, then {pct(watch.control_after)}</span>}{watch.other_fixes ? <span>{count(watch.other_fixes, "other fix", "other fixes")} at the same time</span> : null}</div>}</div>;
}

/** Who decided on a fix, why, and where it went. */
export function Decision({ f }: { f: any }) {
  if (!f.approver && !f.decided_by) return null;
  const withdrawn = /^withdrawn: /.test(f.reason || "");
  return (
    <dl className="kv">
      <dt>{withdrawn ? "Withdrawn by" : "Decided by"}</dt><dd>{withdrawn ? "Arbiter itself" : agent(f.approver || f.decided_by)}{f.mode === "auto" ? ", in auto mode" : ""}, <When iso={f.decided_at} /></dd>
      {f.reason && <><dt>Reason</dt><dd>{withdrawn ? cap(f.reason.slice(11)) : f.reason}</dd></>}
      {f.handed_off_at && <><dt>Sent</dt><dd><When iso={f.handed_off_at} /></dd></>}
      {f.handoff_ref && f.handoff_ref !== "interrupted" && <><dt>Reference</dt><dd className="mono">{f.handoff_ref}</dd></>}
      {f.watch_until && f.state === "watching" && <><dt>Watched until</dt><dd>{day(f.watch_until)}</dd></>}
    </dl>
  );
}
export { says };
