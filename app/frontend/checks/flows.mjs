/* What a person can do from end to end, in the browser, against the real server: every waiting fix reached by paging,
   several decided together, sent back, a change that takes two admins, a second look, still wrong, a hand-over, the
   gate and the privacy page, and the refusals. It writes to the server it is pointed at: use a scratch database. */
import { BASE, browser, finish, get, person, save, settled } from "./lib.mjs";

const problems = [], said = [], passed = [], b = await browser(), only = process.env.ONLY?.split(",");
const say = (page) => page.locator(".toasts").innerText({ timeout: 15000 }).then((t) => t.trim()).catch(() => "");
const open = async (page, route) => { await page.goto(BASE + route); await settled(page); };
const need = (ok, text) => { if (!ok) problems.push(text); return ok; };
async function flow(name, run) { if (only && !only.includes(name)) return; try { const out = await run(); if (out?.lacks) passed.push(`${name} (${out.lacks})`); else said.push(`${name}: ${out}`); } catch (e) { problems.push(`${name}: ${e.message.split("\n").slice(0, 3).join(" ")}`); } }
const confirm = async (page, reason, fill) => { const d = page.locator("dialog[open]").last(); if (fill) await fill(d); if (reason) await d.locator("textarea").first().fill(reason); await d.locator("footer button:not(:text-is('Cancel'))").last().click(); await d.waitFor({ state: "detached", timeout: 20000 }).catch(() => problems.push("a dialog did not close: " + page.url())); await page.waitForTimeout(300); };
const ids = (page) => page.locator(".desk-list li a.q").evaluateAll((a) => a.map((x) => x.pathname.split("/").pop()));

await flow("paging", async () => {
  /* the real queue, and queues of every awkward length in between, all walked with the Next button */
  const user = "flow.paging@example.invalid", page = await person(b, { role: "approver", user, still: true });
  await open(page, "/desk"); const all = new Set((await ids(page))), total = (await get("/desk/items?page_size=1", "approver", user)).body.total;
  while (await page.locator(".pager button[aria-label='Next page'], .pager button[title='Next page']").first().isEnabled().catch(() => false)) { const was = (await ids(page))[0]; await page.locator(".pager button").last().click(); await page.waitForFunction((w) => document.querySelector(".desk-list li a.q")?.pathname.split("/").pop() !== w, was, { timeout: 15000 }); (await ids(page)).forEach((i) => all.add(i)); }
  need(all.size === total, `paging: ${all.size} of ${total} waiting fixes were reached`);
  const sample = (await get("/desk/items?page_size=1", "approver", user)).body, sizes = [0, 1, 24, 25, 26, 49, 50, 51, 76, 312, ...(process.env.DEEP ? Array.from({ length: 200 }, (_, i) => (i * 7919) % 131) : [])]; let walked = 0;
  for (const n of sizes) {
    const made = Array.from({ length: n }, (_, i) => ({ ...sample.items[0], fix_id: `fix_${String(i).padStart(12, "0")}`, title: `Generated ${i}`, group: null }));
    await page.route("**/api/desk/items?*", (r) => { const q = new URL(r.request().url()).searchParams, p = Math.max(1, +q.get("page") || 1), s = +q.get("page_size") || 25; return r.fulfill({ json: { ...sample, items: made.slice((p - 1) * s, p * s), total: n, page: p, page_size: s, pages: Math.max(1, Math.ceil(n / s)), counts: { ...sample.counts, waiting: n } } }); });
    await open(page, "/desk"); const seen = new Set(await ids(page));
    for (let i = 0; i < 60 && await page.locator(".pager button").last().isEnabled().catch(() => false); i++) { const was = (await ids(page))[0]; await page.locator(".pager button").last().click(); await page.waitForFunction((w) => document.querySelector(".desk-list li a.q")?.pathname.split("/").pop() !== w, was, { timeout: 15000 }); (await ids(page)).forEach((x) => seen.add(x)); }
    need(seen.size === n, `paging: ${seen.size} of ${n} generated fixes were reached`); walked += seen.size; await page.unroute("**/api/desk/items?*");
  }
  await page.context().close(); return `all ${total} waiting fixes, and ${walked} in ${sizes.length} generated queues`;
});

await flow("next", async () => {
  /* the same queue, one open fix after the other */
  const user = "flow.next@example.invalid", page = await person(b, { role: "approver", user, still: true }), total = (await get("/desk/items?page_size=1", "approver", user)).body.total, seen = [];
  await open(page, "/desk"); await page.getByRole("button", { name: "Open the first" }).click(); await page.waitForURL(/fix_/); await settled(page);
  for (let i = 0; i <= total; i++) { const id = page.url().match(/fix_\w+/)[0]; seen.push(id); const n = page.locator(".desk-item").getByRole("button", { name: /^Next/ }); if (await n.isDisabled()) break; await n.click(); await page.waitForFunction((x) => !location.pathname.includes(x), id); await settled(page); }
  need(new Set(seen).size === total && seen.length === total, `next: ${new Set(seen).size} of ${total} reached with Next`); await page.context().close(); return `${seen.length} of ${total} with Next`;
});

/* A desk of our own in the browser: it answers as the contract says, with its filters, its order and what a decision does
   to it, so that queues can be walked and emptied that the store does not hold. */
