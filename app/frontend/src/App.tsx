import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { role, useApi, useUnread, user } from "./api";
import { mine, Page, pageAt } from "./nav";
import { Aurora, Banner, Button, Chip, Empty, Glass, Holds, Icon, Loading, Problem, Sheet, Toasts } from "./ui";
import { person } from "./format";
import { count } from "./format";
import { say, serve, words } from "./words";
import { Overview } from "./pages/Overview";
import { Cases } from "./pages/Cases";
import { CaseDetail } from "./pages/CaseDetail";
import { Desk } from "./pages/Desk";
import { Changes } from "./pages/Changes";
import { SecondLooks } from "./pages/SecondLooks";
import { Ledger, Regions } from "./pages/Ledger";
import { Recalls } from "./pages/Recalls";
import { Beliefs, Metrics } from "./pages/Governance";
import { Inbox, MyFeedback } from "./pages/People";
import { Ops } from "./pages/Ops";
import { Admin } from "./pages/Admin";
import { Health, Quality } from "./pages/Scale";
import { IncidentDetail, Incidents } from "./pages/Incidents";
import { Audit } from "./pages/Audit";
import { AgentBoard, Friday } from "./pages/Agents";
import { Learning } from "./pages/Learning";
import { CommandPalette } from "./pages/Search";

export const MeCtx = createContext<any>(null);
export const useMe = () => useContext(MeCtx);
export const can = (me: any, ...roles: string[]) => roles.some((r) => me?.roles?.includes(r));

/* The simulator plays a workspace with several people in it. Changes that take two admins need two of them. */
const PEOPLE: [string, string, string][] = [
  ["admin", "priya.admin@example.invalid", "Priya, admin with every role"], ["admin", "marcus.admin@example.invalid", "Marcus, the second admin"], ["approver", "dana.approver@example.invalid", "Dana, approver"],
  ["reviewer", "amara.reviewer@example.invalid", "Amara, reviewer"], ["governance", "noor.governance@example.invalid", "Noor, governance"], ["none", "finance.01@example.invalid", "A person who gave feedback"],
];

function Nav({ pages, counts, onGo }: { pages: Page[]; counts: any; onGo?: () => void }) {
  const nav = useRef<HTMLElement>(null);
  const loc = useLocation();
  // The active item is marked by a drop of liquid. It is moved with a transform, so no layout runs.
  const [drop, setDrop] = useState<{ top: number; on: boolean }>({ top: 0, on: false });
  useLayoutEffect(() => {
    const el = nav.current?.querySelector<HTMLElement>("a.active");
    if (!el) return setDrop((b) => ({ ...b, on: false }));
    setDrop({ top: el.offsetTop, on: true });
    el.scrollIntoView?.({ block: "nearest" });
  }, [loc.pathname, pages.length]);
  useEffect(() => {      // a lower window has tighter rows: the drop stays under its item
    if (!nav.current || typeof ResizeObserver === "undefined") return;
    const o = new ResizeObserver(() => { const el = nav.current?.querySelector<HTMLElement>("a.active"); if (el) setDrop({ top: el.offsetTop, on: true }); });
    o.observe(nav.current.firstElementChild!);
    return () => o.disconnect();
  }, []);
  const groups = [...new Set(pages.map((p) => p.group))];
  return (
    <nav className="nav" ref={nav} aria-label="Main">
      <div className="nav-inner">
        <i className="nav-drop" aria-hidden="true" style={{ transform: `translate3d(0, ${drop.top}px, 0)`, opacity: drop.on ? 1 : 0 }} />
        {groups.map((g) => (
          <div key={g} role="group" aria-label={g}>
            <div className="nav-group" aria-hidden="true">{g}</div>
            {pages.filter((p) => p.group === g).map((p) => (
              <NavLink key={p.to} to={p.to} end={p.to === "/"} onClick={onGo}>
                <Icon name={p.icon} /><span className="grow">{p.label}</span>
                {p.count && counts?.[p.count] ? <span className="count num">{counts[p.count]}</span> : null}
              </NavLink>
            ))}
          </div>
        ))}
      </div>
    </nav>
  );
}

