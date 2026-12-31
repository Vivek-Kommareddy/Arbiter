import { useEffect, useState } from "react";
import { api, clock, FIX_LABEL, pct, useApi, words } from "../api";
import { can, useMe } from "../App";
import { Banner, Button, Chip, Empty, Glass, Loading, Meter, Problem, Segmented, Switch, useToast } from "../ui";
import { CHECK_NAME, PageHead } from "./common";

const KIND: Record<string, { title: string; about: string; eg: string }> = {
  traces: { title: "Genie One traces", about: "One row per question and answer. The only table Arbiter cannot work without.", eg: "main.genie_one.traces" },
  annotations: { title: "Annotations", about: "Thumbs up and down, joined to a trace by its id.", eg: "main.genie_one.annotations" },
  audit: { title: "Audit events", about: "Shares, schedules and saved artifacts: how far an answer travelled.", eg: "system.access.audit" },
  table_changes: { title: "Table change feed", about: "Schema and data changes the Sentinel watches.", eg: "main.ops.table_changes" },
  directory: { title: "People directory", about: "Person to team. Names are hashed as they are read.", eg: "main.hr.directory" },
};

function SourceCard({ s, reload }: { s: any; reload: () => void }) {
  const toast = useToast();
  const [location, setLocation] = useState(s.location);
  const [mapping, setMapping] = useState<Record<string, string>>(s.mapping || {});
  const [cols, setCols] = useState<any[] | null>(null);
  const [rows, setRows] = useState<number | null>(null);
  const [coverage, setCoverage] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const inspect = async () => {
    setBusy(true);
    try { const r = await api("/admin/sources/inspect", { method: "POST", body: { kind: s.kind, location } }); setCols(r.columns); setRows(r.rows);
      setMapping((m) => Object.fromEntries(s.fields.map((f: string) => [f, (s.location === location && m[f]) || r.suggested[f] || ""]))); toast(`Read ${r.columns.length} columns. Rows were not read.`, "info"); }
    catch (e: any) { toast(e.message, "critical"); } finally { setBusy(false); }
  };
  const save = async (loc = location) => {
    setBusy(true);
    try { const r = await api("/admin/sources", { method: "PUT", body: { kind: s.kind, location: loc, mapping } }); setCoverage(r.coverage); toast(loc ? `${KIND[s.kind].title} attached.` : `${KIND[s.kind].title} detached.`); if (!loc) { setLocation(""); setCols(null); } reload(); }
    catch (e: any) { toast(e.message, "critical"); } finally { setBusy(false); }
  };
  const missing = s.required.filter((f: string) => !mapping[f]);
  return (
    <Glass>
      <div className="row between wrap"><div><h2>{KIND[s.kind].title}</h2><p className="muted" style={{ fontSize: 12.5, marginTop: 2 }}>{KIND[s.kind].about}</p></div>
        <div className="row">{s.optional && <Chip>optional</Chip>}{s.location ? <Chip tone="good" icon="check">attached</Chip> : <Chip tone={s.optional ? "" : "warning"} icon={s.optional ? undefined : "warn"}>not attached</Chip>}</div></div>
      <div className="row" style={{ marginTop: 14 }}>
        <input className="input mono" placeholder={`catalog.schema.table, for example ${KIND[s.kind].eg}`} value={location} onChange={(e) => setLocation(e.target.value)} aria-label={`${KIND[s.kind].title} table location`} />
        <Button icon="search" disabled={busy || !location.trim()} onClick={inspect}>Read columns</Button>
      </div>
      {(cols || s.location) && (
        <>
          <div className="row between" style={{ margin: "16px 0 8px" }}><h3>Which column holds each field</h3>{rows != null && <span className="faint" style={{ fontSize: 12 }}>{rows.toLocaleString()} rows · {cols?.length} columns</span>}</div>
          <div className="grid cols-2" style={{ gap: 10 }}>{s.fields.map((f: string) => (
            <div key={f} className="row"><label style={{ width: 132, fontSize: 12.5, flexShrink: 0 }} htmlFor={`${s.kind}-${f}`}>{words(f)}{s.required.includes(f) && <span style={{ color: "var(--critical-ink)" }}> *</span>}</label>
              <input id={`${s.kind}-${f}`} className="input mono" list={`${s.kind}-cols`} style={{ padding: "7px 10px", fontSize: 12.5 }} value={mapping[f] || ""} placeholder="not mapped" onChange={(e) => setMapping({ ...mapping, [f]: e.target.value })} />
              {coverage && mapping[f] ? <span className="num faint" style={{ fontSize: 11, width: 44, textAlign: "right" }} title="rows in a 50-row sample where this field had a value">{coverage[f] ?? 0}/{coverage._rows}</span> : null}</div>))}</div>
          <datalist id={`${s.kind}-cols`}>{(cols || []).map((c) => <option key={c.name} value={c.name}>{c.type}</option>)}</datalist>
          <p className="faint" style={{ fontSize: 12, marginTop: 10 }}>A field inside a struct or JSON column is written with a dot, for example <span className="mono">request.question</span>. Fields marked * are required.</p>
        </>
      )}
      <div className="row between wrap" style={{ marginTop: 14 }}>
        <span className="faint" style={{ fontSize: 12 }}>{s.watermark ? `Read up to ${clock(s.watermark)}` : "Nothing read yet"} · Arbiter only ever selects from this table.</span>
        <div className="row">{s.location && <Button size="sm" kind="ghost" disabled={busy} onClick={() => save("")}>Detach</Button>}<Button kind="primary" icon="db" disabled={busy || !location.trim() || missing.length > 0} title={missing.length ? `Map: ${missing.join(", ")}` : ""} onClick={() => save()}>{s.location ? "Save" : "Attach"}</Button></div>
      </div>
    </Glass>
  );
}

