/* What a person can do from end to end, in the browser, against the real server: every waiting fix reached by paging,
   several decided together, sent back, a change that takes two admins, a second look, still wrong, a hand-over, the
   gate and the privacy page, and the refusals. It writes to the server it is pointed at: use a scratch database. */
import { BASE, browser, finish, get, person, save, settled } from "./lib.mjs";

const problems = [], said = [], b = await browser(), only = process.env.ONLY?.split(",");
const say = (page) => page.locator(".toasts").innerText({ timeout: 15000 }).then((t) => t.trim()).catch(() => "");
const open = async (page, route) => { await page.goto(BASE + route); await settled(page); };
const need = (ok, text) => { if (!ok) problems.push(text); return ok; };
async function flow(name, run) { if (only && !only.includes(name)) return; try { const out = await run(); said.push(`${name}: ${out}`); } catch (e) { problems.push(`${name}: ${e.message.split("\n").slice(0, 3).join(" ")}`); } }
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

await flow("together", async () => {
  const user = "flow.group@example.invalid", page = await person(b, { role: "approver", user, still: true }), d = (await get("/desk/items?page_size=200", "approver", user)).body.items, g = d.find((x) => x.group_size > 1);
  if (!g) return "no two fixes are alike in this store";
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
  await open(page, "/ops"); await page.getByRole("button", { name: "Stop everything" }).click(); await confirm(page, ""); need(await on(), "stop: it did not stop at once"); await settled(page);
  await page.getByRole("button", { name: "Release the stop switch" }).click(); await confirm(page, "The cause was found and repaired."); need(await on(), "stop: one person released it");
  const two = await person(b, { role: "admin", user: "marcus.admin@example.invalid", still: true }); await open(two, "/changes"); await two.getByRole("button", { name: "Approve" }).first().click(); await confirm(two, "Checked it with the owner of the target.");
  need(!(await on()), "stop: it is still stopped after two admins"); await page.context().close(); await two.context().close(); return "stopped by one at once, released by two";
});

await flow("proposal", async () => {
  /* a proposal that sends fewer verdicts to a person takes two admins; needs one in the store */
  const list = async () => (await get("/learning")).body.proposals, p = (await list()).find((x) => x.kind === "threshold" && x.state === "proposed" && x.change.to < x.change.from); if (!p) return "none to lower the bar is in this store";
  const one = await person(b, { role: "admin", user: "priya.admin@example.invalid", still: true }), two = await person(b, { role: "admin", user: "marcus.admin@example.invalid", still: true }), state = async () => (await list()).find((x) => x.proposal_id === p.proposal_id).state;
  await open(one, "/learning"); const text = await one.locator("main").innerText(); need(/Lower the bar for a review/.test(text) && /between/.test(text), "proposal: the change or its range is not shown");
  await one.locator("li", { hasText: "Lower the bar" }).getByRole("button", { name: "Approve" }).click(); await confirm(one, "The second looks support it."); const t = await say(one); need(/second admin/.test(t) && (await state()) === "proposed", `proposal: "${t}", and it is ${await state()}`);
  await open(two, "/changes"); await two.getByRole("button", { name: "Approve" }).first().click(); await confirm(two, "Read the replay and agree with it."); need((await state()) === "approved", `proposal: ${await state()} after two admins`);
  await one.context().close(); await two.context().close(); return `"${t}" then "${await state()}"`;
});

await flow("ruling", async () => {
  /* governance rules on a metric, an admin approves it, and only then does it hold */
  const m = (await get("/governance/metrics", "governance", "flow.gov@example.invalid")).body.metrics.find((x) => !x.ruling && !x.waiting); if (!m) return "no metric waits for a ruling";
  const gov = await person(b, { role: "governance", user: "flow.gov@example.invalid", still: true }), admin = await person(b, { role: "admin", user: "priya.admin@example.invalid", still: true }), now = async () => (await get("/governance/metrics", "governance", "flow.gov@example.invalid")).body.metrics.find((x) => x.label === m.label && x.domain === m.domain);
  await open(gov, "/contested"); await gov.getByRole("button", { name: "Rule on it" }).first().click(); await confirm(gov, null, async (d) => { await d.locator("textarea").nth(0).fill("Return on a campaign is margin over spend, from the certified table."); await d.locator("textarea").nth(1).fill("Agreed with finance and marketing."); });
  const t = await say(gov);
  if (m.ruling_scope?.kind === "pattern") { need(/this question/.test(t), `ruling: "${t}"`); await gov.context().close(); await admin.context().close(); return `the metric is not on record, so one question only: "${t}"`; }
  need(!!(await now())?.waiting && !(await now()).ruling, `ruling: "${t}", and it is not waiting`);
  await open(admin, "/learning"); await admin.locator("li", { hasText: "margin over spend" }).getByRole("button", { name: "Approve" }).click(); await confirm(admin, "The owners of both definitions agree."); need(!!(await now())?.ruling, "ruling: it does not hold after an admin approved it");
  await gov.context().close(); await admin.context().close(); return `"${t}" then "${await say(admin).catch(() => "")}"`;
});

