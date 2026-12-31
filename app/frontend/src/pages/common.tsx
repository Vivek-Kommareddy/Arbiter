import { ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { STATES, VERDICTS, when, words } from "../api";
import { BeforeAfter } from "../charts";
import { Chip, Icon, Pips, StateChip, VerdictChip } from "../ui";

export function PageHead({ title, children, actions }: { title: string; children?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="page-head">
      <div className="grow"><h1>{title}</h1>{children && <p>{children}</p>}</div>
      {actions && <div className="row wrap">{actions}</div>}
    </div>
  );
}

export const TRIGGER: Record<string, string> = { thumbs_down: "Thumbs down", silent_failure: "Silent failure", stated_expectation: "Stated expectation", sentinel: "Sentinel", recall: "Recall", planted: "Planted test", benchmark: "Benchmark" };

export function CaseItem({ c }: { c: any }) {
  const go = useNavigate();
  const color = c.cause ? VERDICTS[c.cause]?.color : "var(--s-neutral)";
  return (
    <button className="item" style={{ position: "relative", paddingLeft: 20, "--c": color } as any} onClick={() => go(`/cases/${c.case_id}`)}>
      <i className="bar" />
      <div className="row between">
        <span className="q">{c.question || "Question not available"}</span>
        <span className="row" style={{ flexShrink: 0 }}>
          {c.awaiting_approval ? <Chip tone="warning" icon="warn">{c.awaiting_approval} awaiting approval</Chip> : null}
          <StateChip state={c.state} />
        </span>
      </div>
      <div className="meta">
        <VerdictChip verdict={c.cause} sub={c.sub_cause} />
        <span>{TRIGGER[c.trigger] || words(c.trigger)}</span><span>·</span><span>{c.domain || "no domain"}</span><span>·</span>
        <span>team {words(c.team) || "–"}</span><span>·</span><span>{c.members} report{c.members === 1 ? "" : "s"}</span><span>·</span>
        <span>reach {c.reach}</span><span>·</span><span className="row" style={{ gap: 5 }}>impact <Pips value={c.impact} /></span><span>·</span>
        <span>priority <b className="num" style={{ color: "var(--ink)" }}>{c.priority?.toFixed(1)}</b></span><span>·</span><span>{when(c.updated_at)}</span>
        {c.reopened ? <Chip tone="serious" icon="undo">reopened</Chip> : null}{c.planted ? <Chip tone="accent">planted</Chip> : null}
      </div>
    </button>
  );
}

/* The lifecycle as a stream: one drop per state, filled up to where the case is. */
export function Lifecycle({ state, counts }: { state?: string; counts?: Record<string, number> }) {
  const at = state ? STATES.indexOf(state) : -1;
  return (
    <div className="flow" role="img" aria-label={state ? `Case state: ${state}` : "Cases in each state"}>
      {state && <i className="fill" style={{ width: `${(at / (STATES.length - 1)) * 89}%` }} />}
      {STATES.map((s, i) => (
        <div key={s} className={`node ${state ? (i < at ? "done" : i === at ? "now" : "") : counts?.[s] ? "done" : ""}`}>
          <div className="drop num">{counts ? counts[s] ?? 0 : i < at ? <Icon name="check" size={16} /> : i + 1}</div>
          <div className="name">{s}</div>
        </div>
      ))}
    </div>
  );
}

export function Proof({ proof }: { proof: any }) {
  if (!proof || !proof.status) return <div className="faint" style={{ fontSize: 12.5 }}>This fix type does not need a rerun proof.</div>;
  if (proof.status === "skipped" || !proof.failing) return <div className="row"><StateChip state="skipped" label={`Proof ${words(proof.status)}`} /><span className="faint" style={{ fontSize: 12.5 }}>{proof.reason || proof.detail || ""}</span></div>;
  return (
    <div className="stack" style={{ gap: 12 }}>
      <div className="row wrap"><StateChip state={proof.status === "passed" ? "passed" : "failed"} label={`Proof ${proof.status}`} />
        {proof.benchmark && <Chip tone={proof.benchmark.regressions ? "critical" : "good"} icon={proof.benchmark.regressions ? "x" : "check"}>{proof.benchmark.regressions} regression{proof.benchmark.regressions === 1 ? "" : "s"}</Chip>}
        <span className="faint" style={{ fontSize: 12 }}>cost {proof.cost} units</span></div>
      <BeforeAfter label="Questions that were failing" before={proof.failing.before_pass} after={proof.failing.after_pass} total={proof.failing.total} />
      {proof.benchmark && <BeforeAfter label="Living benchmark (must not get worse)" before={proof.benchmark.before_pass} after={proof.benchmark.after_pass} total={proof.benchmark.total} good={!proof.benchmark.regressions} />}
      {proof.caution && <div className="faint" style={{ fontSize: 12 }}>{proof.caution}</div>}
    </div>
  );
}

export const CHECK_NAME: Record<string, string> = { policy: "Admin policy allows auto", proof_passed: "Proof passed", confidence_met: "Confidence threshold met", undo_exists: "Undo exists and was rehearsed", first_attempt: "No earlier fix for this case failed", logged_like_a_person: "Logged like a person's approval" };
export function AutoChecks({ checks }: { checks: any[] }) {
  return (
    <div className="stack" style={{ gap: 6 }}>
      {(checks || []).map((c) => (
        <div key={c.name} className="row" style={{ alignItems: "flex-start", fontSize: 12.5 }}>
          <span style={{ color: c.ok ? "var(--good-ink)" : "var(--ink3)", flexShrink: 0, width: 18 }}><Icon name={c.ok ? "check" : "x"} size={16} /></span>
          <div><b style={{ fontWeight: 560 }}>{CHECK_NAME[c.name] || words(c.name)}</b> <span className="faint">{c.ok ? "met" : "not met"} · {c.detail}</span></div>
        </div>
      ))}
    </div>
  );
}
