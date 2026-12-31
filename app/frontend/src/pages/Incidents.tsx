import { Fragment, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, clock, useApi, when, words } from "../api";
import { can, useMe } from "../App";
import { Banner, Button, Chip, Glass, Icon, Loading, Modal, Problem, ReasonBox, Segmented, Stat, StateChip, useToast } from "../ui";
import { PageHead } from "./common";
import "../enterprise.css";

const KIND: Record<string, string> = { set_aside: "Work set aside", send_failed: "Failed send", send_interrupted: "Interrupted send", send_stuck: "Unfinished send", agent_suspended: "Agent suspended",
  stop_switch: "Stop switch", safe_mode: "Safe mode", eval_regression: "Evaluation", intake: "Intake", service_target: "Service target", auto_suspended: "Auto mode", alert: "Alert",
  dependency_down: "Dependency down", invariant_broken: "Broken invariant", audit_chain_broken: "Audit log changed", approval_text_changed: "Approved text changed",
  restricted_read_volume: "Restricted reads", human_target_missed: "Waiting on people", one_person_mode: "One-person mode" };
const STATUS_TONE: Record<string, any> = { open: "critical", acknowledged: "warning", resolved: "good" };
const STATUS_ICON: Record<string, string> = { open: "warn", acknowledged: "user", resolved: "check" };

function span(from?: string | null, to?: string | null) {
  if (!from) return "–";
  const s = Math.max(0, ((to ? new Date(to).getTime() : Date.now()) - new Date(from).getTime()) / 1000);
  if (s < 90) return "under 2 min";
  if (s < 3600) return `${Math.round(s / 60)} min`;
  if (s < 86400 * 2) return `${(s / 3600).toFixed(s < 36000 ? 1 : 0)} h`;
  return `${Math.round(s / 86400)} d`;
}
const Severity = ({ s, live }: { s: string; live?: boolean }) => <span className={`ent-sev ${s} ${live ? "live" : ""}`}><i aria-hidden="true" />{s}</span>;
const Status = ({ s }: { s: string }) => <Chip tone={STATUS_TONE[s]} icon={STATUS_ICON[s]}>{s}</Chip>;
const affected = (i: any) => [i.cases ? `${i.cases} case${i.cases === 1 ? "" : "s"}` : "", i.fixes ? `${i.fixes} fix${i.fixes === 1 ? "" : "es"}` : "", i.agents?.length ? `${i.agents.join(", ")} agent` : ""].filter(Boolean).join(" · ");

