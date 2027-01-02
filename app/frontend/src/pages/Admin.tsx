import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { change, post, useApi } from "../api";
import { can, useMe } from "../App";
import { clock, count, day, num, pct, person } from "../format";
import { Ask, Banner, Button, Chip, Empty, Field, Glass, Head, Meter, Panel, pending, Segmented, Switch, useToast } from "../ui";
import { codes, say, says, words, named } from "../words";
import { erased } from "./Changes";
import { PageHead, Table } from "./common";

/* Every switch here says what it does before it is pressed. What loosens a guard needs a reason and, when there is a
   second admin, that admin's approval: the answer says which of the two happened. */
type Wish = { title: string; about: string; go?: string; kind?: any; path: string; method: "PUT" | "POST"; body: any; done: string; reason?: boolean };
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
function useWish(reload: () => void) {
  const me = useMe(), [w, setW] = useState<Wish | null>(null);
  return { ask: setW, dialog: w && <Ask title={w.title} go={w.go || "Go on"} kind={w.kind || "primary"} keep={`admin:${w.path}:${Object.keys(w.body).join()}`} onClose={() => { setW(null); reload(); }}
    send={async (reason) => { const x = await change(w.path, w.method, { ...w.body, reason }, w.done); reload(); me.refresh?.(); return x.waiting ? { text: x.text, tone: "info" } : x.text; }}><p>{w.about}</p><p className="small faint">If it loosens a guard, a second admin has to approve it under Changes before it holds.</p></Ask> };
}

/* ---------- sources ---------- */
const KIND: Record<string, { title: string; about: string; eg: string }> = {
  traces: { title: "Traces of Genie One", about: "One row for each question and answer. The only table Arbiter cannot work without.", eg: "main.genie_one.traces" },
  annotations: { title: "Annotations", about: "Thumbs up and down, joined to a trace by its id.", eg: "main.genie_one.annotations" },
  audit: { title: "Audit events", about: "Shares, schedules and saved artifacts: how far an answer travelled.", eg: "system.access.audit" },
  table_changes: { title: "Feed of table changes", about: "Changes of schema and data that the Sentinel watches.", eg: "main.ops.table_changes" },
  directory: { title: "Directory of people", about: "Who is in which team. Names are hashed as they are read.", eg: "main.hr.directory" },
};
const FIELD: Record<string, string> = { trace_id: "Trace id", annotation_id: "Annotation id", conversation_id: "Conversation id", duration_ms: "Duration in milliseconds", sql: "SQL", cited_assets: "Assets cited", tool_calls: "Tool calls" };