async function ownDesk(page, user, fixes, decided = async () => null) {
  const list = (await get("/desk/items?page_size=1", "approver", user)).body, one = (await get(`/desk/items/${list.items[0].fix_id}`, "approver", user)).body, left = [...fixes], row = (f) => ({ ...list.items[0], group: null, priority: 1, assignee: null, ...f, due_at: f.due_at || null });
  const way = (q) => { const some = left.filter((f) => ["type", "verdict", "cause", "proof"].every((k) => !q.get(k) || f[k] === q.get(k))); return q.get("order") === "due" ? some.sort((a, b) => a.due_at.localeCompare(b.due_at)) : some; };
  await page.route("**/api/desk/items?*", (r) => {
    const q = new URL(r.request().url()).searchParams, p = Math.max(1, +q.get("page") || 1), s = +q.get("page_size") || 25, some = way(q);
    return r.fulfill({ json: { ...list, items: some.slice((p - 1) * s, p * s).map(row), total: some.length, page: p, page_size: s, pages: Math.max(1, Math.ceil(some.length / s)), counts: { ...list.counts, waiting: left.length }, choices: { ...list.choices, type: [...new Set(fixes.map((f) => f.type))] } } });
  });
  await page.route("**/api/desk/items/*", (r) => {
    const u = new URL(r.request().url()), id = u.pathname.split("/").pop(), list = way(u.searchParams), i = list.findIndex((f) => f.fix_id === id), f = fixes.find((x) => x.fix_id === id), wait = left.some((x) => x.fix_id === id);
    return r.fulfill({ json: { ...one, item: { ...one.item, ...row(f), digest: "d", state: wait ? "awaiting_approval" : "rejected", decided_by: wait ? null : "other@example.invalid" }, may_decide: wait, why_not: wait ? null : "This fix is not waiting for a decision.", after: "If you approve, it goes to its owner.", before_id: list[i - 1]?.fix_id || null, next_id: i >= 0 ? list[i + 1]?.fix_id || null : null, place: { list: "waiting", at: i >= 0 ? i + 1 : null, of: list.length } } });
  });
  await page.route("**/api/fixes/*/decide", async (r) => { const id = r.request().url().split("/").at(-2), no = await decided(id, left); if (no) return r.fulfill({ status: 409, json: { detail: no } }); left.splice(left.findIndex((f) => f.fix_id === id), 1); return r.fulfill({ json: { fix: { fix_id: id, state: "rejected" }, case_state: "act" } }); });
  return left;
}
const make = (n, kinds = ["reply", "data_incident", "access_request"]) => Array.from({ length: n }, (_, i) => ({ fix_id: `fix_${String(i).padStart(12, "0")}`, title: `Generated ${i}`, type: kinds[(i * 7 + (i >> 2)) % kinds.length], due_at: new Date(Date.UTC(2027, 0, 1, (i * 37) % 101)).toISOString() }));
const opened = (page) => page.url().match(/fix_\w+/)?.[0] || null;
const beside = async (page, name = /^Next/) => { const was = opened(page), n = page.locator(".desk-item").getByRole("button", { name }); if (await n.isDisabled()) return false; await n.click(); await page.waitForFunction((x) => !location.pathname.includes(x), was, { timeout: 15000 }); await settled(page); return true; };
const refuse = async (page) => { await page.getByRole("button", { name: /^Reject/ }).click(); await confirm(page, "Not needed after all, checked it."); await settled(page); };

await flow("next in a filter", async () => {
  /* Next, Previous and the jump after a decision stay in the list as it is filtered and ordered, over the edge of a page too */
  const user = "flow.filter@example.invalid", page = await person(b, { role: "approver", user, still: true }), all = make(100), left = await ownDesk(page, user, all); let steps = 0;
  for (const [query, want] of [["type=reply", all.filter((f) => f.type === "reply")], ["order=due", [...all].sort((x, y) => x.due_at.localeCompare(y.due_at))], ["type=data_incident&order=due", all.filter((f) => f.type === "data_incident").sort((x, y) => x.due_at.localeCompare(y.due_at))]]) {
    await open(page, "/desk?" + query); await page.getByRole("button", { name: "Open the first" }).click(); await page.waitForURL(/fix_/); await settled(page);
    const seen = [opened(page)]; while (seen.length <= want.length && await beside(page)) seen.push(opened(page)); steps += seen.length;
    need(seen.join() === want.map((f) => f.fix_id).join(), `next in a filter: ${query}: ${seen.filter((x, i) => x !== want[i]?.fix_id).length} of ${seen.length} steps left the list of ${want.length}`);
    const on = await page.locator(".desk-list li.on").count(); need(on === 1, `next in a filter: ${query}: the open fix is not marked in the list`);
    if (seen.length > 26) { await beside(page, /^Previous/); need(opened(page) === want[want.length - 2].fix_id, `next in a filter: ${query}: Previous went to ${opened(page)}`); }
  }
  const replies = all.filter((f) => f.type === "reply"); await open(page, `/desk/${replies[24].fix_id}?type=reply`);      // the last one of a page
  await refuse(page); need(opened(page) === replies[25].fix_id, `next in a filter: after a decision ${opened(page)} was opened, not ${replies[25].fix_id}`);
  left.splice(left.findIndex((f) => f.fix_id === replies[26].fix_id), 1); left.splice(left.findIndex((f) => f.fix_id === replies[3].fix_id), 1);      // others decide meanwhile
  await beside(page); need(opened(page) === replies[27].fix_id, `next in a filter: when others decide, ${opened(page)} was opened, not ${replies[27].fix_id}`);
  await page.context().close();
  /* and once with the real server */
  const real = await person(b, { role: "approver", user, still: true }), items = (await get("/desk/items?page_size=200", "approver", user)).body.items, type = items.map((f) => f.type).sort((x, y) => items.filter((f) => f.type === y).length - items.filter((f) => f.type === x).length)[0], want = items.filter((f) => f.type === type).map((f) => f.fix_id);
  await open(real, `/desk?type=${type}`); await real.getByRole("button", { name: "Open the first" }).click(); await real.waitForURL(/fix_/); await settled(real); const seen = [opened(real)]; while (seen.length <= want.length && await beside(real)) seen.push(opened(real));
  need(seen.join() === want.join(), `next in a filter: the real desk: ${seen.length} steps for ${want.length} of type ${type}`); await real.context().close(); return `${steps} steps in 3 filtered lists of 100, ${seen.length} on the real desk`;
});