/* ------------------------------------------------------------------ the list */
export function Incidents() {
  const [show, setShow] = useState<"active" | "resolved" | "all">("active");
  const [severity, setSeverity] = useState("");
  const [page, setPage] = useState(1);
  const go = useNavigate();
  const staff = can(useMe(), "reviewer", "approver", "governance", "admin");
  const query = `/incidents?page=${page}&page_size=25${show === "all" ? "" : `&status=${show}`}${severity ? `&severity=${severity}` : ""}`;
  const { data, error, reload } = useApi(staff ? query : null) as any;
  useEffect(() => { const t = setInterval(reload, 30000); return () => clearInterval(t); }, [reload]);      // an incident resolves by itself: keep the list honest
  if (!staff) return <div className="page ent-page"><PageHead title="Incidents">What is broken, who has it, and what to do.</PageHead><Banner tone="info" icon="lock"><b>Incidents are for Arbiter's staff.</b> You need the reviewer, approver, governance or admin role to see them.</Banner></div>;
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading rows={4} />;
  const c = data.counts, live = c.open + c.acknowledged, rows = data.incidents;
  const pick = (v: "active" | "resolved" | "all") => { setShow(v); setPage(1); };
  return (
    <div className="page ent-page">
      <PageHead title="Incidents" actions={<>
        <select className="select" style={{ width: "auto" }} aria-label="Severity" value={severity} onChange={(e) => { setSeverity(e.target.value); setPage(1); }}>
          <option value="">Every severity</option><option value="critical">Critical</option><option value="major">Major</option><option value="minor">Minor</option>
        </select>
        <Segmented label="Which incidents" value={show} onChange={pick} options={[{ value: "active", label: `Needs attention · ${live}` }, { value: "resolved", label: `Resolved · ${c.resolved}` }, { value: "all", label: "All" }]} />
      </>}>
        What is broken, who has it, and what to do. Each incident is worked out from the alerts, the activity log, the queue and the fixes on every read, so it opens when a problem appears and resolves by itself when the problem is gone. Nobody closes one by hand.
      </PageHead>

      <div className="grid cols-4">
        <Stat label="Open" value={c.open} sub={c.open ? "nobody has taken these yet" : "nothing waiting for an owner"} icon="warn" color={c.open ? "var(--critical)" : "var(--s-neutral)"} />
        <Stat label="Acknowledged" value={c.acknowledged} sub="a named person has it" icon="user" color={c.acknowledged ? "var(--warning)" : "var(--s-neutral)"} />
        <Stat label="Worst right now" value={data.worst ? <span style={{ textTransform: "capitalize" }}>{data.worst}</span> : "None"} sub={live ? `${data.by_severity.critical} critical · ${data.by_severity.major} major · ${data.by_severity.minor} minor` : "every condition is clear"} icon="gauge"
          color={data.worst === "critical" ? "var(--critical)" : data.worst === "major" ? "var(--serious)" : data.worst ? "var(--s-neutral)" : "var(--good)"} />
        <Stat label="Resolved" value={c.resolved} sub={`in the last ${data.window_days} days`} icon="check" color="var(--good)" />
      </div>

      {!live && show === "active" ? (
        <Glass>
          <div className="ent-ok">
            <div className="mark"><Icon name="check" /></div>
            <h2>Nothing is wrong</h2>
            <p>No case is set aside, no send has failed, no agent is suspended, intake is reading, the stop switch and safe mode are off, the last evaluation passed and every service target is met.
              {c.resolved ? ` ${c.resolved} incident${c.resolved === 1 ? "" : "s"} resolved in the last ${data.window_days} days.` : ""}</p>
            {c.resolved ? <Button size="sm" onClick={() => pick("resolved")}>See what was resolved</Button> : null}
          </div>
        </Glass>
      ) : !rows.length ? (
        <Glass><div className="empty">No incident matches these filters.</div></Glass>
      ) : (
        <Glass pad={false} style={{ padding: "14px 8px 6px" }}>
          <div className="ent-head" aria-hidden="true"><span>Severity</span><span>Incident</span><span>Status</span><span className="wide">Owner</span><span className="wide">Age</span><span /></div>
          <div className="ent-rows">
            {rows.map((i: any) => (
              <button key={i.id} className={`ent-row ${i.severity} ${i.status}`} onClick={() => go(`/incidents/${i.id}`)} aria-label={`${i.severity} incident, ${i.status}: ${i.title}`}>
                <Severity s={i.severity} live={i.status === "open"} />
                <div style={{ minWidth: 0 }}>
                  <div className="title">{i.title}</div>
                  <div className="sub"><span>{KIND[i.kind] || words(i.kind)}</span>{affected(i) && <><span>·</span><span>{affected(i)}</span></>}
                    {i.unseen_alerts ? <><span>·</span><span>{i.unseen_alerts} unread alert{i.unseen_alerts === 1 ? "" : "s"}</span></> : null}
                    {i.remedies.length ? <><span>·</span><span>{i.remedies.length} remed{i.remedies.length === 1 ? "y" : "ies"} ready</span></> : null}</div>
                </div>
                <div><Status s={i.status} /></div>
                <div className="cell wide">{i.owner || <span className="faint">{i.status === "resolved" ? "–" : "Nobody yet"}</span>}{i.acknowledged_at && <small>taken {when(i.acknowledged_at)}</small>}</div>
                <div className="cell wide num">{i.status === "resolved" ? <>lasted {span(i.opened_at, i.resolved_at || i.last_seen)}<small>last seen {when(i.last_seen)}</small></> : <>open {span(i.opened_at)}<small>since {clock(i.opened_at)}</small></>}</div>
                <span className="go"><Icon name="arrow" /></span>
              </button>
            ))}
          </div>
        </Glass>
      )}
      {data.pages > 1 && (
        <div className="ent-pager"><span className="num">{(data.page - 1) * data.page_size + 1} to {Math.min(data.total, data.page * data.page_size)} of {data.total} incidents, what still holds first, worst first</span>
          <span className="row"><Button size="sm" icon="back" disabled={data.page <= 1} onClick={() => setPage(data.page - 1)} title="Previous page" /><span className="num">Page {data.page} of {data.pages}</span><Button size="sm" icon="arrow" disabled={data.page >= data.pages} onClick={() => setPage(data.page + 1)} title="Next page" /></span></div>
      )}

      <Glass>
        <details className="ent-rules">
          <summary>How severity is decided</summary>
          <dl>{Object.entries(data.severity_rules).map(([s, rule]: any) => <Fragment key={s}><dt><Severity s={s} /></dt><dd>{rule}</dd></Fragment>)}</dl>
        </details>
      </Glass>
    </div>
  );
}