function Sources() {
  const { data, error, reload } = useApi("/admin/sources");
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  return (
    <div className="grid">
      <Banner icon="db"><b>Attach the tables Arbiter reads.</b> Give each table's location, read its columns, and map them. Arbiter reads these tables and never alters, renames or deletes them. The app's identity needs SELECT on each one.</Banner>
      {data.sources.map((s: any) => <SourceCard key={s.kind + s.location} s={s} reload={reload} />)}
    </div>
  );
}

function Modes() {
  const toast = useToast();
  const { data, error, reload } = useApi("/approval-modes");
  const [conf, setConf] = useState<Record<string, number>>({});
  useEffect(() => { if (data) setConf(Object.fromEntries(data.types.map((t: any) => [t.type, t.min_confidence]))); }, [data]);
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  const put = async (type: string, body: any, msg: string) => { try { await api(`/approval-modes/${type}`, { method: "PUT", body }); toast(msg); reload(); } catch (e: any) { toast(e.message, "critical"); reload(); } };
  const master = async (on: boolean) => { try { await api("/admin/features", { method: "PUT", body: { flags: { auto_mode: on } } }); toast(on ? "Auto mode is on for the fix types set to auto." : "Auto mode is off. Every fix needs a person."); reload(); } catch (e: any) { toast(e.message, "critical"); } };
  const rehearse = async (type: string) => { try { const r = await api(`/approval-modes/${type}/rehearse-rollback`, { method: "POST" }); toast(r.rollback_tested ? "Rollback rehearsed and it worked." : "The rollback rehearsal failed; this type stays manual.", r.rollback_tested ? "good" : "critical"); reload(); } catch (e: any) { toast(e.message, "critical"); } };
  return (
    <div className="grid">
      <Glass className="deep">
        <div className="row between wrap">
          <div style={{ maxWidth: "62ch" }}><h2>Auto mode, master switch</h2><p className="muted" style={{ fontSize: 13, marginTop: 4 }}>Off: a named person approves every fix with a written reason. On: a fix type set to auto below is approved without a person, but only when all six conditions hold. Each auto approval is logged exactly like a person's.</p></div>
          <div className="row"><Chip tone={data.master ? "accent" : ""} icon={data.master ? "auto" : "user"}>{data.master ? "Auto mode on" : "Manual only"}</Chip><Switch on={data.master} onChange={master} label="Auto mode master switch" disabled={!data.can_edit} /></div>
        </div>
        <div className="row wrap" style={{ marginTop: 14 }}>{Object.values(CHECK_NAME).map((c, i) => <Chip key={c}><b className="num">{i + 1}</b> {c}</Chip>)}</div>
        {!data.reruns && <div style={{ marginTop: 12 }}><Banner tone="warning">Reruns are switched off, so no fix can be proven and no fix that needs proof can pass in auto mode.</Banner></div>}
        {!data.outbound && <div style={{ marginTop: 12 }}><Banner icon="lock">Outbound actions are off. Approved fixes, by a person or by auto mode, are held until outbound is switched on.</Banner></div>}
        <p className="faint" style={{ fontSize: 12, marginTop: 12 }}>One regression after a fix, or one verdict overturned by a reviewer, returns that fix type to manual by itself and raises an alert.</p>
      </Glass>
      {data.types.map((t: any) => {
        const locked = t.unlock && !t.unlocked;
        return (
          <Glass key={t.type}>
            <div className="row between wrap">
              <div><div style={{ fontWeight: 600, fontSize: 15 }}>{FIX_LABEL[t.type] || words(t.type)}</div>
                <div className="row wrap" style={{ marginTop: 6 }}>
                  <Chip tone={t.needs_proof ? "accent" : ""}>{t.needs_proof ? "needs proof by rerun" : "no rerun proof"}</Chip>
                  <Chip tone={t.undoable ? "good" : "serious"} icon={t.undoable ? "undo" : "warn"}>{t.undoable ? "can be undone" : "cannot be unsent"}</Chip>
                  {t.undoable && <Chip tone={t.rollback_tested ? "good" : "warning"} icon={t.rollback_tested ? "check" : "warn"}>{t.rollback_tested ? "rollback rehearsed" : "rollback not rehearsed"}</Chip>}
                  {t.suspended && <Chip tone="critical" icon="warn">suspended: {typeof t.suspended === "string" ? t.suspended : t.suspended.reason}</Chip>}
                  {t.recommended && <Chip tone="good" icon="check">earned: ready for auto</Chip>}
                </div></div>
              <Segmented label={`Mode for ${t.type}`} value={t.mode} onChange={(m) => data.can_edit && put(t.type, { mode: m }, `${FIX_LABEL[t.type]}: ${m} approval.`)} options={[{ value: "manual", label: "Manual" }, { value: "auto", label: locked ? "Auto (locked)" : "Auto" }]} />
            </div>
            <div className="grid cols-3" style={{ marginTop: 16 }}>
              <div><div className="row between faint" style={{ fontSize: 12, marginBottom: 6 }}><span>Confidence threshold</span><b className="num" style={{ color: "var(--ink)" }}>{(conf[t.type] ?? t.min_confidence) < 0.5 ? "none" : pct(conf[t.type] ?? t.min_confidence)}</b></div>
                <input type="range" min={0.5} max={1} step={0.01} value={conf[t.type] ?? t.min_confidence} disabled={!data.can_edit} className="liquid" style={{ "--v": `${(((conf[t.type] ?? t.min_confidence) - 0.5) / 0.5) * 100}%` } as any} aria-label="Confidence threshold"
                  onChange={(e) => setConf({ ...conf, [t.type]: +e.target.value })} onPointerUp={() => conf[t.type] !== t.min_confidence && put(t.type, { min_confidence: conf[t.type] }, "Threshold saved.")} onKeyUp={() => conf[t.type] !== t.min_confidence && put(t.type, { min_confidence: conf[t.type] }, "Threshold saved.")} /></div>
              <div><div className="row between faint" style={{ fontSize: 12, marginBottom: 9 }}><span>Earned autonomy</span><span className="num">{t.clean_run} of {t.needed} clean approvals in a row</span></div><Meter value={t.clean_run / t.needed} color="var(--good)" /></div>
              <div className="row wrap" style={{ justifyContent: "flex-end" }}>
                {t.undoable && <Button size="sm" icon="undo" disabled={!data.can_edit} onClick={() => rehearse(t.type)}>Rehearse rollback</Button>}
                {t.unlock && <label className="row faint" style={{ fontSize: 12.5 }}><Switch on={!!t.unlocked} disabled={!data.can_edit} onChange={(v) => put(t.type, { unlocked: v }, v ? "Unlocked. Auto can now be chosen." : "Locked and returned to manual.")} label="Unlock auto for this type" />Unlock auto</label>}
              </div>
            </div>
            {t.unlock && <p className="faint" style={{ fontSize: 12, marginTop: 10 }}>This reaches a person and cannot be taken back, so it stays manual unless an admin unlocks it separately.</p>}
          </Glass>
        );
      })}
    </div>
  );
}