await flow("a page that is gone", async () => {
  /* a list that got shorter, and an address that names a page there never was: the last page, never "nothing waits" */
  const user = "flow.gone@example.invalid", page = await person(b, { role: "approver", user, still: true }), left = await ownDesk(page, user, make(26)), text = () => page.locator(".desk-list").innerText();
  await open(page, "/desk?page=2"); await page.locator(".desk-list li a.q").first().click(); await page.waitForURL(/fix_/); await settled(page); await refuse(page); await page.waitForFunction(() => document.querySelectorAll(".desk-list li a.q").length > 1, null, { timeout: 8000 }).catch(() => {});
  need(left.length === 25 && (await ids(page)).length === 25 && !/Nothing waits/.test(await text()), `a page that is gone: 25 wait and the list says "${(await text()).split("\n").slice(-2).join(" ")}"`); await page.context().close();
  const admin = await person(b, { role: "admin", user: "flow.gone.admin@example.invalid", still: true }), was = [];
  for (const route of ["/desk", "/cases", "/audit", "/recalls", "/incidents?show=all"]) for (const p of ["99", "0", "-3", "abc", "1.5"]) {
    if (problems.some((x) => x.startsWith("a page that is gone"))) break;      // a list that never comes is waited for a minute: once is enough
    await open(admin, `${route}${route.includes("?") ? "&" : "?"}page=${p}`); await settled(admin); const t = await admin.locator(".pager").last().innerText().catch(() => ""), m = t.match(/([\d,]+) to ([\d,]+) of ([\d,]+)/)?.slice(1).map((x) => +x.replace(/,/g, ""));
    if (!m) { if (p === "99" && !/Nothing was recalled/.test(await admin.locator("main").innerText())) problems.push(`a page that is gone: ${route} page ${p} shows no list`); continue; }
    need(m[2] === 0 || (m[0] <= m[1] && m[1] <= m[2]), `a page that is gone: ${route} page ${p} says ${t.split("\n")[0]}`); if (p === "99") was.push(`${route} ${m[0]} to ${m[1]} of ${m[2]}`);
  }
  await admin.context().close(); return `the 25 that wait are shown again; ${was.join(", ")}`;
});

await flow("where it goes", async () => {
  /* the dialog that approves says the same as the screen behind it: who receives this very kind of fix */
  const user = "flow.goes@example.invalid", page = await person(b, { role: "approver", user, still: true }), items = (await get("/desk/items?page_size=200", "approver", user)).body.items, kinds = [...new Set(items.map((f) => f.type))], one = (await get(`/desk/items/${items[0].fix_id}`, "approver", user)).body;
  const look = async (route, after, tells, type) => { await open(page, route); await page.getByRole("button", { name: /^Approve/ }).click(); const t = await page.locator("dialog[open]").innerText(); need(t.includes(after) && tells === /cannot be taken back/.test(t) && !(tells && /owner/.test(t)), `where it goes: ${type}: the dialog says "${t.split("\n").slice(2, 6).join(" ")}"`); await page.keyboard.press("Escape"); };
  const TELLS = ["reply", "follow_up", "explanation", "recall_notice"];
  for (const type of kinds) { const f = items.find((x) => x.type === type), d = (await get(`/desk/items/${f.fix_id}`, "approver", user)).body; await look(`/desk/${f.fix_id}`, d.after, TELLS.includes(type), type); }
  for (const type of TELLS.filter((t) => !kinds.includes(t))) { const after = `If you approve, the notice goes to the person who used the answer.`; await page.route(new RegExp(`/api/desk/items/${items[0].fix_id}`), (r) => r.fulfill({ json: { ...one, after, item: { ...one.item, type } } })); await look(`/desk/${items[0].fix_id}`, after, true, type); await page.unrouteAll(); }
  await page.context().close(); return `${kinds.length} kinds that wait, and the rest with a made-up answer`;
});