/* ------------------------------------------------------------------ a remedy: confirm, a reason where one is needed, then the existing action */
function RemedyModal({ incident, remedy, onClose, done }: { incident: any; remedy: any; onClose: () => void; done: (status: string) => void }) {
  const [reason, setReason] = useState("");
  const [target, setTarget] = useState<string>(remedy.targets.length === 1 ? remedy.targets[0].id : "");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const short = remedy.needs_reason && reason.trim().length < 10;
  const send = async () => {
    setBusy(true);
    try {
      const r = await api(`/incidents/${incident.id}/remedy/${remedy.name}`, { method: "POST", body: { reason, target: target || null } });
      const n = r.done.length, bad = r.failed.length;
      toast(bad ? `${n} done, ${bad} refused: ${r.failed[0].error}` : r.status === "resolved" ? "Done. The incident is resolved." : "Done. The incident still holds; see the timeline.", bad ? "critical" : "good");
      done(r.status);
    } catch (e: any) { toast(e.message, "critical"); }
    setBusy(false);
  };
  return (
    <Modal title={remedy.label} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button kind="primary" icon="play" disabled={busy || short} onClick={send}>{busy ? "Working…" : remedy.label}</Button></>}>
      <Banner tone={remedy.needs_reason ? "warning" : "info"}>{remedy.confirm}</Banner>
      {remedy.targets.length > 1 && (
        <div className="field"><label htmlFor="ent-target">Apply to</label>
          <select id="ent-target" className="select" value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">All {remedy.targets.length} in this incident</option>
            {remedy.targets.map((t: any) => <option key={t.id} value={t.id}>{t.label}</option>)}
          </select></div>
      )}
      {remedy.targets.length === 1 && <dl className="kv"><dt>Applies to</dt><dd className="mono" style={{ fontSize: 12.5 }}>{remedy.targets[0].label}</dd></dl>}
      {remedy.needs_reason ? <ReasonBox value={reason} onChange={setReason} placeholder="What you checked, and why this is safe now. It is kept in the activity log." />
        : <div className="field"><label htmlFor="ent-why">Note for the log <span className="faint">(optional)</span></label><textarea id="ent-why" className="textarea" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Why you are doing this now." /></div>}
      <p className="faint" style={{ fontSize: 12 }}>This carries out the existing action <span className="mono">{remedy.calls}</span> as you, with its own checks. It is written to the activity log with your name{remedy.needs_reason ? " and reason" : ""}.</p>
    </Modal>
  );
}