const FLAG: Record<string, string> = { reruns: "Hunter, Diagnoser experiments and proof reruns", outbound: "Anything that leaves Arbiter: handoffs, replies, notices", auto_mode: "Auto approval, for fix types set to auto", genie_one_tracing: "Read the Genie One trace table",
  genie_agents_tracing: "SQL-level evidence when Genie One delegates", genie_one_mcp: "The route used for reruns", genie_code_task: "The independent checker (needs the manual setup step)", metric_view_verifier: "Certified metric view as a second route for the Verifier",
  ontology_mcp: "Draft pages into Ontology Manager's review queue", hosted_models: "Databricks-hosted model endpoints only", managed_memory: "Managed memory; otherwise patterns stay in a governed table", unity_gateway: "Route model calls through the gateway",
  sql_parser: "Read the SQL Genie ran with a real parser. Off: every statement counts as unreadable", audit_logs: "Read audit events for impact" };
function Flags() {
  const toast = useToast();
  const { data, error, reload } = useApi("/admin/features");
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  const set = async (name: string, on: boolean) => { try { await api("/admin/features", { method: "PUT", body: { flags: { [name]: on } } }); toast(`${words(name)} is ${on ? "on" : "off"}.`); reload(); } catch (e: any) { toast(e.message, "critical"); } };
  return (
    <div className="grid">
      <Banner>Reruns, outbound actions and auto mode ship switched off. A switch that depends on a platform feature cannot be turned on until that feature is cleared on the compliance checklist for this cloud and region.{data.sim ? " In this simulated workspace the checklist is not enforced." : ""}</Banner>
      <Glass><div className="stack" style={{ gap: 4 }}>{data.flags.map((f: any) => (
        <div key={f.name} className="row between" style={{ padding: "9px 0", borderBottom: "1px solid var(--grid)" }}>
          <div><div className="row"><span className="mono" style={{ fontWeight: 560 }}>{f.name}</span>{f.gate && <Chip tone={f.gate === "cleared" ? "good" : f.gate === "blocked" ? "critical" : ""} icon={f.gate === "cleared" ? "check" : f.gate === "blocked" ? "warn" : "lock"}>{f.gate === "cleared" ? "cleared" : f.gate === "blocked" ? "on, not cleared" : "not cleared"}</Chip>}</div>
            <div className="faint" style={{ fontSize: 12.5 }}>{FLAG[f.name] || ""}{!f.on && f.fallback ? ` · While off: ${f.fallback}` : ""}</div></div>
          <Switch on={f.on} onChange={(v) => set(f.name, v)} label={f.name} danger={f.name === "outbound"} />
        </div>))}</div></Glass>
    </div>
  );
}