const Brand = () => (
  <div className="brand">
    <div className="brand-mark" aria-hidden="true"><svg viewBox="0 0 38 38"><path d="M19 9l8.5 20h-4l-1.7-4.2h-5.6L14.5 29h-4z M17.6 21.4h2.8L19 17.6z" fill="#fff" fillRule="evenodd" /></svg></div>
    <div><div className="brand-name">Arbiter</div><div className="brand-sub">Feedback for Genie One</div></div>
  </div>
);
const Who = ({ me }: { me: any }) => (
  <div className="who" title={me.email || me.name}>
    <div className="avatar" aria-hidden="true">{(me.name || "?").slice(0, 2).toUpperCase()}</div>
    <div className="grow"><b>{person(me.name)}</b><span>{me.roles.length === 4 ? "Every role" : me.roles.map((r: string) => say("role", r)).join(", ") || "Gave feedback"}</span></div>
  </div>
);

/* Said once for every page: which parts of it came in a form the app does not know. They are left empty, and the rest is as it is. */
function Unread() {
  const lost = useUnread();
  return lost.length ? <div style={{ marginBottom: 16 }}><Banner tone="warning" live><b>{count(lost.length, "part")} of this page could not be read:</b> {lost.map((x) => words(x)).join(", ")}. What you see there as empty is not known. The rest is as it was sent. The app and the server may be of different versions.</Banner></div> : null;
}