function Source({ s, reload }: { s: any; reload: () => void }) {
  const toast = useToast(), k = KIND[s.kind] || { title: cap(words(s.kind)), about: "", eg: "catalog.schema.table" };
  const [location, setLocation] = useState(s.location || ""), [mapping, setMapping] = useState<Record<string, string>>(s.mapping || {}), [cols, setCols] = useState<any[] | null>(null), [rows, setRows] = useState<number | null>(null), [coverage, setCoverage] = useState<any>(null), [busy, setBusy] = useState(false);
  const run = async (f: () => Promise<void>) => { setBusy(true); try { await f(); } catch (e: any) { toast(e.message, "critical"); } setBusy(false); };
  const inspect = () => run(async () => { const r = await post("/admin/sources/inspect", { kind: s.kind, location }); setCols(r.columns); setRows(r.rows); setMapping((m) => Object.fromEntries(s.fields.map((f: string) => [f, (s.location === location && m[f]) || r.suggested[f] || ""]))); toast(`Read the names of ${count(r.columns.length, "column")}. No row was read.`, "info"); });
  const [asked, setAsked] = useState(false), [waits, setWaits] = useState<string | null>(null);
  const save = async (loc: string, reason = "") => {
    const r = await change("/admin/sources", "PUT", { kind: s.kind, location: loc, mapping, ...(reason ? { reason } : {}) }, loc ? `${k.title}: attached.` : `${k.title}: detached.`), b = r.body;
    setCoverage(b.coverage); if (!loc) { setLocation(""); setCols(null); }
    setWaits(r.waiting ? `${b.people != null ? `In the ${count(b.rows_tried, "row")} that were tried, the column for the person names ${count(b.people, "different person", "different people")}. ` : ""}Nothing has changed yet: a second admin decides under Changes.` : null);
    reload(); return { text: r.text + (!r.waiting && b.people != null ? ` The first ${count(b.rows_tried, "row")} name ${count(b.people, "different person", "different people")}.` : ""), tone: r.waiting ? "info" as const : "good" as const };
  };
  const missing = s.required.filter((f: string) => !mapping[f]);
  return (
    <Glass label={k.title}>
      <Head title={k.title} aside={<>{s.optional && <Chip>Optional</Chip>}{s.location ? <Chip tone="good" icon="check">Attached</Chip> : <Chip tone={s.optional ? "" : "warning"} icon={s.optional ? undefined : "warn"}>Not attached</Chip>}</>}>{k.about}</Head>
      <div className="row wrap" style={{ alignItems: "flex-end" }}><div className="grow"><Field label="Where the table is" hint={`Catalog, schema and table, such as ${k.eg}`}><input className="input mono" value={location} onChange={(e) => setLocation(e.target.value)} spellCheck={false} /></Field></div><Button icon="search" disabled={busy || !location.trim()} onClick={inspect}>Read its columns</Button></div>
      {(cols || s.location) && <details open={!!cols || missing.length > 0} style={{ marginTop: 14 }}><summary>Which column holds what{rows != null ? ` (${count(rows, "row")}, ${count(cols?.length || 0, "column")})` : ""}</summary>
        <div className="grid cols-3 keep" style={{ gap: 12 }}>{s.fields.map((f: string) => <Field key={f} label={`${FIELD[f] || cap(words(f))}${s.required.includes(f) ? " (required)" : ""}`} hint={coverage && mapping[f] ? `Filled in ${coverage[f] ?? 0} of ${coverage._rows} rows tried` : undefined}><input className="input mono" list={`${s.kind}-cols`} value={mapping[f] || ""} placeholder="Not mapped" spellCheck={false} onChange={(e) => setMapping({ ...mapping, [f]: e.target.value })} /></Field>)}</div>
        <datalist id={`${s.kind}-cols`}>{(cols || []).map((c) => <option key={c.name} value={c.name}>{c.type}</option>)}</datalist>
        <p className="small faint" style={{ marginTop: 10 }}>A field inside a struct or a JSON column is written with a dot, such as <span className="mono">request.question</span>.</p></details>}
      <div className="row between wrap" style={{ marginTop: 14 }}><span className="small faint">{s.watermark ? `Read up to ${clock(s.watermark)}` : "Nothing was read yet"}. Arbiter only reads this table.{missing.length && (cols || s.location) ? ` Still to map: ${missing.map((f: string) => FIELD[f] || words(f)).join(", ")}.` : ""}</span>
        <div className="row">{s.location && <Button kind="ghost" disabled={busy} onClick={() => run(async () => { const x = await save(""); toast(x.text, x.tone); })}>Detach</Button>}<Button kind="primary" icon="db" disabled={busy || !location.trim() || missing.length > 0} onClick={() => setAsked(true)}>{s.location ? "Save" : "Attach"}</Button></div></div>
      {waits && <div style={{ marginTop: 12 }}><Banner tone="info" icon="clock" live>{waits}</Banner></div>}
      {asked && <Ask title={s.location ? `Change where ${k.title} come from` : `Attach: ${k.title}`} go={s.location ? "Save" : "Attach"} icon="db" keep={`source:${s.kind}`} onClose={() => setAsked(false)} send={(reason) => save(location, reason)}>
        <p>Arbiter would read <span className="mono">{location}</span>{mapping.person ? <>, and count people by the column <span className="mono">{mapping.person}</span></> : null}.</p>
        <p className="small faint">The first table of a kind is attached at once. Reading another table later, or counting people or teams by another column, needs a second admin: every group that is too small to show is counted by it.</p></Ask>}
    </Glass>
  );
}
function Sources() {
  const r = useApi("/admin/sources");
  return !r.data ? pending(r) : <><Banner icon="db">Say where each table is, read its columns and map them. Arbiter never changes, renames or deletes these tables. The identity of the app needs the right to read each one.</Banner>{r.data.sources.map((s: any) => <Source key={s.kind + s.location} s={s} reload={r.reload} />)}</>;
}

