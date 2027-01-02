/* Approve, send back, reject, review and look again with the keyboard alone: no click, no script that moves the focus.
   Every stop on the way must be visible: on the screen, and with a mark that shows where the focus is.
   It decides things on the server it is pointed at: use a scratch database. */
import { BASE, browser, finish, get, person, save, settled } from "./lib.mjs";

const problems = [], done = [], b = await browser();
const now = (page) => page.evaluate(() => {
  const e = document.activeElement, r = e.getBoundingClientRect(), own = getComputedStyle(e), mark = (s) => (s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 2) || /^H[12]$|^MAIN$|^DIALOG$/.test(e.tagName);
  const near = e.closest("label, .searchbox, .pal-box, .item"), text = (e.getAttribute("aria-label") || e.innerText || e.value || "").trim().replace(/\s+/g, " ").slice(0, 90);
  return { tag: e.tagName, type: e.type || "", cls: typeof e.className === "string" ? e.className : "", text, label: (e.closest("label")?.innerText || e.labels?.[0]?.innerText || "").trim().slice(0, 80), seen: r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < innerHeight, marked: mark(own) || (near ? getComputedStyle(near).outlineStyle !== "none" : false), modal: !!e.closest("dialog[open]") };
});
async function tab(page, want, { max = 160, back = false, who }) {
  for (let i = 0; i < max; i++) {
    await page.keyboard.press(back ? "Shift+Tab" : "Tab");
    const at = await now(page);
    if (at.tag !== "BODY" && (!at.seen || !at.marked)) problems.push(`${who}: the focus cannot be seen on ${at.tag} ${at.type} ${at.cls} "${at.text || at.label}" (${at.seen ? "no mark" : "off the screen"})`);
    if (want(at)) return i + 1;
  }
  problems.push(`${who}: never reached the control it needs`); return null;
}
const press = async (page, ...keys) => { for (const k of keys) { await page.keyboard.press(k); await page.waitForTimeout(120); } };
const toast = async (page) => (await page.locator(".toasts").innerText({ timeout: 20000 }).catch(() => "")).trim();

/* the desk: from the start page to a decision */
for (const [key, verb, after] of [["a", "approve", ["approved", "handed_off", "watching", "sending", "held", "confirmed", "check_at_target"]], ["s", "send back", ["sent_back", "rejected"]], ["r", "reject", ["rejected"]]]) {
  const user = `keys.${key}@example.invalid`, page = await person(b, { role: "approver", user, still: true }), who = verb;
  await page.goto(BASE + "/"); await settled(page);
  let stops = await tab(page, (a) => /^Approval desk/.test(a.text), { who });
  await press(page, "Enter"); await settled(page);
  stops += (await tab(page, (a) => a.tag === "A" && a.text.length > 8, { who })) || 0;      // the first fix in the list
  await press(page, "Enter"); await page.waitForURL(/\/desk\/fix_/, { timeout: 20000 }); await settled(page);
  const id = page.url().match(/fix_\w+/)[0];
  await press(page, key);
  if (!(await now(page)).modal) problems.push(`${who}: the key ${key} opened no dialog, or the focus is not in it`);
  // the work begins where the focus is: what somebody types at once goes into the dialog, and never to a shortcut behind it
  if (key === "s" ? (await now(page)).type !== "radio" : (await now(page)).tag !== "TEXTAREA") problems.push(`${who}: the dialog opens with the focus on ${(await now(page)).tag} "${(await now(page)).text}"`);
  if (key === "s") await press(page, "Space", "ArrowDown");
  if ((await now(page)).tag !== "TEXTAREA") stops += (await tab(page, (a) => a.tag === "TEXTAREA", { who, max: 20 })) || 0;
  await page.keyboard.type("Read the draft and its proof. Decided by keyboard.");
  // the focus stays in the dialog, all the way round
  for (let i = 0; i < 12; i++) { await page.keyboard.press("Tab"); const a = await now(page); if (!a.modal && a.tag !== "BODY") { problems.push(`${who}: Tab leaves the dialog to ${a.text}`); break; } }
  stops += (await tab(page, (a) => a.tag === "BUTTON" && /^(Approve|Send back|Reject)/.test(a.text), { who, max: 20 })) || 0;
  await press(page, "Enter");
  const said = await toast(page), state = (await get(`/desk/items/${id}`, "admin", user)).body?.item?.state;
  if (!after.includes(state)) problems.push(`${who}: ${id} is ${state} afterwards. The page said: ${said}`);
  done.push({ verb, id, state, stops, said }); await page.context().close();
}

