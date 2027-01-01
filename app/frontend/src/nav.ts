/* Every page of the app, once: the side bar, the command palette and the titles all read it. `roles` says who can use
   the page at all; the server decides again on every request. */
export type Page = { to: string; label: string; icon: string; group: string; sub: string; roles: string[]; count?: string };

export const STAFF = ["admin", "approver", "reviewer", "governance"];
const DESKS = ["admin", "approver", "reviewer"];
export const PAGES: Page[] = [
  { group: "Work", to: "/", label: "Overview", icon: "pulse", sub: "What needs somebody today", roles: STAFF },
  { group: "Work", to: "/cases", label: "Cases", icon: "cases", sub: "Every problem and where it stands", roles: STAFF, count: "open_cases" },
  { group: "Work", to: "/desk", label: "Approval desk", icon: "desk", sub: "Fixes waiting for a decision", roles: STAFF, count: "awaiting_approval" },
  { group: "Work", to: "/changes", label: "Changes", icon: "changes", sub: "Changes that take two people", roles: ["admin", "governance"], count: "changes_waiting" },
  { group: "Work", to: "/second-looks", label: "Second looks", icon: "eye", sub: "Verdicts drawn at random to be read again", roles: DESKS },
  { group: "Work", to: "/recalls", label: "Recall register", icon: "recall", sub: "Wrong answers people received", roles: STAFF, count: "recalls_pending" },
  { group: "Insight", to: "/ledger", label: "Trust ledger", icon: "ledger", sub: "Trust in each table and agent", roles: STAFF },
  { group: "Insight", to: "/regions", label: "Failure regions", icon: "region", sub: "How far each failure reaches", roles: STAFF },
  { group: "Insight", to: "/beliefs", label: "Belief gaps", icon: "belief", sub: "Where people expect another figure", roles: STAFF },
  { group: "Insight", to: "/contested", label: "Metric definitions", icon: "scale", sub: "Metrics the organization defines in two ways", roles: STAFF },
  { group: "Agents", to: "/board", label: "Agent board", icon: "board", sub: "What the agents said to each other", roles: STAFF },
  { group: "Agents", to: "/friday", label: "FRIDAY and agents", icon: "friday", sub: "Thirteen specialists, their charters and records", roles: STAFF },
  { group: "Agents", to: "/learning", label: "Learning", icon: "learn", sub: "What was learned and what is proposed", roles: STAFF, count: "proposals_waiting" },
  { group: "Agents", to: "/quality", label: "Quality", icon: "quality", sub: "How often the rules are right", roles: STAFF },
  { group: "System", to: "/health", label: "System health", icon: "gauge", sub: "Targets, queue and dependencies", roles: STAFF },
  { group: "System", to: "/incidents", label: "Incidents", icon: "warn", sub: "What is broken, who has it, what to do", roles: STAFF },
  { group: "System", to: "/ops", label: "Operations", icon: "ops", sub: "Stop switch, jobs, escapes and spend", roles: DESKS },
  { group: "System", to: "/audit", label: "Audit trail", icon: "db", sub: "Everything anyone or anything did", roles: ["admin", "governance"] },
  { group: "System", to: "/admin", label: "Admin", icon: "admin", sub: "Sources, approval modes, switches, privacy", roles: ["admin", "governance"] },
  { group: "You", to: "/inbox", label: "Owner inbox", icon: "inbox", sub: "What waits for each owner", roles: STAFF },
  { group: "You", to: "/my-feedback", label: "My feedback", icon: "me", sub: "What happened to the feedback you gave", roles: [] },
];
export const mine = (roles: string[]) => PAGES.filter((p) => !p.roles.length || p.roles.some((r) => roles.includes(r)));
export const pageAt = (path: string) => PAGES.find((p) => (p.to === "/" ? path === "/" : path === p.to || path.startsWith(p.to + "/")));
