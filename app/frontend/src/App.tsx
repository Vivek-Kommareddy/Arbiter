import { AgentBoard, Friday, Learning } from "./pages/Agents";
import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { NavLink, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api, devRole, setDevRole, useApi } from "./api";
import { Aurora, Banner, Button, Chip, Icon, Loading, Problem, Toasts } from "./ui";
import { Overview } from "./pages/Overview";
import { Cases } from "./pages/Cases";
import { CaseDetail } from "./pages/CaseDetail";
import { Desk } from "./pages/Desk";
import { Ledger, Regions } from "./pages/Ledger";
import { Recalls } from "./pages/Recalls";
import { Beliefs, Contested } from "./pages/Governance";
import { Inbox, MyFeedback } from "./pages/People";
import { Ops } from "./pages/Ops";
import { Admin } from "./pages/Admin";
import { Health, Quality } from "./pages/Scale";
import { IncidentDetail, Incidents } from "./pages/Incidents";
import { Audit } from "./pages/Audit";
import { CommandPalette } from "./pages/Search";

export const MeCtx = createContext<any>(null);
export const useMe = () => useContext(MeCtx);
export const can = (me: any, ...roles: string[]) => roles.some((r) => me?.roles?.includes(r));

const NAV = [
  { group: "Pulse", items: [{ to: "/", label: "Overview", icon: "pulse" }] },
  { group: "Work", items: [{ to: "/cases", label: "Cases", icon: "cases", count: "open_cases" }, { to: "/desk", label: "Approval desk", icon: "desk", count: "awaiting_approval" }, { to: "/recalls", label: "Recall register", icon: "recall", count: "recalls_pending" }] },
  { group: "Insight", items: [{ to: "/ledger", label: "Trust ledger", icon: "ledger" }, { to: "/regions", label: "Failure regions", icon: "region" }, { to: "/beliefs", label: "Belief gaps", icon: "belief" }, { to: "/contested", label: "Contested definitions", icon: "scale" }] },
  { group: "Agents", items: [{ to: "/board", label: "Agent board", icon: "board" }, { to: "/friday", label: "FRIDAY", icon: "friday" }, { to: "/learning", label: "Learning", icon: "learn", count: "proposals_waiting" }] },
  { group: "People", items: [{ to: "/inbox", label: "Owner inbox", icon: "inbox" }, { to: "/my-feedback", label: "My feedback", icon: "me" }] },
  { group: "System", items: [{ to: "/health", label: "System health", icon: "gauge" }, { to: "/quality", label: "Quality", icon: "quality" }, { to: "/incidents", label: "Incidents", icon: "warn" }, { to: "/ops", label: "Operations", icon: "ops" }, { to: "/audit", label: "Audit trail", icon: "db" },{ to: "/admin", label: "Admin", icon: "admin" }] },
];

// Someone with no role in Arbiter gave feedback and nothing more: they see their own feedback only.
const MINE = [{ group: "People", items: [{ to: "/my-feedback", label: "My feedback", icon: "me" }] }];

function Sidebar({ me, counts }: { me: any; counts: any }) {
  const nav = useRef<HTMLElement>(null);
  const loc = useLocation();
  // The active item is marked by a drop of liquid. It is moved with a transform (no layout runs); the tail blob
  // follows late and the gooey filter in index.html fuses the two while they travel.
  const [blob, setBlob] = useState<{ top: number; on: boolean }>({ top: 0, on: false });
  useLayoutEffect(() => {
    const el = nav.current?.querySelector<HTMLElement>("a.active");
    if (!el) return setBlob((b) => ({ ...b, on: false }));
    setBlob({ top: el.offsetTop, on: true });
    el.scrollIntoView?.({ block: "nearest" });
  }, [loc.pathname, me.roles.length]);
  const at = { transform: `translate3d(0, ${blob.top}px, 0)`, opacity: blob.on ? 1 : 0 };
  return (
    <aside className="glass side">
      <div className="brand">
        <div className="brand-mark"><svg viewBox="0 0 38 38" aria-hidden="true"><path d="M19 9l8.5 20h-4l-1.7-4.2h-5.6L14.5 29h-4z M17.6 21.4h2.8L19 17.6z" fill="#fff" fillRule="evenodd" /></svg></div>
        <div><div className="brand-name">Arbiter</div><div className="brand-sub">Feedback system for Genie One</div></div>
      </div>
      <nav className="nav" ref={nav} aria-label="Main">
        <div className="nav-inner">
          <div className="nav-goo" aria-hidden="true"><i className="nav-blob" style={at} /><i className="nav-blob tail" style={at} /></div>
          <i className="nav-shine" aria-hidden="true" style={at} />
          {(me.roles.length ? NAV : MINE).map((g) => (
            <div key={g.group}>
              <div className="nav-group">{g.group}</div>
              {g.items.map((i: any) => (
                <NavLink key={i.to} to={i.to} end={i.to === "/"}>
                  <Icon name={i.icon} />{i.label}
                  {i.count && counts?.[i.count] ? <span className="count num">{counts[i.count]}</span> : null}
                </NavLink>
              ))}
            </div>
          ))}
        </div>
      </nav>
      <div className="side-foot">
        <div className="who">
          <div className="avatar">{(me.name || "?").slice(0, 2).toUpperCase()}</div>
          <div className="grow"><div style={{ fontWeight: 600, fontSize: 13, overflow: "hidden", textOverflow: "ellipsis" }}>{me.name}</div>
            <div className="roles" aria-label="Roles">{(me.roles.length ? me.roles : ["feedback giver"]).map((r: string) => <span key={r}>{r}</span>)}</div></div>
        </div>
      </div>
    </aside>
  );
}