export function App() {
  const [theme, setTheme] = useState<"dark" | "light">(() => (localStorage.getItem("arbiter.theme") === "light" ? "light" : "dark"));
  const [menu, setMenu] = useState(false);
  const me = useApi("/me"), meta = useApi("/meta");
  const roles: string[] = me.data?.roles || [], staff = roles.length > 0;
  const overview = useApi(staff ? "/overview" : null), changes = useApi(roles.includes("admin") || roles.includes("governance") ? "/changes?state=waiting" : null);
  if (meta.data?.labels) serve(meta.data.labels);
  const loc = useLocation(), section = "/" + (loc.pathname.split("/")[1] || ""), main = useRef<HTMLElement>(null), first = useRef(true), read = useRef(Date.now());
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem("arbiter.theme", theme); }, [theme]);

  const refresh = useCallback(() => { read.current = Date.now(); me.reload(); overview.reload(); changes.reload(); }, [me.reload, overview.reload, changes.reload]);
  // Another page: its heading is where a keyboard or a screen reader goes on, and the counts are read again.
  const place = /^\/(cases|incidents)\/./.test(loc.pathname) ? loc.pathname : section;
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    main.current?.focus({ preventScroll: true }); main.current?.scrollTo?.(0, 0);
    if (Date.now() - read.current > 15000 || section === "/") refresh();
  }, [place]);      // eslint-disable-line react-hooks/exhaustive-deps

  const here = pageAt(loc.pathname);
  useEffect(() => { if (!here) document.title = "Not found · Arbiter"; }, [here]);
  if (me.error && !me.data) return <main className="alone"><h1>Arbiter</h1><Problem error={me.error} status={me.status} retry={me.reload} /></main>;
  if (!me.data) return <main className="alone"><h1 className="sr">Arbiter</h1><Loading /></main>;
  const who = me.data, pages = mine(roles), counts = { ...overview.data?.kpis, changes_waiting: changes.data?.waiting };
  const as = PEOPLE.find((p) => p[0] === role.get() && p[1] === user.get()) || PEOPLE.find((p) => p[0] === role.get()) || PEOPLE[0];

  return (
    <Toasts>
      <Aurora />
      <MeCtx.Provider value={{ ...who, refresh }}>
        <a className="skip" href="#content" onClick={(e) => { e.preventDefault(); main.current?.focus(); }}>Skip to the content</a>
        <div className="shell">
          <aside className="glass side" aria-label="Arbiter"><Brand /><Nav pages={pages} counts={counts} /><Who me={who} /></aside>
          <div className="main">
            <header className="topbar">
              <span className="menu-button"><Button icon="menu" size="sm" onClick={() => setMenu(true)} title="Menu" expanded={menu} /></span>
              <div className="crumbs">{here ? <><span>{here.group}</span><i aria-hidden="true">/</i><b>{here.label}</b></> : <b>Arbiter</b>}</div>
              <div className="grow" />
              {who.stopped && <Chip tone="critical" icon="stop">Stopped</Chip>}
              {who.safe_mode && <Chip tone="warning" icon="warn">Safe mode</Chip>}
              <CommandPalette />
              {who.sim && <><span className="sim-note"><Chip icon="info" title="A simulated workspace with invented people, questions and figures">Invented data</Chip></span>
                <select className="select as" aria-label="See Arbiter as" value={as[1]} onChange={(e) => { const p = PEOPLE.find((x) => x[1] === e.target.value)!; role.set(p[0]); user.set(p[1]); window.location.assign("/"); }}>
                  {PEOPLE.map((p) => <option key={p[1]} value={p[1]}>{p[2]}</option>)}</select></>}
              <span className="chip env" title="The workspace this runs in">{who.cloud === "azure" ? "Azure" : "AWS"} · {who.region}</span>
              <Button size="sm" icon={theme === "dark" ? "sun" : "moon"} onClick={() => setTheme(theme === "dark" ? "light" : "dark")} title={theme === "dark" ? "Light theme" : "Dark theme"} />
            </header>
            <main className="scroll" id="content" ref={main} tabIndex={-1} key={place}>
              {!who.sources_attached && !loc.pathname.startsWith("/admin") && staff && (
                <div style={{ marginBottom: 16 }}><Banner tone="warning"><b>No trace table is attached yet.</b> Arbiter reads nothing until an admin attaches the tables of Genie One. {roles.includes("admin") && <Link to="/admin" className="link">Open Admin</Link>}</Banner></div>
              )}
              <Unread />
              <Holds><Routes>
                <Route path="/" element={staff ? <Overview data={overview} /> : <Navigate to="/my-feedback" replace />} />
                <Route path="/cases" element={<Cases />} />
                <Route path="/cases/:id" element={<CaseDetail />} />
                <Route path="/desk" element={<Desk />} />
                <Route path="/desk/:id" element={<Desk />} />
                <Route path="/changes" element={<Changes />} />
                <Route path="/second-looks" element={<SecondLooks />} />
                <Route path="/recalls" element={<Recalls />} />
                <Route path="/ledger" element={<Ledger />} />
                <Route path="/regions" element={<Regions />} />
                <Route path="/beliefs" element={<Beliefs />} />
                <Route path="/contested" element={<Metrics />} />
                <Route path="/inbox" element={<Inbox />} />
                <Route path="/my-feedback" element={<MyFeedback />} />
                <Route path="/board" element={<AgentBoard />} />
                <Route path="/friday" element={<Friday />} />
                <Route path="/learning" element={<Learning />} />
                <Route path="/health" element={<Health />} />
                <Route path="/quality" element={<Quality />} />
                <Route path="/incidents" element={<Incidents />} />
                <Route path="/incidents/:id" element={<IncidentDetail />} />
                <Route path="/audit" element={<Audit />} />
                <Route path="/ops" element={<Ops />} />
                <Route path="/admin" element={<Admin />} />
                <Route path="*" element={<div className="page"><h1>There is no such page</h1><Glass label="Nothing here"><Empty icon="search">The address may be old. <Link className="link" to="/">Go to the start</Link></Empty></Glass></div>} />
              </Routes></Holds>
            </main>
          </div>
        </div>
        {menu && <Sheet className="glass menu" label="Menu" onClose={() => setMenu(false)}><div className="menu-in"><div className="row between"><Brand /><Button kind="ghost" size="sm" icon="x" title="Close the menu" onClick={() => setMenu(false)} /></div><Nav pages={pages} counts={counts} onGo={() => setMenu(false)} /><Who me={who} /></div></Sheet>}
      </MeCtx.Provider>
    </Toasts>
  );
}