/* ---------- approval modes ---------- */
function Bar({ t, edit, save }: { t: any; edit: boolean; save: (v: number) => void }) {
  const [v, setV] = useState(t.min_confidence), none = v < 0.5;
  return <div className="field"><label htmlFor={"bar-" + t.type} className="row between"><span>Confidence needed</span><b className="num strong">{none ? "None" : pct(v)}</b></label>
    <input id={"bar-" + t.type} type="range" className="liquid" min={0.5} max={1} step={0.01} value={Math.max(0.5, v)} disabled={!edit} style={{ "--v": `${Math.max(0, (v - 0.5) / 0.5) * 100}%` } as any} onChange={(e) => setV(+e.target.value)} />
    {v !== t.min_confidence && <span className="row end"><Button size="sm" kind="ghost" onClick={() => setV(t.min_confidence)}>Put back</Button><Button size="sm" onClick={() => save(v)}>Save {pct(v)}</Button></span>}</div>;
}
function Modes() {
  const r = useApi("/approval-modes"), d = r.data, toast = useToast(), { ask, dialog } = useWish(r.reload);
  if (!d) return pending(r);
  const rehearse = async (type: string) => { try { const x = await post(`/approval-modes/${type}/rehearse-rollback`); toast(x.rollback_tested ? "Taking it back was rehearsed, and it worked." : "The rehearsal failed. This type stays with a person.", x.rollback_tested ? "good" : "critical"); r.reload(); } catch (e: any) { toast(e.message, "critical"); } };
  const put = (t: any, body: any, title: string, about: string, done: string) => ask({ title, about, path: `/approval-modes/${t.type}`, method: "PUT", body, done });
  return (
    <>
      <Glass label="Master switch"><div className="row between top"><Head title="Automatic approval">When it is off, a named person approves every fix and writes down why. When it is on, a fix type set to automatic is approved without a person, but only when all six conditions hold. Each one is logged like a person's.</Head><Switch on={d.master} disabled={!d.can_edit} label="Automatic approval" onChange={(on) => ask({ title: on ? "Switch automatic approval on" : "Switch automatic approval off", about: on ? "Fix types set to automatic below will be approved without a person when all six conditions hold." : "Every fix needs a person from now on.", go: on ? "Switch on" : "Switch off", path: "/admin/features", method: "PUT", body: { flags: { auto_mode: on } }, done: on ? "On, for the fix types set to automatic." : "Off. Every fix needs a person." })} /></div>
        <ol className="six">{codes("check").map((c) => <li key={c}>{say("check", c)}</li>)}</ol>
        <div className="stack">{!d.reruns && <Banner tone="warning">Reruns are off, so no fix can be proven and none that needs a proof can pass by itself.</Banner>}{!d.outbound && <Banner icon="lock">Sending is off. An approved fix waits until it is on.</Banner>}</div>
        <p className="small faint" style={{ marginTop: 10 }}>One fix that made something worse, or one verdict a reviewer corrected, sends its type back to a person and raises an alert.</p></Glass>
      {d.types.map((t: any) => { const locked = t.unlock && !t.unlocked, name = say("fix_type", t.type); return (
        <Glass key={t.type} label={name}>
          <div className="row between wrap top"><div><h2>{name}</h2><div className="row wrap" style={{ marginTop: 8 }}><Chip>{t.needs_proof ? "Needs a proof" : "No proof possible"}</Chip><Chip tone={t.undoable ? "" : "serious"} icon={t.undoable ? "undo" : "warn"}>{t.undoable ? "Can be taken back" : "Cannot be taken back"}</Chip>{t.undoable && <Chip tone={t.rollback_tested ? "good" : ""} icon={t.rollback_tested ? "check" : "clock"}>{t.rollback_tested ? "Taking back was rehearsed" : "Taking back not rehearsed"}</Chip>}{t.recommended && <Chip tone="good" icon="check">Ready for automatic</Chip>}</div></div>
            <Segmented label={`How ${name} is approved`} value={t.mode} onChange={(m) => m !== t.mode && d.can_edit && put(t, { mode: m }, `${name}: ${m === "auto" ? "approve automatically" : "back to a person"}`, m === "auto" ? "It is approved without a person when all six conditions hold and the master switch is on." : "A person approves every one from now on.", m === "auto" ? "Automatic." : "Back to a person.")} options={[{ value: "manual", label: "A person" }, { value: "auto", label: locked ? "Automatic (locked)" : "Automatic" }]} /></div>
          {t.suspended && <div style={{ marginTop: 12 }}><Banner tone="critical">Sent back to a person: {typeof t.suspended === "string" ? t.suspended : t.suspended.reason}</Banner></div>}
          <div className="grid cols-3" style={{ marginTop: 16 }}>
            <Bar key={t.min_confidence} t={t} edit={d.can_edit} save={(v) => put(t, { min_confidence: v }, `${name}: ask for ${pct(v)}`, `Now ${t.min_confidence < 0.5 ? "none is asked for" : pct(t.min_confidence)}. A lower bar lets more through without a person.`, `The bar is ${pct(v)}.`)} />
            <div><div className="row between small" style={{ marginBottom: 10 }}><span>Clean approvals in a row</span><b className="num strong">{t.clean_run} of {t.needed}</b></div><Meter value={t.clean_run / t.needed} color="var(--good)" /></div>
            <div className="row wrap end">{t.undoable && <Button size="sm" icon="undo" disabled={!d.can_edit} onClick={() => rehearse(t.type)}>Rehearse taking it back</Button>}{t.unlock && <span className="row small">Unlock automatic<Switch on={!!t.unlocked} disabled={!d.can_edit} label={`Unlock automatic for ${name}`} onChange={(v) => put(t, { unlocked: v }, `${name}: ${v ? "unlock automatic" : "lock again"}`, v ? "It reaches a person and cannot be taken back. Unlocking only makes the choice possible." : "It is locked and goes back to a person.", v ? "Unlocked." : "Locked, and back to a person.")} /></span>}</div>
          </div></Glass>); })}
      {dialog}
    </>
  );
}

