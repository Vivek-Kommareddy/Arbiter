import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { can, useMe } from "../App";
import { Icon } from "../ui";
import "../enterprise.css";

/* The command palette: one box over pages, cases, fixes, incidents, agents and audit actions.
   Ctrl or Cmd + K, or "/", opens it from anywhere; arrows move, Enter goes, Esc closes.
   What it finds is decided by the server from the caller's roles. Recent searches live in this module's
   memory only: they are gone on reload and are never written to the browser's storage. */

type Item = { id: string; title: string; sub?: string; to: string; icon: string; group: string; recent?: string };

const ICON: Record<string, string> = { case: "cases", fix: "desk", incident: "warn", agent: "friday", audit: "ledger", feedback: "me", page: "arrow", recent: "recall" };
const STAFF = ["reviewer", "approver", "governance", "admin"];
const PAGES: { to: string; title: string; sub: string; roles?: string[] }[] = [
  { to: "/", title: "Overview", sub: "The pulse of Arbiter", roles: STAFF },
  { to: "/cases", title: "Cases", sub: "Every problem and its state", roles: STAFF },
  { to: "/desk", title: "Approval desk", sub: "Fixes waiting for a decision", roles: STAFF },
  { to: "/recalls", title: "Recall register", sub: "Wrong answers people received", roles: STAFF },
  { to: "/ledger", title: "Trust ledger", sub: "Trust in each asset", roles: STAFF },
  { to: "/board", title: "Agent board", sub: "What the agents said to each other", roles: STAFF },
  { to: "/friday", title: "FRIDAY", sub: "Agent health and the guardrail log", roles: STAFF },
  { to: "/learning", title: "Learning", sub: "Proposed changes", roles: STAFF },
  { to: "/incidents", title: "Incidents", sub: "What is broken, who has it, what to do", roles: STAFF },
  { to: "/audit", title: "Audit trail", sub: "Everything anyone or anything did", roles: ["governance", "admin"] },
  { to: "/health", title: "System health", sub: "Service targets and the queue", roles: STAFF },
  { to: "/quality", title: "Quality", sub: "The evaluation scorecard", roles: STAFF },
  { to: "/ops", title: "Operations", sub: "Stop switch, jobs, spend", roles: ["admin", "reviewer", "approver"] },
  { to: "/admin", title: "Admin", sub: "Sources, switches, approval modes", roles: ["admin"] },
  { to: "/my-feedback", title: "My feedback", sub: "What happened to the feedback you gave" },
];

const recent: string[] = [];      // in memory only
const remember = (q: string) => { const t = q.trim(); if (t.length < 2) return; const i = recent.indexOf(t); if (i >= 0) recent.splice(i, 1); recent.unshift(t); recent.length = Math.min(recent.length, 6); };
const typing = (el: EventTarget | null) => { const e = el as HTMLElement | null; return !!e && (e.tagName === "INPUT" || e.tagName === "TEXTAREA" || e.tagName === "SELECT" || e.isContentEditable); };
const mac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform || "");

