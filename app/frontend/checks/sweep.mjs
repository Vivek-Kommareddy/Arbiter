/* Every address x role x theme x width: accessibility rules, contrast on the painted glass, script errors, sideways
   scrolling, a page title and one main heading. Pictures are kept with SHOTS=1.
   node checks/sweep.mjs            everything
   DEEP=1 opens every part that folds and measures one place more.
   ONLY=/desk,/cases ROLES=approver THEMES=dark WIDTHS=wide SHOTS=1 node checks/sweep.mjs */
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { axe, BASE, browser, finish, OUT, person, ROLES, save, settled, THEMES, WIDTHS } from "./lib.mjs";
import { contrast } from "./contrast.mjs";
import { routes } from "./routes.mjs";

const pick = (name, all) => (process.env[name] ? process.env[name].split(",") : all);
/* Codes printed as words. Names of tables, metrics and settings are set in the fixed-width face, and what people or agents wrote is theirs. */
const CODES = () => { const out = new Set(), w = document.createTreeWalker(document.querySelector("main"), NodeFilter.SHOW_TEXT); while (w.nextNode()) { const e = w.currentNode.parentElement, m = w.currentNode.textContent.match(/\b[a-z]+(?:_[a-z0-9]+)+\b/g); if (m && e.getClientRects().length && !/mono/i.test(getComputedStyle(e).fontFamily) && !e.closest(".draft, .quote")) m.forEach((x) => out.add(x)); } return [...out]; };
const roles = pick("ROLES", ROLES), themes = pick("THEMES", THEMES), widths = pick("WIDTHS", Object.keys(WIDTHS));
const all = await routes(), list = process.env.ONLY ? all.filter((r) => process.env.ONLY.split(",").some((o) => (o === "/" ? r === "/" : r.startsWith(o)))) : all;
const b = await browser(), blank = await (await b.newContext()).newPage(), rows = [], problems = [];
if (process.env.SHOTS) mkdirSync(join(OUT, "shots"), { recursive: true });
for (const role of roles) {
  const page = await person(b, { role, user: `check.${role}@example.invalid`, still: true });
  for (const route of list) {
    page.faults.length = 0;
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(BASE + route); await settled(page);
    // a role that has no business on a page is told so there: a 403 counts only where the menu offers the page
    const offered = await page.evaluate((r) => !!document.querySelector(`nav a[href="${r}"]`), route), loaded = page.faults.filter((f) => offered || !/^403 /.test(f)), raw = await page.evaluate(CODES), title = await page.title(), heads = await page.locator("h1").count();
    for (const width of widths) for (const theme of themes) {
      await page.setViewportSize({ width: WIDTHS[width], height: width === "phone" ? 844 : 900 });
      await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
      await page.waitForTimeout(350);
      if (process.env.DEEP) { await page.evaluate(() => document.querySelectorAll("main details").forEach((d) => { d.open = true; })); await page.waitForTimeout(150); }
      const a = await axe(page, process.env.LAX ? [] : []), sideways = await page.evaluate(() => { const m = document.querySelector("main") || document.documentElement; return Math.max(m.scrollWidth - m.clientWidth, document.documentElement.scrollWidth - innerWidth); });
      const nav = await page.evaluate(() => [...document.querySelectorAll("nav a, .menu-button button")].some((e) => e.getClientRects().length));
      // the first screen, and one further down: text is measured where it is painted
      let seen = { checked: 0, least: 99, low: [] };
      for (const down of process.env.DEEP ? [0, 0.5, 1] : [0, 1]) {
        await page.evaluate((d) => { const m = document.querySelector("main"); if (m) { m.style.scrollBehavior = "auto"; m.scrollTop = d * (m.scrollHeight - m.clientHeight); } }, down);
        await page.waitForTimeout(250);      // the blur is painted tile by tile
        const c = await contrast(page, blank);
        seen = { checked: seen.checked + c.checked, least: Math.min(seen.least, c.least), low: [...seen.low, ...c.low] };
      }
      const row = { route, role, theme, width, title, heads, sideways, nav, faults: loaded, violations: a.violations, unsure: a.unsure, contrast: seen };
      rows.push(row);
      const at = `${route} ${role} ${theme} ${width}`;
      for (const v of a.violations) problems.push(`${at}: ${v.impact} ${v.id} x${v.nodes}: ${v.first[0]?.at}`);
      for (const l of seen.low) problems.push(`${at}: contrast ${l.ratio} "${l.text}" ${l.at}`);
      if (sideways > 1) problems.push(`${at}: scrolls sideways by ${sideways}px`);
      if (!nav) problems.push(`${at}: no way to another page`);
      if (heads !== 1) problems.push(`${at}: ${heads} main headings`);
      if (process.env.SHOTS) {
        await page.evaluate(() => { const m = document.querySelector("main"); if (m) m.scrollTop = 0; }); await page.waitForTimeout(400);
        const h = await page.evaluate(() => { const m = document.querySelector("main"); return m ? Math.min(6000, Math.max(innerHeight, m.scrollHeight + (innerHeight - m.clientHeight))) : innerHeight; });
        if (process.env.SHOTS === "full") { await page.setViewportSize({ width: WIDTHS[width], height: h }); await page.waitForTimeout(250); }
        await page.screenshot({ path: join(OUT, "shots", `${(route.replace(/\//g, "_") || "_").slice(0, 40)}.${role}.${theme}.${width}.png`) });
      }
    }
    if (raw.length) problems.push(`${route} ${role}: prints ${raw.join(", ")}`);
    for (const f of loaded) problems.push(`${route} ${role}: ${f}`);
  }
  await page.context().close();
}
await b.close();
const n = (f) => rows.reduce((s, r) => s + f(r), 0), bad = (i) => n((r) => r.violations.filter((v) => v.impact === i).length), count = {};
for (const r of rows) for (const v of r.violations) count[`${v.impact} ${v.id}`] = (count[`${v.impact} ${v.id}`] || 0) + 1;
save("sweep.json", { rows, problems });
finish(problems, `${rows.length} views (${list.length} addresses x ${roles.length} roles x ${themes.length} themes x ${widths.length} widths)
  accessibility violations: ${bad("critical")} critical, ${bad("serious")} serious, ${bad("moderate")} moderate, ${bad("minor")} minor ${JSON.stringify(count)}
  views with a serious or critical one: ${rows.filter((r) => r.violations.some((v) => ["critical", "serious"].includes(v.impact))).length}
  texts measured on the painted page: ${n((r) => r.contrast.checked)}, under the limit: ${n((r) => r.contrast.low.length)}, lowest for normal text: ${Math.min(...rows.map((r) => r.contrast.least))}
  views that scroll sideways: ${rows.filter((r) => r.sideways > 1).length}, without navigation: ${rows.filter((r) => !r.nav).length}, titles: ${new Set(rows.map((r) => r.title)).size}`);