/* ---------- switches ---------- */
const CLEARED: Record<string, [any, string, string]> = { cleared: ["good", "check", "Cleared"], blocked: ["critical", "warn", "On, and not cleared"], off: ["", "lock", "Not cleared yet"] };
function Flags() {
  const r = useApi("/admin/features"), d = r.data, { ask, dialog } = useWish(r.reload);
  if (!d) return pending(r);
  return (
    <>
      <Banner>Reruns, sending, automatic approval and hosted models ship switched off. A switch that depends on a feature of the platform cannot be turned on before that feature is cleared for this cloud and region.{d.sim ? " In this simulated workspace the list is not enforced." : ""}</Banner>
      <Glass label="Switches"><ul className="list">{d.flags.map((f: any) => { const g = f.gate && CLEARED[f.gate], name = say("flag", f.name); return (
        <li key={f.name} className="row between top" style={{ padding: "13px 0" }}><div><div className="row wrap"><b className="strong">{name}</b>{g && <Chip tone={g[0]} icon={g[1]}>{g[2]}</Chip>}</div><p className="small muted">{say("flag_says", f.name)}</p>{!f.on && f.fallback && <p className="small faint">While it is off: {f.fallback}</p>}</div>
          <Switch on={f.on} label={name} danger={f.name === "outbound"} onChange={(on) => ask({ title: `${name}: switch ${on ? "on" : "off"}`, about: `${say("flag_says", f.name)}${!on && f.fallback ? ` While it is off: ${f.fallback}` : ""}`, go: on ? "Switch on" : "Switch off", kind: on ? "primary" : "danger", path: "/admin/features", method: "PUT", body: { flags: { [f.name]: on } }, done: `${name}: ${on ? "on" : "off"}.` })} /></li>); })}</ul></Glass>
      {dialog}
    </>
  );
}

