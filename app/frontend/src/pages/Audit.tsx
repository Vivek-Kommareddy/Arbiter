import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate, useSearchParams } from "react-router-dom";
import { devRole, useApi } from "../api";
import { can, useMe } from "../App";
import { Banner, Button, Chip, Glass, Loading, Problem, useToast } from "../ui";
import { PageHead } from "./common";
import "../enterprise.css";

/* The audit trail: the append-only activity log, searchable. Filters live in the address bar, so a filtered view
   can be sent to someone, and the export carries exactly the filters on screen. */

const KEYS = ["q", "actor", "action", "subject", "since", "until"] as const;
type Filters = Record<(typeof KEYS)[number], string>;
const stamp = (iso: string) => new Date(iso).toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
const oneLine = (d: any) => { const s = d && Object.keys(d).length ? JSON.stringify(d) : ""; return s.length > 140 ? s.slice(0, 140) + "…" : s; };

function Drawer({ entry, onClose, open }: { entry: any; onClose: () => void; open: (path: string) => void }) {
  const toast = useToast();
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);
  const full = JSON.stringify({ activity_id: entry.activity_id, time: entry.time, actor: entry.actor, action: entry.action, subject: entry.subject, cost: entry.cost, detail: entry.detail }, null, 2);
  const subject: string = entry.subject || "";
  const link = subject.startsWith("case_") ? `/cases/${subject}` : subject.startsWith("inc-") ? `/incidents/${subject}` : null;
  return createPortal(
    <>
      <div className="ent-drawer-veil" onMouseDown={onClose} />
      <aside className="ent-drawer" role="dialog" aria-modal="true" aria-label="Log entry">
        <div className="row between" style={{ alignItems: "flex-start" }}>
          <div style={{ minWidth: 0 }}><div className="row wrap"><Chip tone="accent">{entry.action}</Chip></div>
            <div className="mono faint" style={{ fontSize: 11.5, marginTop: 8 }}>{entry.activity_id}</div></div>
          <Button kind="ghost" size="sm" icon="x" onClick={onClose} title="Close" />
        </div>
        <div className="body">
          <dl className="kv">
            <dt>When</dt><dd className="num">{stamp(entry.time)}<div className="mono faint" style={{ fontSize: 11.5, fontWeight: 400 }}>{entry.time}</div></dd>
            <dt>Who</dt><dd>{entry.actor || "–"}</dd>
            <dt>Action</dt><dd className="mono" style={{ fontSize: 12.5 }}>{entry.action}</dd>
            <dt>Subject</dt><dd className="mono" style={{ fontSize: 12.5 }}>{subject ? link ? <button className="ent-link mono" onClick={() => open(link)}>{subject}</button> : subject : "–"}</dd>
            <dt>Cost</dt><dd className="num">{entry.cost ? `${entry.cost.toFixed(2)} units` : "–"}</dd>
          </dl>
          {entry.masked?.length ? <Banner tone="warning">{entry.masked.length === 1 ? "One field is" : `${entry.masked.length} fields are`} withheld ({entry.masked.join(", ")}): the audit trail never shows text that could be someone's question, or a credential.</Banner> : null}
          <div>
            <div className="row between" style={{ marginBottom: 8 }}><h3>The whole entry</h3>
              <Button size="sm" onClick={async () => { try { await navigator.clipboard.writeText(full); toast("Copied.", "good"); } catch { toast("Could not copy.", "critical"); } }}>Copy JSON</Button></div>
            <pre className="ent-json">{full}</pre>
          </div>
          <p className="faint" style={{ fontSize: 12 }}>The log is append-only. This entry cannot be changed or deleted, by people or by agents.</p>
        </div>
      </aside>
    </>, document.body);
}

