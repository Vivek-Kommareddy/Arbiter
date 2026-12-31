import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { useMe } from "../App";
import { mine } from "../nav";
import { Icon, Sheet } from "../ui";

/* The command palette: one box over pages, cases, fixes, incidents, agents and the audit trail. Ctrl or Cmd + K, or
   "/", opens it from anywhere; the arrows move, Enter goes, Escape closes. What it finds is decided by the server from
   the roles of the caller. Recent searches live in this module's memory only. */

type Item = { id: string; title: string; sub?: string; to: string; icon: string; group: string; recent?: string };
const ICON: Record<string, string> = { case: "cases", fix: "desk", incident: "warn", agent: "friday", audit: "db", feedback: "me", recent: "recall" };
const recent: string[] = [];
const remember = (q: string) => { const t = q.trim(); if (t.length < 2) return; const i = recent.indexOf(t); if (i >= 0) recent.splice(i, 1); recent.unshift(t); recent.length = Math.min(recent.length, 6); };
const typing = (el: EventTarget | null) => { const e = el as HTMLElement | null; return !!e && (/^(INPUT|TEXTAREA|SELECT)$/.test(e.tagName) || e.isContentEditable); };
const mac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform || "");

export function CommandPalette() {
  const me = useMe(), go = useNavigate(), staff = me?.roles?.length > 0;
  const [open, setOpen] = useState(false), [q, setQ] = useState(""), [groups, setGroups] = useState<any[]>([]), [busy, setBusy] = useState(false), [failed, setFailed] = useState<string | null>(null), [at, setAt] = useState(0);
  const input = useRef<HTMLInputElement>(null), list = useRef<HTMLDivElement>(null), seq = useRef(0);
  const show = useCallback(() => { setQ(""); setGroups([]); setFailed(null); setAt(0); setOpen(true); }, []), hide = useCallback(() => { setOpen(false); seq.current++; }, []);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); open ? hide() : !document.querySelector("dialog[open]") && show(); }
      else if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey && !typing(e.target) && !document.querySelector("dialog[open]")) { e.preventDefault(); show(); }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [open, show, hide]);
  useEffect(() => { if (open) input.current?.focus(); }, [open]);

  const text = q.trim();
  useEffect(() => {
    if (!open) return;
    if (text.length < 2) { setGroups([]); setBusy(false); setFailed(null); return; }
    const mineSeq = ++seq.current; setBusy(true);
    const t = setTimeout(async () => {
      try { const r = await api(`/search?q=${encodeURIComponent(text)}`); if (mineSeq === seq.current) { setGroups(r.groups); setFailed(null); } }
      catch (e: any) { if (mineSeq === seq.current) { setGroups([]); setFailed(e.message); } }
      finally { if (mineSeq === seq.current) setBusy(false); }
    }, 170);
    return () => clearTimeout(t);
  }, [text, open]);

  const items: Item[] = useMemo(() => {
    const pages = mine(me?.roles || []).map((p) => ({ id: "page:" + p.to, title: p.label, sub: p.sub, to: p.to, icon: p.icon, group: "Go to" })), needle = text.toLowerCase();
    if (!needle) return [...recent.map((r) => ({ id: "recent:" + r, title: r, sub: "Search again", to: "", icon: ICON.recent, group: "Searched before", recent: r })), ...pages];
    return [...pages.filter((p) => (p.title + " " + p.sub).toLowerCase().includes(needle)).slice(0, 5),
      ...groups.flatMap((g) => g.items.map((i: any) => ({ id: g.type + ":" + i.id, title: i.title, sub: i.sub, to: g.type === "fix" && staff ? `/desk/${i.id}` : i.to, icon: ICON[g.type] || "info", group: g.label })))];
  }, [text, groups, me, open]);      // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setAt((a) => Math.max(0, Math.min(a, items.length - 1))); }, [items.length]);
  useEffect(() => { list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" }); }, [at]);

  const choose = (i?: Item) => { if (!i) return; if (i.recent) { setQ(i.recent); setAt(0); input.current?.focus(); return; } remember(text); hide(); go(i.to); };
  const onKey = (e: React.KeyboardEvent) => {
    const n = items.length, to = { ArrowDown: n ? (at + 1) % n : 0, ArrowUp: n ? (at - 1 + n) % n : 0 }[e.key];
    if (to != null) { e.preventDefault(); setAt(to); } else if (e.key === "Enter") { e.preventDefault(); choose(items[at]); } else if (e.key === "Tab") e.preventDefault();      // the focus stays in the box; the arrows move
  };
  const heads = [...new Set(items.map((i) => i.group))];
  return (
    <>
      <button type="button" className="search-open" onClick={show} aria-haspopup="dialog" aria-keyshortcuts="Control+K /" title="Search everything"><Icon name="search" /><span className="label">Search</span><span className="keys" aria-hidden="true"><kbd>{mac ? "⌘" : "Ctrl"}</kbd><kbd>K</kbd></span></button>
      {open && <Sheet className="glass palette" label="Search Arbiter" onClose={hide}><div className="pal-in" onKeyDown={onKey}>
        <div className="pal-box"><Icon name="search" /><input ref={input} value={q} onChange={(e) => { setQ(e.target.value); setAt(0); }} placeholder={staff ? "A question, a case, a fix, a page" : "Search your feedback"} aria-label="Search" role="combobox" aria-expanded="true" aria-controls="pal-list" aria-activedescendant={items[at] ? "pal-" + at : undefined} aria-autocomplete="list" autoComplete="off" spellCheck={false} /><kbd>Esc</kbd></div>
        <div className="pal-list" id="pal-list" role="listbox" aria-label="Results" ref={list}>
          {heads.map((h) => <div key={h} role="group" aria-label={h}><div className="pal-group" aria-hidden="true">{h}</div>{items.map((i, n) => i.group !== h ? null : (
            <div key={i.id} id={"pal-" + n} role="option" aria-selected={n === at} className="pal-item" onMouseMove={() => n !== at && setAt(n)} onClick={() => choose(i)}><Icon name={i.icon} /><span style={{ minWidth: 0 }}><b>{i.title}</b>{i.sub && <small>{i.sub}</small>}</span>{n === at ? <kbd aria-hidden="true">↵</kbd> : <span />}</div>))}</div>)}
        </div>
        <div className="pal-foot"><span role="status">{failed ? `Search did not answer: ${failed}` : busy ? "Searching…" : !items.length ? `Nothing matches “${text}”.` : staff ? "What you find follows your roles" : "You find your own feedback only"}</span><span style={{ marginLeft: "auto" }}><kbd>↑</kbd><kbd>↓</kbd>move<kbd>↵</kbd>open</span></div>
      </div></Sheet>}
    </>
  );
}