/* ---------- compliance gate ---------- */
function Gate() {
  const r = useApi("/admin/gate"), d = r.data, { ask, dialog } = useWish(r.reload), [by, setBy] = useState<string | null>(null), who = by ?? d?.reviewed_by ?? "";
  if (!d) return pending(r);
  const nameOf = (x: string) => say(named("flag", x) ? "flag" : "dependency", x), left = d.dependencies.filter((x: any) => x.status === "blocked").map((x: any) => nameOf(x.dependency)), checks = d.other_checks.filter((o: any) => !o.done).length;
  return (
    <>
      <Banner tone={d.passed ? "good" : "warning"} icon={d.passed ? "check" : "gate"}><b>{d.passed ? "The gate is passed." : "The gate is not passed."}</b> {d.passed ? null : <>Still open: {[...left, ...(checks ? [count(checks, "other check")] : [])].join(", ")}. </>}{d.cloud === "azure" ? "Azure" : "AWS"}, {d.region}{d.handles_phi ? ", with protected health information" : ""}.</Banner>
      <Glass label="Features of the platform"><Head title="Features of the platform">Whoever owns compliance reads the current list of features for this cloud and region, and records each clearance here. Arbiter never guesses one.</Head>
        <Table label="Features of the platform" head={["Feature", "State", "Note", "Without it", "Cleared"]}>{d.dependencies.map((x: any) => { const n = nameOf(x.dependency), s = CLEARED[x.status]; return <tr key={x.dependency}><td style={{ minWidth: 170 }}><b className="strong">{n}</b></td><td>{s ? <Chip tone={s[0]} icon={s[1]}>{x.status === "off" ? "Switched off" : s[2]}</Chip> : cap(words(x.status))}</td><td className="small muted" style={{ minWidth: 200 }}>{x.note}</td><td className="small muted" style={{ minWidth: 200 }}>{x.fallback || "Arbiter cannot work without it"}</td>
          <td><Switch on={x.cleared === true} label={`${n}: cleared`} onChange={(v) => ask({ title: `${n}: ${v ? "record as cleared" : "take the clearance back"}`, about: v ? "You record that the compliance owner checked this feature for this cloud and region." : "What depends on it is switched off.", path: "/admin/gate", method: "PUT", body: { dependencies: { [x.dependency]: v } }, done: v ? "Recorded as cleared." : "Taken back." })} /></td></tr>; })}</Table></Glass>
      <Glass label="Other checks"><Head title="Other checks" /><ul className="list">{d.other_checks.map((o: any) => <li key={o.check} className="row between" style={{ padding: "11px 0" }}><span>{say("clearance", o.check)}</span><Switch on={o.done} label={say("clearance", o.check)} onChange={(v) => ask({ title: v ? "Record this check as done" : "Take this check back", about: `${say("clearance", o.check)}.`, path: "/admin/gate", method: "PUT", body: { other_checks: { [o.check]: v } }, done: v ? "Recorded." : "Taken back." })} /></li>)}</ul></Glass>
      <Glass label="Review"><Head title="The review">{d.reviewed_on ? `Last on ${day(d.reviewed_on)}, by ${d.reviewed_by}.${d.recorded_by ? ` Recorded by ${person(d.recorded_by)}.` : ""}` : "None is recorded."}</Head><div className="row wrap" style={{ alignItems: "flex-end" }}><div className="grow"><Field label="Who reviewed it"><input className="input" value={who} onChange={(e) => setBy(e.target.value)} placeholder="A name or a team" /></Field></div><Button kind="primary" icon="check" disabled={!who.trim()} onClick={() => ask({ title: "Record the review", about: `Reviewed by ${who.trim()}, today.`, go: "Record", path: "/admin/gate", method: "PUT", body: { reviewed_by: who.trim(), reviewed_on: new Date().toISOString().slice(0, 10) }, done: "Recorded." })}>Record the review</Button></div></Glass>
      {dialog}
    </>
  );
}