await flow("while it is sent", async () => {
  /* nothing closes the dialog under a decision that is on its way, and a refusal is said wherever the person is by then */
  const user = "flow.slow@example.invalid", page = await person(b, { role: "approver", user, still: true }); let hold;
  await ownDesk(page, user, make(5), async () => { await new Promise((ok) => { hold = ok; }); return "the draft has changed since you opened it: read it again before you decide"; });
  const begin = async () => { hold = null; await open(page, "/desk"); await page.locator(".desk-list li a.q").first().click(); await page.waitForURL(/fix_/); await settled(page); await page.getByRole("button", { name: /^Reject/ }).click(); await page.locator("dialog textarea").fill("Not needed after all, checked it."); await page.locator("dialog button[type=submit]").click(); for (let i = 0; i < 50 && !hold; i++) await page.waitForTimeout(50); };
  await begin(); const d = page.locator("dialog[open]"); need(await d.getByRole("button", { name: "Cancel" }).isDisabled() && await d.getByRole("button", { name: "Close" }).isDisabled(), "while it is sent: Cancel or Close can be pressed");
  for (let i = 0; i < 3; i++) await page.keyboard.press("Escape"); await page.mouse.click(5, 5); await page.waitForTimeout(200); need(await page.locator("dialog:modal").count() === 1, "while it is sent: Escape or a click beside it closes the dialog");
  hold(); await page.locator("dialog .banner.critical").waitFor({ timeout: 8000 }).catch(() => {}); const t = await d.innerText().catch(() => ""); need(/Not done\. The draft has changed/.test(t), `while it is sent: the refusal reads "${t.slice(-120)}"`); need(await d.getByRole("button", { name: "Cancel" }).isEnabled(), "while it is sent: the dialog cannot be closed afterwards");
  await page.keyboard.press("Escape"); await begin(); await page.goBack(); await page.waitForTimeout(300); hold(); await page.locator(".toast").waitFor({ timeout: 8000 }).catch(() => {}); const u = await say(page); need(/Not done: The draft has changed/.test(u), `while it is sent: after going back nothing says that it failed. "${u}"`); need(!opened(page), "while it is sent: the answer moved somebody who had gone elsewhere");
  await page.context().close(); return `"${u}"`;
});

await flow("somebody else was first", async () => {
  const user = "flow.late@example.invalid", page = await person(b, { role: "approver", user, still: true }), f = (await get("/desk/items?page_size=200", "approver", user)).body.items.at(-1); await open(page, `/desk/${f.fix_id}`);
  await get(`/fixes/${f.fix_id}/decide`, "approver", "flow.quick@example.invalid", { method: "POST", body: { decision: "rejected", reason: "Somebody else was quicker here.", digest: f.digest, opened: [] } });
  await page.getByRole("button", { name: /^Approve/ }).click(); await page.locator("dialog textarea").fill("Read all of it and agree with it."); await page.locator("dialog button[type=submit]").click(); await page.locator("dialog .banner.critical").waitFor({ timeout: 10000 }); const t = (await page.locator("dialog .banner.critical").innerText()).replace(/\n/g, " ");
  need(/Somebody decided first.*refused.*flow\.quick.*not recorded/.test(t), `somebody else was first: the dialog says "${t}"`); await page.keyboard.press("Escape"); await settled(page);
  need(await page.locator(".desk-item").getByRole("button", { name: /^Approve/ }).count() === 0 && /Refused/.test(await page.locator(".desk-item").innerText()), "somebody else was first: the fix is still offered for a decision"); await page.context().close(); return `"${t}"`;
});

await flow("take it back", async () => {
  /* offered only for a kind of fix that can be taken back */
  const user = "flow.back@example.invalid", page = await person(b, { role: "approver", user, still: true }), types = (await get("/approval-modes", "approver", user)).body.types, seen = [];
  const sent = []; for (let p = 1; p < 9; p++) { const d = (await get(`/desk/items?list=decided&page_size=200&page=${p}`, "approver", user)).body; sent.push(...d.items.filter((f) => ["handed_off", "watching", "confirmed"].includes(f.state))); if (p >= d.pages) break; }
  for (const type of new Set(sent.map((f) => f.type))) { const can = types.find((t) => t.type === type).undoable; const known = page.waitForResponse(/approval-modes/, { timeout: 15000 }).catch(() => null); await open(page, `/desk/${sent.find((f) => f.type === type).fix_id}`); await known; await page.waitForTimeout(200); const n = await page.getByRole("button", { name: "Take it back" }).count(); need(n === (can ? 1 : 0), `take it back: ${type}: ${n ? "offered" : "not offered"}, and it can${can ? "" : "not"} be taken back`); seen.push(`${type} ${can ? "yes" : "no"}`); }
  need(seen.some((s) => / no$/.test(s)) && seen.some((s) => / yes$/.test(s)), `take it back: only ${seen.join(", ")} was sent in this store`); await page.context().close(); return seen.join(", ");
});

await flow("undone by hand", async () => {
  /* a fix taken back that may still be live says so, and stops saying it once somebody has undone it */
  const user = "flow.undone@example.invalid", f = (await get("/desk/items?list=decided&page_size=200", "approver", user)).body.items.find((x) => x.taken_back && x.taken_back.live !== false);
  if (!f) return { lacks: "no fix was taken back without being undone at its target" };
  const page = await person(b, { role: "approver", user, still: true }); await open(page, `/desk/${f.fix_id}`); need(/may still be live/.test(await page.locator(".desk-item").innerText()), "undone by hand: the page does not say that it may be live");
  await page.getByRole("button", { name: "I undid it by hand" }).click(); await confirm(page, "Deleted the draft page and looked that it is gone.");
  const t = await say(page), now = (await get(`/desk/items/${f.fix_id}`, "approver", user)).body.item.taken_back; need(now?.live === false && now.by === user, "undone by hand: it is not on record"); need(!(await page.getByRole("button", { name: "I undid it by hand" }).count()), "undone by hand: it is offered twice");
  await page.context().close(); return `"${t}"`;
});

await flow("the log is explained", async () => {
  /* a difference in the log is explained by an admin, and by nobody else */
  if (!(await get("/ops/records")).body.seals?.may_settle) return { lacks: "no check found a difference in the log" };
  const other = await person(b, { role: "governance", user: "flow.look@example.invalid", still: true }), page = await person(b, { role: "admin", user: "flow.log@example.invalid", still: true }), name = "Write down how it came about";
  await open(other, "/ops"); need(!(await other.getByRole("button", { name }).count()), "the log is explained: offered to somebody who is no admin");
  await open(page, "/ops"); await page.getByRole("button", { name }).click(); await confirm(page, "A drill of ours changed this line. The backup holds the old one."); await say(page);
  const s = (await get("/ops/records")).body.seals; need(s.state === "settled" && !s.may_settle, `the log is explained: the page says ${s.state}`); await other.context().close(); await page.context().close(); return s.state;
});

