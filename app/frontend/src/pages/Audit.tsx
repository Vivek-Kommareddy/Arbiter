import { FormEvent, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { role, useApi, user } from "../api";
import { clock, count, num, stamp, units } from "../format";
import { Coded, Banner, Button, Empty, Field, Glass, Head, pageOf, Pager, pending, Sheet, usePast, useToast } from "../ui";
import { agent, say } from "../words";
import { PageHead, Table } from "./common";

/* The activity log, searchable. The filters live in the address, so a view can be sent to a colleague, and an export
   carries exactly the filters on the screen. */
const KEYS = ["q", "actor", "action", "subject", "since", "until"] as const;
type Filters = Record<(typeof KEYS)[number], string>;
const OFTEN: [string, string][] = [["fix.", "Fixes"], ["verdict.", "Verdicts"], ["change.", "Changes by two people"], ["incident.", "Incidents"], ["guard.", "Guardrails"], ["restricted.viewed", "Restricted records opened"], ["audit.exported", "Exports"]];
const to = (s?: string | null) => (!s ? null : s.startsWith("case_") ? `/cases/${s}` : s.startsWith("fix_") ? `/desk/${s}` : s.startsWith("inc-") ? `/incidents/${s}` : s.startsWith("chg_") ? "/changes?show=all" : null);
const brief = (d: any) => { const s = Object.entries(d || {}).filter(([, v]) => v != null && typeof v !== "object" && !/^[0-9a-f]{32,}$/.test(String(v))).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`).join("; ") || (Object.keys(d || {}).length ? "Open it to read the detail" : ""); return s.length > 150 ? s.slice(0, 150) + "…" : s; };

function Entry({ e, onClose }: { e: any; onClose: () => void }) {
  const toast = useToast(), full = JSON.stringify({ activity_id: e.activity_id, time: e.time, actor: e.actor, action: e.action, subject: e.subject, cost: e.cost, detail: e.detail }, null, 2), link = to(e.subject);
  return (
    <Sheet className="glass drawer" label="One entry" onClose={onClose}><div className="modal-in">
      <header><h2>{say("action", e.action)}</h2><Button kind="ghost" size="sm" icon="x" onClick={onClose} title="Close" /></header>
      <div className="modal-body">
        <dl className="kv"><dt>When</dt><dd>{stamp(e.time)}</dd><dt>Who</dt><dd title={e.actor}>{e.actor?.includes("@") ? e.actor : agent(e.actor)}</dd><dt>Action</dt><dd className="mono">{e.action}</dd><dt>About</dt><dd className="mono">{e.subject ? link ? <Link className="link" to={link} onClick={onClose}>{e.subject}</Link> : e.subject : "Nothing in particular"}</dd><dt>Cost</dt><dd>{e.cost ? units(e.cost) : "None"}</dd></dl>
        {e.masked?.length > 0 && <Banner tone="warning">{count(e.masked.length, "field")} withheld ({e.masked.join(", ")}): the log never shows what could be somebody's question, or a password.</Banner>}
        <div className="row between"><h3>The entry as stored</h3><Button size="sm" onClick={async () => { try { await navigator.clipboard.writeText(full); toast("Copied."); } catch { toast("Could not copy.", "critical"); } }}>Copy</Button></div>
        <pre className="draft mono" tabIndex={0} aria-label="The entry as stored">{full}</pre>
      </div><footer><p className="small faint grow">This line cannot be changed or deleted.</p></footer></div></Sheet>
  );
}

export function Audit() {
  const [params, setParams] = useSearchParams(), toast = useToast(), applied = useMemo(() => Object.fromEntries(KEYS.map((k) => [k, params.get(k) || ""])) as Filters, [params]), page = pageOf(params);
  const [draft, setDraft] = useState<Filters>(applied), [entry, setEntry] = useState<any>(null), [busy, setBusy] = useState("");
  useEffect(() => setDraft(applied), [applied]);
  const qs = useMemo(() => { const p = new URLSearchParams(); KEYS.forEach((k) => applied[k] && p.set(k, applied[k])); return p; }, [applied]);
  const r = useApi(`/audit?${qs}${qs.size ? "&" : ""}page=${page}&page_size=50`), d = r.data, active = KEYS.some((k) => applied[k]);
  const apply = (f: Filters, p = 1, replace = false) => { const n = new URLSearchParams(); KEYS.forEach((k) => f[k].trim() && n.set(k, f[k].trim())); if (p > 1) n.set("page", String(p)); setParams(n, { replace }); };
  const past = usePast(d, (p) => apply(applied, p, true));
  const field = (k: keyof Filters, label: string, rest: any = {}) => <Field label={label}><input className="input" value={draft[k]} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} {...rest} /></Field>;
  const download = async (format: "csv" | "jsonl") => {
    setBusy(format);
    try {
      const p = new URLSearchParams(qs); p.set("format", format);
      const res = await fetch(`/api/audit/export?${p}`, { headers: { "X-Arbiter-Dev-Role": role.get(), ...(user.get() ? { "X-Arbiter-Dev-User": user.get() } : {}) } });
      if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail || res.statusText);
      const url = URL.createObjectURL(await res.blob()), a = document.createElement("a"), h = res.headers;
      a.href = url; a.download = /filename="([^"]+)"/.exec(h.get("Content-Disposition") || "")?.[1] || `arbiter-audit.${format}`; document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
      const cut = h.get("X-Arbiter-Export-Truncated") === "true", withheld = h.get("X-Arbiter-Export-Withheld");
      toast([cut ? `Exported the newest ${num(Number(h.get("X-Arbiter-Export-Cap")))} of ${num(Number(h.get("X-Arbiter-Export-Matched")))} entries.` : "Exported. The export is itself in the log.", withheld && withheld !== "false" && withheld !== "0" ? "Entries about small groups are left out." : ""].join(" ").trim(), cut ? "info" : "good"); r.reload();
    } catch (e: any) { toast(e.message, "critical"); }
    setBusy("");
  };
  const head = <PageHead title="Audit trail" actions={d && <><Button icon="down" disabled={!!busy || !d.total} onClick={() => download("csv")}>{busy === "csv" ? "Exporting…" : "Export CSV"}</Button><Button icon="down" disabled={!!busy || !d.total} onClick={() => download("jsonl")}>{busy === "jsonl" ? "Exporting…" : "Export JSON"}</Button></>}>Everything a person or an agent did, as it happened. The log only grows. An export carries the filters on this screen and is written to the log under your name.</PageHead>;
  if (!d || past) return <div className="page">{head}{pending({ ...r, data: null }, 4)}</div>;
  return (
    <div className="page">{head}
      <Glass label="Filters"><form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); apply(draft); }}>
        <div className="grid cols-3 keep" style={{ gap: 12 }}>{field("q", "Words in the detail", { placeholder: "A reason, a rule, an error" })}{field("actor", "Who", { list: "au-actors", placeholder: "A person or an agent" })}{field("action", "Action begins with", { list: "au-actions", placeholder: "fix. or verdict." })}{field("subject", "About", { placeholder: "The id of a case or a fix" })}{field("since", "From", { type: "date", value: draft.since.slice(0, 10) })}{field("until", "To", { type: "date", value: draft.until.slice(0, 10) })}</div>
        <datalist id="au-actors">{d.facets.actors.map((a: any) => <option key={a.actor} value={a.actor} />)}</datalist><datalist id="au-actions">{d.facets.groups.map((g: any) => <option key={g.prefix} value={g.prefix + "."} />)}{d.facets.actions.map((a: any) => <option key={a.action} value={a.action}>{say("action", a.action)}</option>)}</datalist>
        <div className="row between wrap"><div className="row wrap" role="group" aria-label="Often used">{OFTEN.map(([a, l]) => <Button key={a} size="sm" pressed={applied.action === a} onClick={() => apply({ ...draft, action: applied.action === a ? "" : a })}>{l}</Button>)}</div><div className="row">{active && <Button size="sm" kind="ghost" icon="x" onClick={() => setParams({})}>Clear</Button>}<Button kind="primary" type="submit" icon="search">Search</Button></div></div></form></Glass>
      {d.some_withheld && <Banner icon="hidden">Entries about small groups are left out: they would show what is withheld elsewhere.</Banner>}
      {d.total > d.export_max && <Banner>{num(d.total)} entries match. An export stops at the newest {num(d.export_max)}: choose a shorter period to get the rest in a second file.</Banner>}
      <Glass label="Entries"><Head title={`${count(d.total, "entry", "entries")}${active ? " match" : ""}`}>Newest first.</Head>
        {d.entries.length ? <Table label="Entries" head={["When", "Who", "What", "About", "Detail"]}>{d.entries.map((x: any) => <tr key={x.activity_id} className="pick"><td className="nowrap faint">{clock(x.time)}</td><td>{agent(x.actor)}</td><td><button type="button" className="link cover-row" onClick={() => setEntry(x)}>{say("action", x.action)}</button></td><td className="mono small faint">{x.subject || ""}</td><td className="small muted" style={{ minWidth: 220 }}><Coded>{brief(x.detail)}</Coded></td></tr>)}</Table> : <Empty icon="search">No entry matches.</Empty>}
        <Pager page={d.page} pages={d.pages} total={d.total} size={d.page_size} onPage={(p) => apply(applied, p)} noun="entry" nouns="entries" /></Glass>
      {entry && <Entry e={entry} onClose={() => setEntry(null)} />}
    </div>
  );
}