export function App() {
  const [theme, setTheme] = useState<"dark" | "light">(() => (localStorage.getItem("arbiter.theme") as any) || "dark");
  const me = useApi("/me");
  const overview = useApi("/overview");
  const loc = useLocation();
  const go = useNavigate();
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem("arbiter.theme", theme); }, [theme]);
  useEffect(() => { overview.reload(); me.reload(); /* keep the counts in the side bar current */ }, [loc.pathname]);   // eslint-disable-line
  const crumb = NAV.flatMap((g) => g.items.map((i) => ({ ...i, group: g.group }))).filter((i) => (i.to === "/" ? loc.pathname === "/" : loc.pathname.startsWith(i.to)))[0];

  return (
    <Toasts>
      <Aurora />
      {me.error && !me.data ? <div className="shell" style={{ gridTemplateColumns: "1fr" }}><Problem error={me.error} retry={me.reload} /></div> : !me.data ? <div className="shell" style={{ gridTemplateColumns: "1fr" }}><Loading /></div> : (
        <MeCtx.Provider value={me.data}>
          <div className="shell">
            <Sidebar me={me.data} counts={overview.data?.kpis} />
            <div className="main">
              <header className="topbar">
                <div className="crumbs">{crumb ? <>{crumb.group}<i>/</i><b>{crumb.label}</b></> : "Arbiter"}</div>
                <div className="grow" />
                <CommandPalette />
                {me.data.sim && (
                  <>
                    <Chip tone="accent" icon="info">Invented data · simulated workspace</Chip>
                    <select className="select" style={{ width: "auto", padding: "6px 32px 6px 12px", borderRadius: 11, fontSize: 12.5 }} aria-label="Preview as role" value={devRole()}
                      onChange={(e) => { setDevRole(e.target.value); me.reload(); overview.reload(); go(0); }}>
                      <option value="admin">View as: admin (all roles)</option><option value="approver">View as: approver</option><option value="reviewer">View as: reviewer</option>
                      <option value="governance">View as: governance</option><option value="none">View as: feedback giver</option>
                    </select>
                  </>
                )}
                <span className="chip env" title="Workspace environment"><i className="live-dot" aria-hidden="true" />{me.data.cloud === "azure" ? "Azure Databricks" : "AWS Databricks"} · {me.data.region}</span>
                {!me.data.sim && <Chip icon="user">{me.data.roles.length ? me.data.roles.join(" · ") : "feedback giver"}</Chip>}
                {me.data.stopped && <Chip tone="critical" icon="stop">Stop switch on</Chip>}
                {me.data.safe_mode && <Chip tone="warning" icon="warn">Safe mode</Chip>}
                <Button size="sm" icon={theme === "dark" ? "sun" : "moon"} onClick={() => setTheme(theme === "dark" ? "light" : "dark")} title={theme === "dark" ? "Switch to the light theme" : "Switch to the dark theme"} />
              </header>
              <main className="scroll" key={loc.pathname}>
                {!me.data.sources_attached && !loc.pathname.startsWith("/admin") && (
                  <div style={{ marginBottom: 16 }}><Banner tone="warning"><b>No trace table is attached yet.</b> Arbiter reads nothing until an admin attaches the Genie One trace and annotations tables. <NavLink to="/admin" style={{ textDecoration: "underline" }}>Open Admin → Sources</NavLink></Banner></div>
                )}
                <Routes>
                  <Route path="/" element={me.data.roles.length ? <Overview data={overview} /> : <Navigate to="/my-feedback" replace />} />
                  <Route path="/cases" element={<Cases />} />
                  <Route path="/cases/:id" element={<CaseDetail />} />
                  <Route path="/desk" element={<Desk />} />
                  <Route path="/recalls" element={<Recalls />} />
                  <Route path="/ledger" element={<Ledger />} />
                  <Route path="/regions" element={<Regions />} />
                  <Route path="/beliefs" element={<Beliefs />} />
                  <Route path="/contested" element={<Contested />} />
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
                  <Route path="*" element={<div className="empty">Nothing here.</div>} />
                </Routes>
              </main>
            </div>
          </div>
        </MeCtx.Provider>
      )}
    </Toasts>
  );
}