await flow("together", async () => {
  const user = "flow.group@example.invalid", page = await person(b, { role: "approver", user, still: true }), d = (await get("/desk/items?page_size=200", "approver", user)).body.items, g = d.find((x) => x.group_size > 1);
  if (!g) return { lacks: "no two fixes are alike in this store" };
  await open(page, "/desk?type=" + g.type); await page.locator(`li:has(a[href*="${g.fix_id}"]) input[type=checkbox]`).check();
  const more = page.getByRole("button", { name: /^Choose the/ }); if (await more.count()) await more.click();
  const n = await page.locator(".desk-list li input:checked").count(); need(n > 1, "together: only one could be chosen");
  await page.getByRole("button", { name: "Approve together" }).click(); await confirm(page, "The same fix for the same table. Read all of them.");
  const t = await say(page), left = (await get("/desk/items?page_size=200", "approver", user)).body.items.filter((x) => x.group === g.group).length;
  need(/approved|refused/.test(t), `together: the page said "${t}"`); need(left < g.group_size, `together: ${left} still wait`); await page.context().close(); return `${n} chosen. "${t}"`;
});

await flow("two people", async () => {
  /* one admin asks, cannot approve it, and another does */
  const one = await person(b, { role: "admin", user: "priya.admin@example.invalid", still: true }), two = await person(b, { role: "admin", user: "marcus.admin@example.invalid", still: true });
  const flag = async () => (await get("/admin/features")).body.flags.find((f) => f.name === "auto_mode").on, was = await flag();
  await open(one, "/admin?tab=flags"); await one.getByRole("switch", { name: /auto/i }).click(); await confirm(one, "Try auto mode on the invented data for a week.");
  const t = await say(one); need(/second admin/.test(t), `two people: the page said "${t}"`); need((await flag()) === was, "two people: it changed before the second admin agreed");
  await open(one, "/changes"); need((await one.getByRole("button", { name: "Approve" }).count()) === 0 || await one.getByRole("button", { name: "Approve" }).first().isDisabled(), "two people: who asked is offered to approve it");
  await open(two, "/changes"); const text = await two.locator("main").innerText(); need(!/auto_mode|\{/.test(text), "two people: the request is shown as code");
  await two.getByRole("button", { name: "Approve" }).first().click(); await confirm(two, "Agreed, it is switched off again on Friday.");
  need((await flag()) !== was, "two people: nothing changed after the second admin approved"); const u = await say(two);
  await one.context().close(); await two.context().close(); return `"${t}" then "${u}"`;
});

await flow("stop", async () => {
  const page = await person(b, { role: "admin", user: "priya.admin@example.invalid", still: true }), on = async () => (await get("/ops")).body.pulse.stopped;
  await open(page, "/ops"); await page.getByRole("button", { name: "Stop everything" }).click(); const about = await page.locator("dialog[open]").innerText(); need(/No case is investigated/.test(about) && /still read/.test(about), "stop: the dialog does not say what stops and what goes on"); await confirm(page, "");
  const intake = await get("/ops/jobs/intake", "admin", "priya.admin@example.invalid", { method: "POST", body: {} }), reads = intake.status === 200; need(await on(), "stop: it did not stop at once"); await settled(page);
  await page.getByRole("button", { name: "Release the stop switch" }).click(); await confirm(page, "The cause was found and repaired."); need(await on(), "stop: one person released it");
  const two = await person(b, { role: "admin", user: "marcus.admin@example.invalid", still: true }); await open(two, "/changes"); const what = await two.locator("main").innerText(); need(reads && !/intake/i.test(what) && /investigated again/.test(what), "stop: the release says that reading starts again, and it never stopped"); await two.getByRole("button", { name: "Approve" }).first().click(); await confirm(two, "Checked it with the owner of the target.");
  need(!(await on()), "stop: it is still stopped after two admins"); await page.context().close(); await two.context().close(); return "stopped by one at once, released by two";
});

await flow("read before agreeing", async () => {
  /* with a request and a proposal of our own, so that it runs on every store: what the second admin sees is the proposal, and unread it cannot be approved */
  const page = await person(b, { role: "admin", user: "marcus.admin@example.invalid", still: true }), made = { proposal_id: "prop_made", kind: "threshold", target: "review_confidence", change: { from: 0.7, to: 0.6 }, evidence: { shown: { n: 60, wrong: 1, lower: 0.003, upper: 0.052 } }, replay: { cases: 151, extra_reviews: -9, overturns_seen: 21, overturns_caught: 20, target: 0.06 }, state: "proposed", sentence: "Send a verdict to a person when its confidence is below 0.6, instead of 0.7.", created_at: new Date().toISOString() };
  const waits = { request_id: "chg_made", action: "proposal", subject: "prop_made", change: { approve: true }, state: "waiting", yours: false, requested_by: "priya.admin@example.invalid", created_at: new Date().toISOString(), expires_at: new Date(Date.now() + 6e8).toISOString(), reason: "The second looks support it." }; let shown = null;
  await page.route(/\/api\/changes/, (r) => r.fulfill({ json: { requests: [{ ...waits, proposal: shown }], two_person: true, waiting: 1 } }));
  const agree = page.locator("main").getByRole("button", { name: "Approve" });
  for (const what of ["the proposal did not come with it"]) { shown = null; await open(page, "/changes"); need(await agree.isDisabled() && /cannot be approved without it/.test(await page.locator("main").innerText()), `read before agreeing: it can be approved while ${what}`); need(await page.locator("main").getByRole("button", { name: "Refuse" }).isEnabled(), `read before agreeing: it cannot be refused while ${what}`); }
  shown = made; await open(page, "/changes"); const text = await page.locator("main").innerText(); for (const x of ["from 70% to 60%", made.sentence, "1 wrong of 60", "151 past verdicts"]) need(text.includes(x), `read before agreeing: "${x}" is not on the screen`);
  await agree.click(); need(/Lower the bar/.test(await page.locator("dialog[open]").innerText()), "read before agreeing: the dialog does not say what it is"); await page.context().close(); return "the change, its sentence and its evidence are there, and unread it can only be refused";
});

await flow("proposal", async () => {
  /* a proposal that sends fewer verdicts to a person takes two admins; needs one in the store */
  const list = async () => (await get("/learning")).body.proposals, p = (await list()).find((x) => x.kind === "threshold" && x.state === "proposed" && x.change.to < x.change.from); if (!p) return { lacks: "none to lower the bar is in this store" };
  const one = await person(b, { role: "admin", user: "priya.admin@example.invalid", still: true }), two = await person(b, { role: "admin", user: "marcus.admin@example.invalid", still: true }), state = async () => (await list()).find((x) => x.proposal_id === p.proposal_id).state;
  await open(one, "/learning"); const text = await one.locator("main").innerText(); need(/Lower the bar for a review/.test(text) && /between/.test(text), "proposal: the change or its range is not shown");
  await one.locator("li", { hasText: "Lower the bar" }).getByRole("button", { name: "Approve" }).click(); await confirm(one, "The second looks support it."); const t = await say(one); need(/second admin/.test(t) && (await state()) === "proposed", `proposal: "${t}", and it is ${await state()}`);
  /* the second admin reads what it is, with its evidence, and may not agree to it unread */
  await two.route(/\/api\/changes/, async (r) => { const a = await (await r.fetch()).json(); return r.fulfill({ json: { ...a, requests: a.requests.map((x) => ({ ...x, proposal: null })) } }); }); await open(two, "/changes"); const card = two.locator("main section", { hasText: "The second looks support it." }); need(await card.getByRole("button", { name: "Approve" }).isDisabled(), "proposal: it can be approved while nobody can read what it is");
  await two.unroute(/\/api\/changes/); await open(two, "/changes"); const shown = await card.innerText(); need(new RegExp(`from ${Math.round(p.change.from * 100)}% to ${Math.round(p.change.to * 100)}%`).test(shown) && /Second looks behind it|Tried on/.test(shown), `proposal: the second admin reads only "${shown.slice(0, 200).replace(/\n/g, " ")}"`);
  await card.getByRole("button", { name: "Approve" }).click(); need(/Lower the bar/.test(await two.locator("dialog[open]").innerText()), "proposal: the dialog of the second admin does not say what it is"); await confirm(two, "Read the replay and agree with it."); need((await state()) === "approved", `proposal: ${await state()} after two admins`);
  await one.context().close(); await two.context().close(); return `"${t}" then "${await state()}"`;
});

await flow("ruling", async () => {
  /* governance rules on a metric, two admins approve it, and only then does it hold */
  const m = (await get("/governance/metrics", "governance", "flow.gov@example.invalid")).body.metrics.find((x) => !x.ruling && !x.waiting); if (!m) return { lacks: "no metric waits for a ruling" };
  const gov = await person(b, { role: "governance", user: "flow.gov@example.invalid", still: true }), admin = await person(b, { role: "admin", user: "priya.admin@example.invalid", still: true }), now = async () => (await get("/governance/metrics", "governance", "flow.gov@example.invalid")).body.metrics.find((x) => x.label === m.label && x.domain === m.domain);
  await open(gov, "/contested"); await gov.getByRole("button", { name: "Rule on it" }).first().click(); await confirm(gov, null, async (d) => { await d.locator("textarea").nth(0).fill("Return on a campaign is margin over spend, from the certified table."); await d.locator("textarea").nth(1).fill("Agreed with finance and marketing."); });
  const t = await say(gov);
  if (m.ruling_scope?.kind === "pattern") { need(/this question/.test(t), `ruling: "${t}"`); await gov.context().close(); await admin.context().close(); return `the metric is not on record, so one question only: "${t}"`; }
  need(!!(await now())?.waiting && !(await now()).ruling, `ruling: "${t}", and it is not waiting`);
  await open(admin, "/learning"); await admin.locator("li", { hasText: "margin over spend" }).getByRole("button", { name: "Approve" }).click(); await confirm(admin, "The owners of both definitions agree."); need(!(await now())?.ruling, "ruling: one admin was enough"); const a = await say(admin).catch(() => "");
  const second = await person(b, { role: "admin", user: "marcus.admin@example.invalid", still: true }); await open(second, "/changes"); await second.locator("main section", { hasText: "The owners of both definitions agree." }).getByRole("button", { name: "Approve" }).click(); await confirm(second, "Read, and it is right."); need(!!(await now())?.ruling, "ruling: it does not hold after two admins approved it"); await second.context().close();
  await gov.context().close(); await admin.context().close(); return `"${t}" then "${a}"`;
});

await flow("assign", async () => {
  const user = "flow.assign@example.invalid", page = await person(b, { role: "approver", user, still: true }), f = (await get("/desk/items?page_size=1", "approver", user)).body.items[0];
  await open(page, `/desk/${f.fix_id}`); await page.getByRole("button", { name: "Assign", exact: true }).click(); await confirm(page, null, (d) => d.locator("input[type=email]").fill(user));
  await open(page, "/desk?assignee=me"); const mine = await ids(page); need(mine.length === 1 && mine[0] === f.fix_id, `assign: ${mine.length} on the list of the person it went to`);
  /* another person, the same due time: it is shown, and it stays to the second unless somebody changes it */
  const due = "2027-03-01T09:00:30.000Z", now = async () => (await get(`/desk/items/${f.fix_id}`, "approver", user)).body.item; await get("/assignments", "approver", user, { method: "POST", body: { item_type: "fix", item_id: f.fix_id, assignee: user, due_at: due } }); const was = (await now()).due_at;
  await open(page, `/desk/${f.fix_id}`); await page.getByRole("button", { name: "Change", exact: true }).click(); need(!!(await page.locator("dialog input[type=datetime-local]").inputValue()), "assign: the due time that holds is not shown"); await confirm(page, null, (d) => d.locator("input[type=email]").fill("flow.other@example.invalid")); const then = await now(); need(then.assignee === "flow.other@example.invalid" && then.due_at === was, `assign: it was due ${was} and is now due ${then.due_at}`);
  await open(page, `/desk/${f.fix_id}`); await page.getByRole("button", { name: "Change", exact: true }).click(); await confirm(page, null, (d) => d.locator("input[type=datetime-local]").fill("2027-04-02T10:30")); need(new Date((await now()).due_at).getTime() === new Date("2027-04-02T10:30").getTime(), "assign: another due time was not kept"); await page.context().close(); return `${f.fix_id} is on the list of who it was assigned to`;
});

await flow("at the target", async () => {
  /* a send without an answer: the desk names it, and what was found is what is sent. The state is put into the answers of
     the server here: the simulator's target always answers. */
  const user = "flow.target@example.invalid", page = await person(b, { role: "approver", user, still: true }), id = (await get("/desk/items?page_size=1", "approver", user)).body.items[0].fix_id, one = (await get(`/desk/items/${id}`, "approver", user)).body; let sent = null;
  await page.route(new RegExp(`/api/desk/items/${id}`), (r) => r.fulfill({ json: { ...one, may_decide: false, item: { ...one.item, state: "check_at_target" } } })); await page.route("**/api/fixes/*/at-target", (r) => { sent = r.request().postDataJSON(); return r.fulfill({ json: { fix_id: id, state: "handed_off" } }); });
  await open(page, `/desk/${id}`); need((await page.getByRole("button", { name: /^Approve/ }).count()) === 0, "at the target: it can still be approved"); await page.getByRole("button", { name: "Say what you found" }).click();
  need(await page.locator("dialog footer button").last().isDisabled(), "at the target: it can be sent without an answer"); await confirm(page, "Looked in the queue of the target.", (d) => d.getByText("It is there").click()); need(sent?.found === true && sent.reason, `at the target: sent ${JSON.stringify(sent)}`); await page.context().close(); return JSON.stringify(sent);
});

await flow("every second look", async () => {
  /* all that were drawn can be reached, none is opened on the record by looking at the list, and a read that fails says so */
  const user = "flow.drawn@example.invalid", page = await person(b, { role: "reviewer", user, still: true }), queue = (await get("/second-looks", "reviewer", user)).body, drawn = (await get("/cases?page_size=45", "reviewer", user)).body.cases, reads = [];
  page.on("request", (r) => /\/api\/cases\/case_/.test(r.url()) && reads.push(r.url())); await page.route(/\/api\/second-looks/, (r) => { const q = new URL(r.request().url()).searchParams, p = +q.get("page") || 1, s = +q.get("page_size") || 10; return r.fulfill({ json: { ...queue, cases: drawn.slice((p - 1) * s, p * s), total: drawn.length, page: p, page_size: s, pages: Math.ceil(drawn.length / s) } }); }); await open(page, "/second-looks");
  const seen = new Set(), here = () => page.locator("main li a.q").evaluateAll((a) => a.map((x) => x.pathname.split("/").pop())); for (let i = 0; i < 20; i++) { const now = await here(); now.forEach((x) => seen.add(x)); const n = page.locator(".pager").getByRole("button", { name: "Next page" }); if (!(await n.count()) || await n.isDisabled()) break; await n.click(); await page.waitForFunction((w) => document.querySelector("main li a.q")?.pathname.split("/").pop() !== w, now[0]); await settled(page); }
  need(seen.size === drawn.length, `every second look: ${seen.size} of ${drawn.length} can be reached`); need(!reads.length, `every second look: the list opened ${reads.length} cases on the record of who looks`);
  await page.unrouteAll(); await page.route(/\/api\/second-looks/, (r) => r.fulfill({ status: 503, json: { detail: "The store does not answer." } })); await open(page, "/second-looks"); const t = await page.locator("main").innerText(); need(/does not answer/.test(t) && !/Nothing is drawn/.test(t), "every second look: cases that cannot be read are shown as nothing drawn");
  await page.context().close(); return `${seen.size} of ${drawn.length}, and ${reads.length} of them opened on the record`;
});

await flow("second look", async () => {
  const user = "flow.second@example.invalid", page = await person(b, { role: "reviewer", user, still: true }); await open(page, "/second-looks");
  const waits = async () => (await get("/ops", "reviewer", user)).body.audit.second_look_queue.length, n = await waits(); if (!n) return { lacks: "none is drawn" };
  await page.getByRole("button", { name: "Say if it is right" }).first().click(); await confirm(page, "The table was out of date when it answered.", (d) => d.getByText("Yes, it is right").click());
  await settled(page); const left = await waits(), t = await say(page); need(left === n - 1, `second look: ${left} left of ${n}. "${t}"`); await page.context().close(); return `"${t}"`;
});

await flow("still wrong", async () => {
  const mine = (await get("/my-feedback", "none", "finance.01@example.invalid")).body.feedback, f = mine.find((x) => x.may_say_still_wrong); if (!f) return { lacks: "nothing of this person is settled" };
  const page = await person(b, { role: "none", user: "finance.01@example.invalid", still: true }); await open(page, "/"); need(/my-feedback/.test(page.url()), "still wrong: a person without a role does not start on their own page");
  await page.getByRole("button", { name: /It is still wrong|Answer it/ }).first().click(); const form = page.locator("dialog[open]"), field = form.locator("input[inputmode=decimal]"); await form.locator("input[type=radio]").first().check();
  for (const bad of ["12 %", "1e400", "-", "2000000000000000"]) { await field.fill(bad); need(await form.locator("button[type=submit]").isDisabled() && /not a figure/.test(await form.innerText()), `still wrong: "${bad}" can be sent as a figure`); }
  await field.fill("1.200,50"); need(/reads this as 1,200\.5\b/.test(await form.innerText()), "still wrong: how the figure was read is not shown"); let told = null; page.on("request", (r) => { if (/still-wrong$/.test(r.url())) told = r.postDataJSON(); }); await confirm(page, ""); need(told?.expected_value === 1200.5, `still wrong: 1.200,50 was sent as ${told?.expected_value}`);
  const t = await say(page), after = (await get("/my-feedback", "none", "finance.01@example.invalid")).body.feedback.filter((x) => x.still_wrong).length; need(after > mine.filter((x) => x.still_wrong).length, `still wrong: it was not recorded. "${t}"`); await page.context().close(); return `"${t}"`;
});

await flow("hand over", async () => {
  const page = await person(b, { role: "approver", user: "flow.away@example.invalid", still: true }); await open(page, "/desk"); await page.getByRole("button", { name: "Hand over my work" }).click();
  await confirm(page, "", async (d) => { await d.locator("input[type=email], input").first().fill("tomas.approver@example.invalid"); const at = new Date(Date.now() + 3 * 864e5).toISOString().slice(0, 16); const dates = d.locator("input[type=date], input[type=datetime-local]"); await dates.last().fill((await dates.last().getAttribute("type")) === "date" ? at.slice(0, 10) : at); });
  const list = (await get("/delegations", "approver", "flow.away@example.invalid")).body.delegations; need(list.filter((x) => x.state !== "ended").length === 1, `hand over: ${list.length} on record. "${await say(page)}"`); await page.getByRole("button", { name: /^End/ }).first().click(); await page.waitForTimeout(800);
  need((await get("/delegations", "approver", "flow.away@example.invalid")).body.delegations.every((x) => x.state === "ended"), "hand over: it did not end"); await page.context().close(); return "made and ended";
});

await flow("privacy", async () => {
  const page = await person(b, { role: "governance", user: "flow.privacy@example.invalid", still: true }); await open(page, "/admin"); need(await page.getByRole("button", { name: "Place a hold" }).count() === 1, "privacy: governance cannot place a hold");
  await page.getByRole("button", { name: "Place a hold" }).click(); await confirm(page, "Asked for by the legal team."); need(!!(await get("/admin/privacy")).body.hold_everyone, "privacy: no hold"); await settled(page);
  await page.getByRole("button", { name: "Lift a hold" }).click(); await confirm(page, "The matter is closed."); need(!(await get("/admin/privacy")).body.hold_everyone, "privacy: the hold is still there"); await page.context().close(); return "a hold was placed and lifted by governance";
});

await flow("refusals", async () => {
  const seen = [];
  for (const [role, route, want] of [["none", "/desk", /not|only|ask/i], ["none", "/ops", /not|only|ask/i], ["reviewer", "/desk", /You can read the desk/], ["approver", "/audit", /not|only|ask/i], ["reviewer", "/admin", /for admins/]]) {
    const page = await person(b, { role, user: `flow.${role}@example.invalid`, still: true }); await open(page, route); const t = await page.locator("main").innerText(); need(want.test(t) && !/undefined|NaN|\[object|null/.test(t), `refusals: ${role} on ${route}: ${t.slice(0, 120)}`); seen.push(`${role} ${route}`); await page.context().close();
  } return seen.join(", ");
});
await flow("draft kept", async () => {
  /* what was typed is not lost when the dialog closes, and is gone once it was sent */
  const page = await person(b, { role: "approver", user: "flow.draft@example.invalid", still: true }), id = (await get("/desk/items?page_size=1", "approver")).body.items[0].fix_id; await open(page, `/desk/${id}`);
  await page.getByRole("button", { name: /^Reject/ }).click(); await page.locator("dialog textarea").fill("Half a sentence"); await page.keyboard.press("Escape"); await page.waitForTimeout(300);
  if (await page.locator("dialog[open]").count()) await page.keyboard.press("Escape"); await page.getByRole("button", { name: /^Reject/ }).click(); const kept = await page.locator("dialog textarea").inputValue(); need(kept === "Half a sentence", `draft kept: found "${kept}"`); await page.context().close(); return `"${kept}" is still there`;
});
await b.close(); if (passed.length) said.push(`not run, this store lacks what they need: ${passed.join(", ")}`); save("flows.json", { said, passed, problems }); finish(problems, said.join("\n"));