function TakeModal({ incident, mode, onClose, done }: { incident: any; mode: "ack" | "assign" | "note"; onClose: () => void; done: () => void }) {
  const me = useMe();
  const [owner, setOwner] = useState(mode === "assign" ? "" : me.email);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const send = async () => {
    setBusy(true);
    try {
      if (mode === "note") await api(`/incidents/${incident.id}/note`, { method: "POST", body: { note } });
      else await api(`/incidents/${incident.id}/ack`, { method: "POST", body: { owner: owner.trim() || null, note } });
      toast(mode === "note" ? "Note added to the timeline." : mode === "assign" ? "Owner changed." : "Acknowledged. It is yours.", "good");
      done();
    } catch (e: any) { toast(e.message, "critical"); }
    setBusy(false);
  };
  const title = mode === "note" ? "Add a note" : mode === "assign" ? "Change the owner" : "Acknowledge this incident";
  const blocked = busy || (mode === "note" ? note.trim().length < 3 : mode === "assign" ? !owner.trim() : false);
  return (
    <Modal title={title} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button kind="primary" icon="check" disabled={blocked} onClick={send}>{mode === "note" ? "Add note" : mode === "assign" ? "Assign" : "Acknowledge"}</Button></>}>
      {mode !== "note" && <Banner tone="info">{mode === "ack" ? "Acknowledging says a named person has this. It does not resolve anything: the incident resolves when its cause is gone." : "The new owner is recorded in the activity log, with you as the person who assigned it."}</Banner>}
      {mode !== "note" && <div className="field"><label htmlFor="ent-owner">Owner</label><input id="ent-owner" className="input" value={owner} onChange={(e) => setOwner(e.target.value)} placeholder="name@company.example" autoFocus={mode === "assign"} /></div>}
      <div className="field"><label htmlFor="ent-note">Note {mode !== "note" && <span className="faint">(optional)</span>}</label>
        <textarea id="ent-note" className="textarea" value={note} onChange={(e) => setNote(e.target.value)} autoFocus={mode !== "assign"} placeholder="What you know so far. Do not paste a person's question here: the note is kept in the activity log." /></div>
    </Modal>
  );
}

/* ------------------------------------------------------------------ one incident */
const EVENT_TONE = (e: any) => e.source === "alert" ? "alert" : e.source === "guard" ? "guard" : e.source === "person" ? "person"
  : /requeued|handed_off|reinstated|stop_switch\.off|retried/.test(e.action) ? "good" : /dead|failed|interrupted|stop_switch\.on|suspended|skipped/.test(e.action) ? "bad" : "";
const SOURCE: Record<string, string> = { alert: "alert", guard: "guardrail", person: "operator", activity: "activity log" };

