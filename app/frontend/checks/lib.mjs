/* Shared by the browser checks. They drive the built app in a real browser against a server somebody has started:
   ARBITER_MODE=sim ARBITER_DB=<a file of your own> python -m uvicorn app.backend.main:app --port 8101
   Playwright is not a dependency of the app: install it anywhere and point NODE_PATH at it. */
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
export const here = dirname(fileURLToPath(import.meta.url));
export const BASE = process.env.ARBITER_URL || "http://127.0.0.1:8101";
export const OUT = process.env.CHECK_OUT || join(here, "..", "node_modules", ".checks");
export const ROLES = ["admin", "approver", "reviewer", "governance", "none"];
export const THEMES = ["dark", "light"];
export const WIDTHS = { wide: 1480, tablet: 900, phone: 390 };
export const AXE = readFileSync(require.resolve("axe-core/axe.min.js"), "utf8");

export async function browser() {
  let pw;
  try { pw = require("playwright"); } catch { console.error("Playwright was not found. Install it outside the app and set NODE_PATH to its node_modules."); process.exit(2); }
  return pw.chromium.launch();
}

/** One person: a role, a name of their own (so that the rate limit is theirs) and a theme. */
export async function person(b, { role = "admin", user = "", theme = "dark", width = 1440, height = 900, still = false } = {}) {
  const ctx = await b.newContext({ viewport: { width, height }, reducedMotion: still ? "reduce" : "no-preference" });
  await ctx.addInitScript(([role, user, theme]) => {
    localStorage.setItem("arbiter.devRole", role); localStorage.setItem("arbiter.theme", theme);
    if (user) localStorage.setItem("arbiter.devUser", user);
  }, [role, user, theme]);
  if (user) await ctx.setExtraHTTPHeaders({ "x-arbiter-dev-user": user });
  const page = await ctx.newPage();
  page.faults = [];
  page.on("pageerror", (e) => page.faults.push(`script error: ${e.message}`));
  page.on("console", (m) => m.type() === "error" && !/status of (403|404|400|409)/.test(m.text()) && page.faults.push(`console: ${m.text().slice(0, 200)}`));
  page.on("response", (r) => r.url().includes("/api/") && r.status() >= 400 && page.faults.push(`${r.status()} ${r.request().method()} ${new URL(r.url()).pathname}`));
  return page;
}

export async function get(path, role = "admin", user = "check.setup@example.invalid", init = {}) {
  const r = await fetch(BASE + "/api" + path, { ...init, headers: { "x-arbiter-dev-role": role, "x-arbiter-dev-user": user, "content-type": "application/json" }, body: init.body ? JSON.stringify(init.body) : undefined });
  return { status: r.status, body: await r.json().catch(() => null) };
}

/** Wait until the page has its answers and nothing is still arriving. */
export async function settled(page) {
  await page.waitForSelector("main", { timeout: 60000 }).catch(() => {});
  await page.waitForFunction(() => !document.querySelector("[aria-busy='true'], .skeleton"), null, { timeout: 60000 }).catch(() => page.faults.push("still loading after a minute"));
  await page.waitForTimeout(150);
}

export async function axe(page, off = []) {
  if (!(await page.evaluate(() => !!window.axe))) await page.evaluate(AXE);
  return page.evaluate(async (off) => {
    const r = await window.axe.run(document, { resultTypes: ["violations", "incomplete"], rules: Object.fromEntries(off.map((k) => [k, { enabled: false }])) });
    const brief = (v) => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.length, first: v.nodes.slice(0, 4).map((n) => ({ at: n.target.join(" "), html: n.html.slice(0, 160), why: (n.any[0] || n.all[0] || n.none[0])?.message })) });
    return { violations: r.violations.map(brief), unsure: r.incomplete.map((v) => ({ id: v.id, nodes: v.nodes.length })) };
  }, off);
}

export function save(name, data) { mkdirSync(OUT, { recursive: true }); writeFileSync(join(OUT, name), typeof data === "string" ? data : JSON.stringify(data, null, 1)); return join(OUT, name); }
export function finish(problems, said) { console.log(said); for (const p of problems.slice(0, 60)) console.log("  - " + p); if (problems.length) { console.log(`${problems.length} problem(s)`); process.exitCode = 1; } }

/** A fix that was taken back here and may still be live at its target, or undefined. */
export async function mayBeLive(role, user) {
  for (let page = 1, pages = 1; page <= pages; page++) {
    const d = (await get(`/desk/items?list=decided&page_size=200&page=${page}`, role, user)).body, f = d.items.find((x) => x.taken_back && x.taken_back.live !== false);
    if (f) return f;
    pages = d.pages;
  }
}