export function CommandPalette() {
  const me = useMe();
  const go = useNavigate();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [groups, setGroups] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [at, setAt] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const seq = useRef(0);
  const opener = useRef<HTMLElement | null>(null);

  const show = useCallback(() => { opener.current = document.activeElement as HTMLElement | null; setQ(""); setGroups([]); setFailed(null); setAt(0); setOpen(true); }, []);
  const hide = useCallback(() => { setOpen(false); seq.current++; opener.current?.focus?.(); }, []);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); open ? hide() : show(); }
      else if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey && !open && !typing(e.target) && !document.querySelector('[role="dialog"]')) { e.preventDefault(); show(); }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [open, show, hide]);

  useEffect(() => { if (open) input.current?.focus(); }, [open]);

  const text = q.trim();
  useEffect(() => {
    if (!open) return;
    if (text.length < 2) { setGroups([]); setBusy(false); setFailed(null); return; }
    const mine = ++seq.current;
    setBusy(true);
    const t = setTimeout(async () => {
      try { const r = await api(`/search?q=${encodeURIComponent(text)}`); if (mine === seq.current) { setGroups(r.groups); setFailed(null); } }
      catch (e: any) { if (mine === seq.current) { setGroups([]); setFailed(e.message); } }
      finally { if (mine === seq.current) setBusy(false); }
    }, 170);
    return () => clearTimeout(t);
  }, [text, open]);

  const items: Item[] = useMemo(() => {
    const out: Item[] = [];
    const needle = text.toLowerCase();
    const pages = PAGES.filter((p) => !p.roles || can(me, ...p.roles));
    if (!needle) {
      recent.forEach((r) => out.push({ id: "recent:" + r, title: r, sub: "Search again", to: "", icon: ICON.recent, group: "Recent searches", recent: r }));
      pages.forEach((p) => out.push({ id: "page:" + p.to, title: p.title, sub: p.sub, to: p.to, icon: ICON.page, group: "Go to" }));
      return out;
    }
    pages.filter((p) => (p.title + " " + p.sub).toLowerCase().includes(needle)).slice(0, 4).forEach((p) => out.push({ id: "page:" + p.to, title: p.title, sub: p.sub, to: p.to, icon: ICON.page, group: "Go to" }));
    groups.forEach((g) => g.items.forEach((i: any) => out.push({ id: g.type + ":" + i.id, title: i.title, sub: i.sub, to: i.to, icon: ICON[g.type] || "info", group: g.label })));
    return out;
  }, [text, groups, me, open]);      // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { setAt((a) => Math.max(0, Math.min(a, items.length - 1))); }, [items.length]);
  useEffect(() => { list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" }); }, [at]);

  const choose = (i?: Item) => {
    if (!i) return;
    if (i.recent) { setQ(i.recent); setAt(0); input.current?.focus(); return; }
    remember(text);
    hide();
    go(i.to);
  };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setAt((a) => (items.length ? (a + 1) % items.length : 0)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setAt((a) => (items.length ? (a - 1 + items.length) % items.length : 0)); }
    else if (e.key === "Home") { e.preventDefault(); setAt(0); }
    else if (e.key === "End") { e.preventDefault(); setAt(Math.max(0, items.length - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); choose(items[at]); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); hide(); }
    else if (e.key === "Tab") { e.preventDefault(); }      // focus stays in the box while the palette is open
  };

  let last = "";
  return (
    <>
      <button type="button" className="ent-search-trigger" onClick={show} aria-label="Search Arbiter" aria-haspopup="dialog" title={`Search (${mac ? "⌘" : "Ctrl"} K, or /)`}>
        <Icon name="search" /><span className="label">Search</span><span className="keys" aria-hidden="true"><kbd className="ent-kbd">{mac ? "⌘" : "Ctrl"}</kbd><kbd className="ent-kbd">K</kbd></span>
      </button>
      {open && createPortal(
        <div className="ent-pal-veil" onMouseDown={(e) => e.target === e.currentTarget && hide()}>
          <div className="ent-pal" role="dialog" aria-modal="true" aria-label="Search Arbiter" onKeyDown={onKey}>
            <div className="ent-pal-in">
              <Icon name="search" />
              <input ref={input} value={q} onChange={(e) => { setQ(e.target.value); setAt(0); }} placeholder={me?.roles?.length ? "Search cases, fixes, incidents, agents, pages…" : "Search your feedback…"}
                role="combobox" aria-expanded="true" aria-controls="ent-pal-list" aria-activedescendant={items[at] ? "ent-pal-" + at : undefined} aria-autocomplete="list" autoComplete="off" spellCheck={false} />
              {busy && <span className="faint" style={{ fontSize: 12 }}>Searching…</span>}
              <kbd className="ent-kbd">Esc</kbd>
            </div>
            <div className="ent-pal-list" id="ent-pal-list" role="listbox" aria-label="Results" ref={list}>
              {failed ? <div className="ent-pal-empty" role="alert">Search did not answer: {failed}</div>
                : !items.length ? <div className="ent-pal-empty">{text.length < 2 ? "Type two letters or more." : busy ? "Searching…" : `Nothing matches “${text}”.`}</div>
                : items.map((i, n) => {
                  const head = i.group !== last ? <div className="ent-pal-group" role="presentation" key={"g:" + i.group}>{i.group}</div> : null;
                  last = i.group;
                  return [head, (
                    <button type="button" key={i.id} id={"ent-pal-" + n} role="option" aria-selected={n === at} className="ent-pal-item" tabIndex={-1} onMouseMove={() => n !== at && setAt(n)} onClick={() => choose(i)}>
                      <span className="ico"><Icon name={i.icon} /></span>
                      <span style={{ minWidth: 0 }}><div className="name">{i.title}</div>{i.sub && <div className="sub">{i.sub}</div>}</span>
                      {n === at && <span className="hint">{i.recent ? "search" : "open"} <kbd className="ent-kbd">↵</kbd></span>}
                    </button>
                  )];
                })}
            </div>
            <div className="ent-pal-foot">
              <span><kbd className="ent-kbd">↑</kbd><kbd className="ent-kbd">↓</kbd> move</span><span><kbd className="ent-kbd">↵</kbd> open</span><span><kbd className="ent-kbd">Esc</kbd> close</span>
              <span style={{ marginLeft: "auto" }}>{me?.roles?.length ? "Results follow your roles" : "You see your own feedback only"}</span>
            </div>
          </div>
        </div>, document.body)}
    </>
  );
}