/* letters that are still on their way when a dialog closes open no other one */
{
  const page = await person(b, { role: "approver", user: "keys.late@example.invalid", still: true });
  await page.goto(BASE + "/desk"); await settled(page); await tab(page, (a) => a.tag === "A" && a.text.length > 25, { who: "late letters" });
  await press(page, "Enter"); await page.waitForURL(/\/desk\/fix_/, { timeout: 20000 }); await settled(page);
  await press(page, "a"); await page.keyboard.type("Reads are right"); await page.keyboard.press("Escape"); await page.keyboard.type("rsa");
  await page.waitForTimeout(300); if ((await now(page)).modal) problems.push("late letters: what was typed after the dialog closed opened another one");
  await page.waitForTimeout(1100); await press(page, "r"); if ((await now(page)).tag !== "TEXTAREA") problems.push("late letters: a second later the shortcuts do not work again");
  await page.context().close();
}

/* a review: from the start page, through the list, to a ruling */
for (const [outcome, right] of [["confirmed", 0], ["overturned", 1]]) {
  const user = `keys.${outcome}@example.invalid`, page = await person(b, { role: "reviewer", user, still: true }), who = `review (${outcome})`;
  await page.goto(BASE + "/"); await settled(page);
  let stops = await tab(page, (a) => /^Cases/.test(a.text), { who });
  await press(page, "Enter"); await settled(page);
  stops += (await tab(page, (a) => a.type === "radio" || /^Open$/.test(a.text), { who })) || 0;
  await press(page, "ArrowRight"); await page.waitForURL(/state=review/); await settled(page);
  stops += (await tab(page, (a) => a.tag === "A" && a.text.length > 25, { who })) || 0;
  await press(page, "Enter"); await page.waitForURL(/\/cases\/case_/); await settled(page);
  const id = page.url().match(/case_\w+/)[0], before = (await get(`/cases/${id}`, "admin", user)).body;
  stops += (await tab(page, (a) => a.tag === "BUTTON" && /^Review/.test(a.text), { who })) || 0;
  await press(page, "Enter"); await page.waitForTimeout(300);
  if (!/^Confirm it/.test((await now(page)).text)) problems.push(`${who}: the dialog opens with the focus on "${(await now(page)).text}" and not on the decision`);
  for (let i = 0; i < right; i++) await press(page, "ArrowRight");
  if (right) { stops += (await tab(page, (a) => a.tag === "SELECT", { who, max: 12 })) || 0; await page.keyboard.type("The data"); await page.waitForTimeout(150); }
  stops += (await tab(page, (a) => a.tag === "TEXTAREA", { who, max: 15 })) || 0;
  await page.keyboard.type("Read the evidence and the statement. Ruled by keyboard.");
  stops += (await tab(page, (a) => a.tag === "BUTTON" && !/Cancel|Close/.test(a.text), { who, max: 12 })) || 0;
  await press(page, "Enter");
  const said = await toast(page), after = (await get(`/cases/${id}`, "admin", user)).body, v = after.verdicts?.find((x) => x.reviewer === user);
  if (v?.review_outcome !== outcome && !(outcome === "overturned" && v)) problems.push(`${who}: ${id} is still ${after.case.state}. The page said: ${said}`);
  done.push({ verb: who, id, state: after.case.state, verdict: after.case.cause, reviewer: v?.reviewer, stops, said }); await page.context().close();
}

/* Escape closes and puts the focus back; the palette goes anywhere; the skip link comes first */
{
  const who = "around", page = await person(b, { role: "admin", user: "keys.around@example.invalid", still: true });
  await page.goto(BASE + "/"); await settled(page); await press(page, "Tab");
  if (!/^Skip/.test((await now(page)).text)) problems.push("the first stop is not the way past the menu");
  await press(page, "Enter"); if ((await now(page)).tag !== "MAIN") problems.push("the skip link does not lead to the content");
  await press(page, "Control+k"); if ((await now(page)).tag !== "INPUT") problems.push("Ctrl K does not open the search");
  await page.keyboard.type("audit"); await page.waitForTimeout(700); await press(page, "Enter"); await page.waitForURL(/\/audit/, { timeout: 8000 }).catch(() => problems.push("the search does not go to a page by name"));
  await settled(page);
  if ((await now(page)).tag !== "MAIN") problems.push("after a move the focus is not on the new page");
  await tab(page, (a) => /cover-row/.test(a.cls), { who });
  const from = (await now(page)).text; await press(page, "Enter"); if (!(await now(page)).modal) problems.push("the entry does not open by keyboard");
  await press(page, "Escape"); if ((await now(page)).text !== from) problems.push(`Escape does not put the focus back on "${from}"`);
  await page.context().close();
}
await b.close();
save("keyboard.json", { done, problems });
finish(problems, done.map((d) => `${d.verb}: ${d.id} is ${d.state}${d.verdict ? `, ${d.verdict}` : ""} after ${d.stops} stops. "${d.said}"`).join("\n"));
