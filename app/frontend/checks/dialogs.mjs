/* Every dialog, menu and tab that a sweep of the addresses does not open, by theme and width: the accessibility rules,
   the contrast, where the focus goes, that it fits the window, and that Escape closes it and puts the focus back.
   It sends nothing. */
import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { axe, BASE, browser, finish, get, OUT, person, save, settled, WIDTHS } from "./lib.mjs";
import { contrast } from "./contrast.mjs";

const desk = (await get("/desk/items?page_size=200", "admin")).body, cases = (await get("/cases?page_size=100", "admin")).body.cases, fix = desk.items[0].fix_id, alike = desk.items.find((f) => f.group_size > 1);
const review = cases.find((c) => c.state === "review")?.case_id || cases[0].case_id;
const gone = (await get("/desk/items?list=decided&page_size=200", "admin")).body.items.find((f) => f.taken_back && f.taken_back.live !== false), torn = (await get("/ops/records", "admin")).body.seals?.may_settle;
const press = (name) => async (p) => p.getByRole("button", { name }).first().click();
const LIST = [
  ["approve", `/desk/${fix}`, "approver", press(/^Approve$|^Approve /)], ["send back", `/desk/${fix}`, "approver", press(/^Send back/)], ["reject", `/desk/${fix}`, "approver", press(/^Reject/)], ["assign a fix", `/desk/${fix}`, "approver", press(/^(Assign|Change)$/)],
  ...(alike ? [["together", "/desk", "approver", async (p) => { await p.locator(`li:has(a[href*="${alike.fix_id}"]) input[type=checkbox]`).check(); await p.getByRole("button", { name: /^Choose the/ }).click(); await press("Approve together")(p); }]] : []),
  ["hand over", "/desk", "approver", press("Hand over my work")], ["review", `/cases/${review}`, "reviewer", press(/^Review the verdict/)],
  ["review, corrected", `/cases/${review}`, "reviewer", async (p) => { await press(/^Review the verdict/)(p); await p.locator("dialog").getByRole("radio").nth(1).click(); }],
  ["assign a case", `/cases/${review}`, "reviewer", press("Assign")], ["second look", "/second-looks", "reviewer", press("Say if it is right")], ["still wrong", "/my-feedback", "none", press(/still wrong|Answer it/)],
  ["stop", "/ops", "admin", press("Stop everything")], ["a switch", "/admin?tab=flags", "admin", async (p) => p.getByRole("switch").first().click()], ["a hold", "/admin?tab=privacy", "admin", press("Place a hold")], ["erase", "/admin?tab=privacy", "admin", press(/^Erase|^Ask for/)],
  ...(gone ? [["undone by hand", `/desk/${gone.fix_id}`, "approver", press("I undid it by hand")]] : []), ...(torn ? [["explain the log", "/ops", "admin", press("Write down how it came about")]] : []),
  ["palette", "/", "admin", async (p) => { await p.keyboard.press("Control+k"); await p.keyboard.type("net"); await p.waitForTimeout(700); }], ["menu", "/", "admin", async (p) => p.locator(".menu-button button").click(), ["tablet", "phone"]],
  ["audit entry", "/audit", "admin", async (p) => p.locator(".cover-row").first().click()],
  ...["answer", "findings", "reports", "agents", "history"].map((t) => [`case, ${t}`, `/cases/${review}?tab=${t}`, "admin", null]), ...["sources", "modes", "gate", "privacy"].map((t) => [`admin, ${t}`, `/admin?tab=${t}`, "admin", null]),
];
const b = await browser(), blank = await (await b.newContext()).newPage(), problems = [], rows = [], pages = {}, only = process.env.ONLY?.split(",");
if (process.env.SHOTS) mkdirSync(join(OUT, "dialogs"), { recursive: true });
for (const [name, route, role, act, widths = ["wide", "tablet", "phone"]] of LIST) {
  if (only && !only.some((o) => name.includes(o))) continue;
  const p = (pages[role] ||= await person(b, { role, user: role === "none" ? "finance.01@example.invalid" : `dialog.${role}@example.invalid`, still: true }));
  for (const width of widths) {
    await p.setViewportSize({ width: WIDTHS[width], height: width === "phone" ? 844 : 900 }); await p.goto(BASE + route); await settled(p);
    if (act) { try { await act(p); } catch (e) { problems.push(`${name} ${width}: could not be opened. ${e.message.split("\n")[0]}`); break; } await p.waitForTimeout(350); }
    if (act) { const s = await p.evaluate(() => { const d = document.querySelector("dialog:modal"); if (!d) return null; const r = d.getBoundingClientRect(); return { inside: d.contains(document.activeElement), fits: r.left >= -1 && r.right <= innerWidth + 1 && r.top >= -1 && r.bottom <= innerHeight + 1, side: d.scrollWidth - d.clientWidth, named: !!(d.getAttribute("aria-label") || document.getElementById(d.getAttribute("aria-labelledby") || "")?.textContent) }; });
      if (!s) problems.push(`${name} ${width}: no dialog`); else for (const [k, ok] of [["the focus is not in it", s.inside], ["it is larger than the window", s.fits], ["it scrolls sideways", s.side <= 1], ["it has no name", s.named]]) if (!ok) problems.push(`${name} ${width}: ${k}`); }
    for (const theme of ["dark", "light"]) {
      await p.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme); await p.waitForTimeout(300);
      const a = await axe(p, []), c = await contrast(p, blank); rows.push({ name, width, theme, violations: a.violations, contrast: c });
      for (const v of a.violations) problems.push(`${name} ${theme} ${width}: ${v.impact} ${v.id} x${v.nodes}: ${v.first[0]?.at}`); for (const l of c.low) problems.push(`${name} ${theme} ${width}: contrast ${l.ratio} "${l.text}" ${l.at}`);
      if (process.env.SHOTS) await p.screenshot({ path: join(OUT, "dialogs", `${name.replace(/\W+/g, "_")}.${theme}.${width}.png`) });
    }
    if (act) { await p.keyboard.press("Escape"); await p.waitForTimeout(250); if (await p.locator("dialog[open]").count()) problems.push(`${name} ${width}: Escape does not close it`); else if (await p.evaluate(() => document.activeElement === document.body)) problems.push(`${name} ${width}: the focus is lost when it closes`); }
  }
}
await b.close(); save("dialogs.json", { rows, problems });
finish(problems, `${rows.length} views of ${new Set(rows.map((r) => r.name)).size} dialogs and tabs, ${rows.reduce((s, r) => s + r.contrast.checked, 0)} texts measured, lowest contrast ${Math.min(...rows.map((r) => r.contrast.least))}`);