/* ---------- privacy ---------- */
function Privacy() {
  const r = useApi("/admin/privacy"), d = r.data, me = useMe(), [open, setOpen] = useState<"hold" | "lift" | "erase" | null>(null), [who, setWho] = useState(""), [none, setNone] = useState(false), [sure, setSure] = useState(false);
  if (!d) return pending(r);
  const typed = (v: string) => { setWho(v); setNone(false); setSure(false); };
  const T = { hold: "Place a hold", lift: "Lift a hold", erase: "Erase one person's records" }, close = () => { setOpen(null); typed(""); };
  return (
    <>
      <div className="grid cols-2">
        <Glass label="Legal hold"><Head title="Legal hold" aside={d.hold_everyone ? <Chip tone="warning" icon="lock">Holds everything</Chip> : d.held_people ? <Chip tone="warning" icon="lock">{count(d.held_people, "person", "people")}</Chip> : <Chip>None</Chip>}>While a hold is in place, nothing it covers is removed, whatever the age of the record.</Head>
          {d.hold_everyone && <p className="muted small">{typeof d.hold_everyone === "object" ? <>{d.hold_everyone.reason}{d.hold_everyone.by ? `, ${person(d.hold_everyone.by)}` : ""}</> : String(d.hold_everyone)}</p>}
          <div className="row end" style={{ marginTop: 12 }}>{can(me, "governance") && (d.hold_everyone || d.held_people > 0) && <Button onClick={() => setOpen("lift")}>Lift a hold</Button>}<Button kind="primary" icon="lock" onClick={() => setOpen("hold")}>Place a hold</Button></div>{!can(me, "governance") && <p className="small faint">Only governance lifts one.</p>}</Glass>
        <Glass label="Erasure"><Head title="Erase one person's records" aside={d.to_erase ? <Chip icon="clock">{num(d.to_erase)} in progress</Chip> : undefined}>Removes the questions, answers and feedback of one person for good, also from what was learned. A second admin has to agree. The log keeps that it was done, not for whom.</Head><div className="row end" style={{ marginTop: 12 }}>{can(me, "admin") ? <Button kind="danger" icon="x" onClick={() => setOpen("erase")}>Ask for an erasure</Button> : <p className="small faint">Only an admin asks for one.</p>}</div></Glass>
      </div>
      {open && <Ask title={T[open]} go={{ hold: "Place it", lift: "Lift it", erase: "Ask for it" }[open]} kind={open === "erase" ? "danger" : "primary"} keep={`privacy:${open}`} ready={open !== "erase" || !!who.trim()} onClose={close}
        send={async (reason) => {
          const body = { reason, ...(who.trim() ? { person: who.trim() } : {}), ...(sure ? { confirm_none: true } : {}) };
          try {
            const x = open === "erase" ? await change("/admin/privacy/erase", "POST", body, "Their records are being removed.") : await change("/admin/privacy/hold", "POST", { ...body, on: open === "hold" }, open === "hold" ? "The hold is in place." : "The hold is lifted.");
            r.reload(); me.refresh?.();
            const on = x.body.questions != null ? ` On record for this address: ${count(x.body.questions, "question")} in ${count(x.body.cases || 0, "case")}.` : "";
            return (open === "erase" && erased(x.body.result)) || x.text + on;
          } catch (e: any) { if (e.status === 409 && open !== "lift" && who.trim() && /^Nothing is on record/.test(e.message)) setNone(true); throw e; } }}>
        {open === "erase" && <Banner tone="warning">This cannot be undone.</Banner>}
        <Field label="Whose records" hint={open === "erase" ? "Their address. It is hashed at once and not kept." : "Their address. Leave it empty for everyone."}><input className="input" value={who} onChange={(e) => typed(e.target.value)} placeholder="name@company.com" autoComplete="off" /></Field>
        {none && <label className="row"><input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} />The address is right. Go on although nothing was found.</label>}</Ask>}
    </>
  );
}

const TABS: [string, string, () => any][] = [["sources", "Sources", Sources], ["modes", "Approval modes", Modes], ["flags", "Switches", Flags], ["gate", "Compliance", Gate], ["privacy", "Privacy", Privacy]];
export function Admin() {
  const me = useMe(), [q, setQ] = useSearchParams(), all = can(me, "admin"), tabs = all ? TABS : can(me, "governance") ? TABS.slice(4) : [], tab = tabs.find(([k]) => k === q.get("tab")) || (all && me.sources_attached ? tabs[1] : tabs[0]);
  if (!tab) return <div className="page"><PageHead title="Admin" /><Glass><Empty icon="lock">This page is for admins.</Empty></Glass></div>;
  const Tab = tab[2];
  return (
    <div className="page"><PageHead title="Admin" name={tab[1] + ", Admin"} actions={tabs.length > 1 && <Segmented tabs="admin" label="Part of Admin" value={tab[0]} onChange={(v) => setQ({ tab: v }, { replace: true })} options={tabs.map(([value, label]) => ({ value, label }))} />}>{all ? "Which tables Arbiter reads, how a fix is approved, and what is switched on. Every change is in the activity log." : "Holds on what is kept, and erasures."}</PageHead>
      {tabs.length > 1 ? <Panel tabs="admin" value={tab[0]}><div className="page"><Tab /></div></Panel> : <Tab />}</div>
  );
}