export function IncidentDetail() {
  const { id } = useParams();
  const me = useMe();
  const go = useNavigate();
  const { data: i, error, reload } = useApi(can(me, "reviewer", "approver", "governance", "admin") ? `/incidents/${id}` : null) as any;
  const [remedy, setRemedy] = useState<any>(null);
  const [take, setTake] = useState<"ack" | "assign" | "note" | null>(null);
  if (!can(me, "reviewer", "approver", "governance", "admin")) return <div className="page ent-page"><PageHead title="Incidents">What is broken, who has it, and what to do.</PageHead><Banner tone="info" icon="lock"><b>Incidents are for Arbiter's staff.</b> You need the reviewer, approver, governance or admin role to see them.</Banner></div>;
  if (error && !i) return <div className="page ent-page"><div><Button size="sm" icon="back" onClick={() => go("/incidents")}>All incidents</Button></div><Problem error={error} retry={reload} /></div>;
  if (!i) return <Loading rows={4} />;
  const admin = can(me, "admin"), a = i.affected;
  let day = "";
  return (
    <div className="page ent-page">
      <div><Button size="sm" kind="ghost" icon="back" onClick={() => go("/incidents")}>All incidents</Button></div>
      <div className="page-head" style={{ alignItems: "flex-start" }}>
        <div className="grow ent-title">
          <div className="row wrap"><Severity s={i.severity} live={i.status === "open"} /><Status s={i.status} /><Chip>{KIND[i.kind] || words(i.kind)}</Chip><span className="mono faint" style={{ fontSize: 12 }}>{i.id}</span></div>
          <h1>{i.title}</h1>
          <div className="muted" style={{ fontSize: 13 }}>{i.severity === "minor" ? "Minor" : i.severity === "major" ? "Major" : "Critical"}: {i.severity_reason}.</div>
        </div>
        {admin && <div className="row wrap">
          {i.status === "open" && <Button kind="primary" icon="check" onClick={() => setTake("ack")}>Acknowledge</Button>}
          {i.status === "acknowledged" && <Button icon="user" onClick={() => setTake("assign")}>Change owner</Button>}
          <Button icon="info" onClick={() => setTake("note")}>Add note</Button>
        </div>}
      </div>
      {i.status === "resolved" && <Banner tone="info" icon="check"><b>Resolved.</b> The condition behind this incident no longer holds{i.resolved_at ? <> since {clock(i.resolved_at)}</> : ""}. It stays here for the record and opens again by itself if the problem comes back.</Banner>}
      {i.notes.map((n: string) => <Banner key={n} tone="warning">{n}</Banner>)}

      <div className="ent-detail">
        <div className="ent-col">
          <Glass>
            <h2 style={{ marginBottom: 10 }}>Likely cause</h2>
            <p className="ent-cause">{i.cause}</p>
          </Glass>

          <Glass>
            <div className="row between wrap" style={{ marginBottom: 6 }}><h2>What you can do</h2><span className="faint" style={{ fontSize: 12 }}>Each one carries out an action that already exists, with its own role check, and is logged.</span></div>
            {i.remedies.length ? i.remedies.map((r: any) => {
              const why = !r.available ? (r.why_not || "nothing to do") : !r.allowed ? `needs the role ${r.roles.join(" or ")}` : "";
              return (
                <div className="ent-remedy" key={r.name}>
                  <div><div style={{ fontWeight: 620 }}>{r.label}{r.targets.length > 1 ? <span className="faint" style={{ fontWeight: 500 }}> · {r.targets.length} items</span> : null}</div>
                    <div className="what">{r.confirm}</div>
                    <div className="meta">{r.roles.join(" or ")}{r.needs_reason ? " · written reason required" : ""}{why ? <> · <b>{why}</b></> : null}</div></div>
                  <Button kind={r.available && r.allowed ? "primary" : ""} icon="play" disabled={!r.available || !r.allowed} onClick={() => setRemedy(r)} title={why || r.label}>{r.label.replace(/ \(.*\)$/, "")}</Button>
                </div>
              );
            }) : <p className="muted" style={{ fontSize: 13 }}>Nothing here can be done with one press. Follow the runbook steps below.</p>}
            <div className="divider" style={{ margin: "14px 0" }} />
            <h3 style={{ marginBottom: 8 }}>Runbook · {i.runbook.section}</h3>
            <ol className="ent-steps">{i.runbook.steps.map((s: string) => <li key={s}>{s}</li>)}</ol>
          </Glass>

          <Glass>
            <div className="row between wrap" style={{ marginBottom: 8 }}><h2>Timeline</h2><span className="faint" style={{ fontSize: 12 }}>{i.timeline_total > i.timeline.length ? `the latest ${i.timeline.length} of ${i.timeline_total} events` : `${i.timeline.length} event${i.timeline.length === 1 ? "" : "s"}`}, oldest first, from the alerts and the activity log</span></div>
            {i.timeline.length ? <div className="ent-tl">{i.timeline.map((e: any, n: number) => {
              const d = new Date(e.time).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
              const head = d !== day ? <div className="ent-day" key={"d" + n}>{d}</div> : null;
              day = d;
              return <Fragment key={(e.ref || n) + e.action}>{head}
                <div className={`ent-ev ${EVENT_TONE(e)}`}>
                  <div className="when"><span>{new Date(e.time).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</span><span>{e.actor || "arbiter"}</span><span>{SOURCE[e.source] || e.source} · {e.action}</span></div>
                  <div className="text">{e.text}</div>
                </div></Fragment>;
            })}</div> : <div className="empty">No event is recorded for this incident yet. It was found from the state of the board.</div>}
          </Glass>
        </div>

        <div className="ent-col">
          <Glass>
            <h2 style={{ marginBottom: 12 }}>Facts</h2>
            <dl className="kv">
              <dt>Status</dt><dd style={{ textTransform: "capitalize" }}>{i.status}</dd>
              <dt>Owner</dt><dd>{i.owner || <span className="faint">{i.status === "resolved" ? "–" : "Nobody yet"}</span>}</dd>
              {i.acknowledged_by && <><dt>Acknowledged</dt><dd>{i.acknowledged_by}<div className="faint" style={{ fontWeight: 400 }}>{clock(i.acknowledged_at)}</div></dd></>}
              <dt>First seen</dt><dd className="num">{clock(i.first_seen)}</dd>
              <dt>{i.status === "resolved" ? "Opened" : "Open since"}</dt><dd className="num">{clock(i.opened_at)} <span className="faint" style={{ fontWeight: 400 }}>({span(i.opened_at, i.status === "resolved" ? i.resolved_at || i.last_seen : null)})</span></dd>
              <dt>Last seen</dt><dd className="num">{i.active ? "now" : clock(i.last_seen)}</dd>
              {i.status === "resolved" && <><dt>Resolved</dt><dd className="num">{i.resolved_at ? clock(i.resolved_at) : "the condition cleared; no single action is recorded"}</dd></>}
              <dt>Signals</dt><dd className="num">{i.signals}{i.unseen_alerts ? ` · ${i.unseen_alerts} unread alert${i.unseen_alerts === 1 ? "" : "s"}` : ""}</dd>
            </dl>
          </Glass>

          <Glass>
            <h2 style={{ marginBottom: 12 }}>Affected</h2>
            {!a.case_count && !a.fix_count && !a.agents.length ? <p className="muted" style={{ fontSize: 13 }}>This incident is about Arbiter as a whole, not one case or fix.</p> : null}
            {a.agents.length ? <><h3 style={{ marginBottom: 8 }}>Agents</h3><div className="ent-chips" style={{ marginBottom: 14 }}>{a.agents.map((g: string) => <button key={g} className="chip" onClick={() => go("/friday")} style={{ textTransform: "capitalize" }}>{g}</button>)}</div></> : null}
            {a.fix_count ? <><h3 style={{ marginBottom: 4 }}>{a.fix_count} fix{a.fix_count === 1 ? "" : "es"}</h3><div style={{ marginBottom: 14 }}>{a.fixes.slice(0, 12).map((f: any) => (
              <div className="ent-fix" key={f.fix_id}><div style={{ minWidth: 0 }}><div className="name">{f.case_id ? <button className="ent-link" onClick={() => go(`/cases/${f.case_id}`)}>{f.title || f.fix_id}</button> : f.title || f.fix_id}</div>
                <div className="mono faint" style={{ fontSize: 11.5 }}>{f.fix_id}{f.type ? ` · ${words(f.type)}` : ""}</div></div><StateChip state={f.state} /></div>))}
              {a.fix_count > 12 && <div className="faint" style={{ fontSize: 12, paddingTop: 6 }}>and {a.fix_count - 12} more</div>}</div></> : null}
            {a.case_count ? <><h3 style={{ marginBottom: 8 }}>{a.case_count} case{a.case_count === 1 ? "" : "s"}</h3><div className="ent-chips">{a.cases.slice(0, 40).map((c: string) => <button key={c} className="chip mono" onClick={() => go(`/cases/${c}`)}>{c}</button>)}
              {a.case_count > 40 && <span className="faint" style={{ fontSize: 12 }}>and {a.case_count - 40} more</span>}</div></> : null}
          </Glass>
        </div>
      </div>
      {remedy && <RemedyModal incident={i} remedy={remedy} onClose={() => setRemedy(null)} done={() => { setRemedy(null); reload(); }} />}
      {take && <TakeModal incident={i} mode={take} onClose={() => setTake(null)} done={() => { setTake(null); reload(); }} />}
    </div>
  );
}