export function Audit() {
  const [params, setParams] = useSearchParams();
  const me = useMe();
  const allowed = can(me, "governance", "admin");
  const go = useNavigate();
  const toast = useToast();
  const applied = useMemo(() => Object.fromEntries(KEYS.map((k) => [k, params.get(k) || ""])) as Filters, [params]);
  const page = Math.max(1, Number(params.get("page")) || 1);
  const [draft, setDraft] = useState<Filters>(applied);
  const [entry, setEntry] = useState<any>(null);
  const [exporting, setExporting] = useState("");
  useEffect(() => setDraft(applied), [applied]);
  const qs = useMemo(() => { const p = new URLSearchParams(); KEYS.forEach((k) => applied[k] && p.set(k, applied[k])); return p; }, [applied]);
  const { data, error, loading, reload } = useApi(allowed ? `/audit?${qs.toString()}${qs.toString() ? "&" : ""}page=${page}&page_size=50` : null) as any;

  const apply = (f: Filters, p = 1) => { const next = new URLSearchParams(); KEYS.forEach((k) => f[k].trim() && next.set(k, f[k].trim())); if (p > 1) next.set("page", String(p)); setParams(next); };
  const set = (k: keyof Filters, v: string, now = false) => { const f = { ...draft, [k]: v }; setDraft(f); if (now) apply(f); };
  const active = KEYS.filter((k) => applied[k]);
  const dirty = KEYS.some((k) => draft[k].trim() !== applied[k]);

  const download = async (format: "csv" | "jsonl") => {
    setExporting(format);
    try {
      const p = new URLSearchParams(qs); p.set("format", format);
      const res = await fetch(`/api/audit/export?${p.toString()}`, { headers: { "X-Arbiter-Dev-Role": devRole() } });
      if (!res.ok) { let d = res.statusText; try { d = (await res.json()).detail; } catch { /* not JSON */ } throw new Error(d); }
      const blob = await res.blob(), url = URL.createObjectURL(blob), a = document.createElement("a");
      a.href = url; a.download = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "")?.[1] || `arbiter-audit.${format}`;
      document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
      const cut = res.headers.get("X-Arbiter-Export-Truncated") === "true";
      toast(cut ? `Exported the newest ${Number(res.headers.get("X-Arbiter-Export-Cap")).toLocaleString()} of ${Number(res.headers.get("X-Arbiter-Export-Matched")).toLocaleString()} entries. Narrow the time range for the rest.` : "Exported. The export is itself in the log.", cut ? "info" : "good");
      reload();
    } catch (e: any) { toast(e.message, "critical"); }
    setExporting("");
  };

  if (!allowed) return (
    <div className="page ent-page"><PageHead title="Audit trail">Everything a person or an agent did, in the order it happened.</PageHead>
      <Banner tone="info" icon="lock"><b>The audit trail is for governance and admins.</b> It shows who did what across every case. Ask an admin for the governance role if you need it; your own actions are logged either way.</Banner></div>
  );
  if (error && !data) return <Problem error={error} retry={reload} />;
  if (!data) return <Loading rows={4} />;
  const over = data.total > data.export_max;
  return (
    <div className="page ent-page">
      <PageHead title="Audit trail" actions={<>
        <Button icon="down" disabled={!!exporting || !data.total} onClick={() => download("csv")} title="Download these entries as CSV">{exporting === "csv" ? "Exporting…" : "Export CSV"}</Button>
        <Button icon="down" disabled={!!exporting || !data.total} onClick={() => download("jsonl")} title="Download these entries as JSON lines">{exporting === "jsonl" ? "Exporting…" : "Export JSONL"}</Button>
      </>}>
        Everything a person or an agent did, in the order it happened. The log is append-only and is kept without limit. An export carries the filters on this screen, stops at {data.export_max.toLocaleString()} entries, and is written to the log with your name.
      </PageHead>

      <Glass>
        <form className="ent-filters" onSubmit={(e) => { e.preventDefault(); apply(draft); }}>
          <div className="field"><label htmlFor="au-q">Text in the detail</label><input id="au-q" className="input" value={draft.q} onChange={(e) => set("q", e.target.value)} placeholder="a reason, a rule, an error…" /></div>
          <div className="field"><label htmlFor="au-actor">Who</label><input id="au-actor" className="input" list="au-actors" value={draft.actor} onChange={(e) => set("actor", e.target.value)} placeholder="person or agent" />
            <datalist id="au-actors">{data.facets.actors.map((a: any) => <option key={a.actor} value={a.actor} />)}</datalist></div>
          <div className="field"><label htmlFor="au-action">Action starts with</label><input id="au-action" className="input" list="au-actions" value={draft.action} onChange={(e) => set("action", e.target.value)} placeholder="fix.  verdict.  incident." />
            <datalist id="au-actions">{data.facets.groups.map((g: any) => <option key={g.prefix} value={g.prefix + "."} />)}{data.facets.actions.map((a: any) => <option key={a.action} value={a.action} />)}</datalist></div>
          <div className="field"><label htmlFor="au-subject">Subject or case id</label><input id="au-subject" className="input" value={draft.subject} onChange={(e) => set("subject", e.target.value)} placeholder="case_…  fix_…" /></div>
          <div className="field"><label htmlFor="au-since">From</label><input id="au-since" className="input" type="date" value={draft.since.slice(0, 10)} onChange={(e) => set("since", e.target.value, true)} /></div>
          <div className="field"><label htmlFor="au-until">To</label><input id="au-until" className="input" type="date" value={draft.until.slice(0, 10)} onChange={(e) => set("until", e.target.value, true)} /></div>
          <div className="row wrap" style={{ gridColumn: "1 / -1", justifyContent: "space-between" }}>
            <div className="row wrap">
              <span className="faint" style={{ fontSize: 12 }}>Often used</span>
              {["fix.", "verdict.", "incident.", "agent.", "guard.", "setting.changed", "restricted.viewed", "audit.exported"].map((a) => <button type="button" key={a} className="chip" aria-pressed={applied.action === a} onClick={() => apply({ ...draft, action: applied.action === a ? "" : a })}>{a}</button>)}
            </div>
            <div className="row">{active.length ? <Button size="sm" kind="ghost" icon="x" onClick={() => setParams(new URLSearchParams())}>Clear</Button> : null}<Button size="sm" kind={dirty ? "primary" : ""} type="submit" icon="search">Search</Button></div>
          </div>
        </form>
      </Glass>

      {over && <Banner tone="info">{data.total.toLocaleString()} entries match. An export stops at the newest {data.export_max.toLocaleString()}; narrow the time range to get the rest in a second file.</Banner>}

      <Glass pad={false} style={{ padding: "14px 10px 8px" }}>
        <div className="row between wrap" style={{ padding: "0 12px 10px" }}>
          <h2>{data.total.toLocaleString()} entr{data.total === 1 ? "y" : "ies"}{active.length ? " match" : ""}</h2>
          <span className="faint" style={{ fontSize: 12 }}>{loading ? "Loading…" : "Newest first. Press a row for the whole entry."}</span>
        </div>
        {data.entries.length ? (
          <div className="ent-audit"><table className="t">
            <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Subject</th><th>Detail</th><th className="r">Cost</th></tr></thead>
            <tbody>{data.entries.map((x: any) => (
              <tr key={x.activity_id} tabIndex={0} aria-selected={entry?.activity_id === x.activity_id} onClick={() => setEntry(x)} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), setEntry(x))}>
                <td className="time">{stamp(x.time)}</td><td style={{ whiteSpace: "nowrap" }}>{x.actor}</td><td><Chip>{x.action}</Chip></td>
                <td><div className="subject">{x.subject || "–"}</div></td><td><div className="detail">{oneLine(x.detail) || "–"}</div></td><td className="r num">{x.cost ? x.cost.toFixed(2) : "–"}</td>
              </tr>))}</tbody>
          </table></div>
        ) : <div className="empty">No entry matches these filters.</div>}
      </Glass>

      <div className="ent-pager">
        <span className="num">{data.total ? `${((data.page - 1) * data.page_size + 1).toLocaleString()} to ${Math.min(data.total, data.page * data.page_size).toLocaleString()} of ${data.total.toLocaleString()}` : "0 entries"} · filter lists are built from the newest {data.facets.sample.toLocaleString()} entries</span>
        <span className="row"><Button size="sm" icon="back" disabled={data.page <= 1} onClick={() => apply(applied, data.page - 1)} title="Newer entries" /><span className="num">Page {data.page.toLocaleString()} of {data.pages.toLocaleString()}</span><Button size="sm" icon="arrow" disabled={data.page >= data.pages} onClick={() => apply(applied, data.page + 1)} title="Older entries" /></span>
      </div>
      {entry && <Drawer entry={entry} onClose={() => setEntry(null)} open={(p) => { setEntry(null); go(p); }} />}
    </div>
  );
}