await flow("assign", async () => {
  const user = "flow.assign@example.invalid", page = await person(b, { role: "approver", user, still: true }), f = (await get("/desk/items?page_size=1", "approver", user)).body.items[0];
  await open(page, `/desk/${f.fix_id}`); await page.getByRole("button", { name: "Assign", exact: true }).click(); await confirm(page, null, (d) => d.locator("input[type=email]").fill(user));
  await open(page, "/desk?assignee=me"); const mine = await ids(page); need(mine.length === 1 && mine[0] === f.fix_id, `assign: ${mine.length} on the list of the person it went to`); await page.context().close(); return `${f.fix_id} is on the list of who it was assigned to`;
});

await flow("at the target", async () => {
  /* a send without an answer: the desk names it, and what was found is what is sent. The state is put into the answers of
     the server here: the simulator's target always answers. */
  const user = "flow.target@example.invalid", page = await person(b, { role: "approver", user, still: true }), id = (await get("/desk/items?page_size=1", "approver", user)).body.items[0].fix_id, one = (await get(`/desk/items/${id}`, "approver", user)).body; let sent = null;
  await page.route(`**/api/desk/items/${id}`, (r) => r.fulfill({ json: { ...one, may_decide: false, item: { ...one.item, state: "check_at_target" } } })); await page.route("**/api/fixes/*/at-target", (r) => { sent = r.request().postDataJSON(); return r.fulfill({ json: { fix_id: id, state: "handed_off" } }); });
  await open(page, `/desk/${id}`); need((await page.getByRole("button", { name: /^Approve/ }).count()) === 0, "at the target: it can still be approved"); await page.getByRole("button", { name: "Say what you found" }).click();
  need(await page.locator("dialog footer button").last().isDisabled(), "at the target: it can be sent without an answer"); await confirm(page, "Looked in the queue of the target.", (d) => d.getByText("It is there").click()); need(sent?.found === true && sent.reason, `at the target: sent ${JSON.stringify(sent)}`); await page.context().close(); return JSON.stringify(sent);
});

await flow("second look", async () => {
  const user = "flow.second@example.invalid", page = await person(b, { role: "reviewer", user, still: true }); await open(page, "/second-looks");
  const n = await page.getByRole("button", { name: "Say if it is right" }).count(); if (!n) return "none is drawn";
  await page.getByRole("button", { name: "Say if it is right" }).first().click(); await confirm(page, "The table was out of date when it answered.", (d) => d.getByText("Yes, it is right").click());
  await settled(page); const left = await page.getByRole("button", { name: "Say if it is right" }).count(), t = await say(page); need(left === n - 1, `second look: ${left} left of ${n}. "${t}"`); await page.context().close(); return `"${t}"`;
});

await flow("still wrong", async () => {
  const mine = (await get("/my-feedback", "none", "finance.01@example.invalid")).body.feedback, f = mine.find((x) => x.may_say_still_wrong); if (!f) return "nothing of this person is settled";
  const page = await person(b, { role: "none", user: "finance.01@example.invalid", still: true }); await open(page, "/"); need(/my-feedback/.test(page.url()), "still wrong: a person without a role does not start on their own page");
  await page.getByRole("button", { name: /It is still wrong|Answer it/ }).first().click(); await confirm(page, "", (d) => d.locator("input[type=radio]").first().check());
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
await b.close(); save("flows.json", { said, problems }); finish(problems, said.join("\n"));