function Gate() {
  const toast = useToast();
  const { data, error, reload } = useApi("/admin/gate");
  const [by, setBy] = useState("");
  useEffect(() => { if (data) setBy(data.reviewed_by || ""); }, [data]);
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading />;
  const put = async (body: any) => { try { await api("/admin/gate", { method: "PUT", body }); reload(); } catch (e: any) { toast(e.message, "critical"); } };
  return (
    <div className="grid">
      <Banner tone={data.passed ? "info" : "warning"} icon={data.passed ? "check" : "gate"}><b>{data.passed ? "The gate is passed." : "The gate is not passed."}</b> {data.summary} · {data.cloud === "azure" ? "Azure" : "AWS"} Databricks, {data.region}{data.handles_phi ? ", handles protected health information" : ""}.</Banner>
      <Glass>
        <h2>Dependencies</h2><p className="muted" style={{ fontSize: 12.5, margin: "2px 0 12px" }}>The compliance owner reads the current feature list for this cloud and region, then records each clearance here. Arbiter never guesses one.</p>
        <div style={{ overflowX: "auto" }}><table className="t"><thead><tr><th>Dependency</th><th>Status</th><th>Note</th><th>If not available</th><th>Cleared</th></tr></thead><tbody>
          {data.dependencies.map((d: any) => (
            <tr key={d.dependency}><td className="mono" style={{ fontWeight: 560 }}>{d.dependency}</td>
              <td><Chip tone={d.status === "cleared" ? "good" : d.status === "blocked" ? "critical" : ""} icon={d.status === "cleared" ? "check" : d.status === "blocked" ? "warn" : "lock"}>{d.status === "off" ? "switched off" : d.status}</Chip></td>
              <td className="faint" style={{ fontSize: 12.5, maxWidth: 280 }}>{d.note}</td><td className="faint" style={{ fontSize: 12.5, maxWidth: 260 }}>{d.fallback || "no fallback: this blocks the build"}</td>
              <td><Switch on={d.cleared === true} onChange={(v) => put({ dependencies: { [d.dependency]: v } })} label={`${d.dependency} cleared`} /></td></tr>))}
        </tbody></table></div>
      </Glass>
      <Glass>
        <h2 style={{ marginBottom: 12 }}>Other checks</h2>
        <div className="stack">{data.other_checks.map((o: any) => <div key={o.check} className="row between"><span>{words(o.check)}</span><Switch on={o.done} onChange={(v) => put({ other_checks: { [o.check]: v } })} label={o.check} /></div>)}</div>
        <div className="divider" style={{ margin: "16px 0" }} />
        <div className="row wrap"><div className="field grow" style={{ flex: 1, minWidth: 220 }}><label htmlFor="rev">Reviewed by (compliance owner)</label><input id="rev" className="input" value={by} onChange={(e) => setBy(e.target.value)} placeholder="Name or team" /></div>
          <Button kind="primary" icon="check" disabled={!by.trim()} onClick={async () => { await put({ reviewed_by: by.trim(), reviewed_on: new Date().toISOString().slice(0, 10) }); toast("Review recorded."); }}>Record review</Button></div>
        {data.reviewed_on && <p className="faint" style={{ fontSize: 12, marginTop: 8 }}>Last reviewed {data.reviewed_on} by {data.reviewed_by}.{data.recorded_by ? ` Recorded by ${data.recorded_by}.` : ""}</p>}
      </Glass>
    </div>
  );
}

export function Admin() {
  const me = useMe();
  const [tab, setTab] = useState(() => (me.sources_attached ? "modes" : "sources"));
  if (!can(me, "admin")) return <div className="page"><PageHead title="Admin" /><Empty>This area is for admins. Ask a workspace admin for the Arbiter admin role.</Empty></div>;
  return (
    <div className="page">
      <PageHead title="Admin" actions={<Segmented label="Admin section" value={tab} onChange={setTab} options={[{ value: "sources", label: "Sources" }, { value: "modes", label: "Approval modes" }, { value: "flags", label: "Feature switches" }, { value: "gate", label: "Gate" }]} />}>
        Attach the tables Arbiter reads, choose how fixes are approved, and switch features on once they are cleared. Every change here is written to the activity log.</PageHead>
      {tab === "sources" ? <Sources /> : tab === "modes" ? <Modes /> : tab === "flags" ? <Flags /> : <Gate />}
    </div>
  );
}
