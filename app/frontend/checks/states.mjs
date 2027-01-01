/* Every screen when the server does not give what it usually gives. For each address each of its answers is, in turn:
   refused with 500, refused with 403, cut off, emptied (every list), of a shape nobody expects, wrong in every other part (twice, so
   that each part is wrong once), unsure (every number that may be missing is null), and
   without anything that is not there yet (every part that may be null or left out). A screen may say that something is
   missing. It may not go blank, print `undefined`, `NaN` or a code, or break. When a part is wrong it has to say which.
   Each fault is put into every read of the address except who is signed in, so all of a screen's panes meet it. */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { BASE, browser, finish, here, person, save, settled } from "./lib.mjs";
import { routes } from "./routes.mjs";

const walk = (v, f) => (Array.isArray(v) ? f("list", v.map((x) => walk(x, f))) : v && typeof v === "object" ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, walk(x, f)])) : f("leaf", v));
const SURE = /page|total|size|count/;
const unsure = (v, k = "") => (Array.isArray(v) ? v.map((x) => unsure(x, k)) : v && typeof v === "object" ? Object.fromEntries(Object.entries(v).map(([q, x]) => [q, unsure(x, q)])) : typeof v === "number" && !SURE.test(k) ? null : v);
/* Every other part of an answer becomes something else: an object where there was a list or a text, a text where there was an object. */
const half = (odd) => async (r) => { const a = await r.fetch(), b = await a.json(); return r.fulfill({ response: a, json: b && typeof b === "object" && !Array.isArray(b) ? Object.fromEntries(Object.entries(b).map(([k, x], i) => [k, i % 2 === odd ? (x && typeof x === "object" && !Array.isArray(x) ? "surprise" : { surprise: 1 }) : x])) : b }); };
/* An answer in which nothing that may be missing is there yet: what may be null is null, what may be left out is left out. That is no fault
   of the answer, so no screen may call a part of it unreadable. Which parts those are is in src/shapes.json. */
const KNOWN = Object.entries(JSON.parse(readFileSync(join(here, "../src/shapes.json"), "utf8"))).map(([k, s]) => [new RegExp("^" + k.replace(/:\w+/g, "[^/]+") + "$"), s]);
const bare = (s, v) => (v === null || typeof s === "string") ? v : Array.isArray(s) ? (s.length === 2 ? null : Array.isArray(v) ? v.map((x) => bare(s[0], x)) : v) : "" in s ? null : s["*"] ? v
  : Object.fromEntries(Object.entries(v).filter(([k]) => !(k + "?" in s)).map(([k, x]) => [k, k in s ? bare(s[k], x) : x]));
const early = async (r) => { const a = await r.fetch(), at = new URL(r.request().url()).pathname.replace(/^\/api/, ""), s = KNOWN.find(([x]) => x.test(at))?.[1]; return r.fulfill({ response: a, json: s && a.ok() ? bare(Object.fromEntries(Object.entries(s).filter(([k]) => k)), await a.json()) : await a.json() }); };
const FAULTS = {
  "nothing there yet": early,
  "500": (r) => r.fulfill({ status: 500, json: { detail: "Arbiter could not finish this. The number for support is e1b2c3.", error_id: "e1b2c3" } }), "403": (r) => r.fulfill({ status: 403, json: { detail: "This page is for approvers." } }), "cut off": (r) => r.abort("connectionreset"),
  emptied: async (r) => { const a = await r.fetch(); return r.fulfill({ response: a, json: walk(await a.json(), (k, v) => (k === "list" ? [] : v)) }); }, misshapen: (r) => r.fulfill({ json: { surprise: 1 } }), "wrong in part": half(0), "wrong in the other part": half(1), unsure: async (r) => { const a = await r.fetch(); return r.fulfill({ response: a, json: unsure(await a.json()) }); },
};
const only = process.env.ONLY?.split(","), list = (await routes()).filter((x) => x !== "/nowhere" && (!only || only.includes(x))), b = await browser(), problems = [], seen = [], fell = [], said = []; let views = 0;
for (const [fault, act] of Object.entries(FAULTS)) {
  const page = await person(b, { role: "admin", user: `state.${fault.replace(" ", "")}@example.invalid`, still: true });
  await page.route(/\/api\/(?!me\b|meta\b)/, (r) => (r.request().method() === "GET" ? act(r).catch(() => {}) : r.continue()));
  for (const route of list) {
    page.faults.length = 0; await page.goto(BASE + route); await settled(page); views++;
    const s = await page.evaluate(() => ({ text: document.querySelector("main")?.innerText || "", nav: document.querySelectorAll("nav a").length, h1: document.querySelectorAll("h1").length })), at = `${route} (${fault})`;
    if (!s.nav) problems.push(`${at}: the whole app is gone`); else if (/This screen broke/.test(s.text)) { fell.push(at); problems.push(`${at}: the screen broke. ${page.faults.find((f) => /Error/.test(f)) || ""}`); }
    if (fault === "nothing there yet" && /could not be read/.test(s.text)) problems.push(`${at}: a part that may be missing is called unreadable`);
    if (/wrong in/.test(fault) && /could not be read/.test(s.text)) said.push(at);
    if (s.text.replace(/\s/g, "").length < 40) problems.push(`${at}: the screen is blank`);
    const odd = s.text.match(/.{0,40}\b(undefined|NaN|Infinity|\[object Object\]|null)\b.{0,30}/); if (odd) problems.push(`${at}: prints "${odd[0]}"`);
    for (const f of page.faults) if (/TypeError|ReferenceError|Minified React/.test(f)) problems.push(`${at}: ${f.slice(0, 200)}`);
    seen.push({ at, text: s.text.slice(0, 300) });
  }
  await page.context().close();
}
await b.close(); save("states.json", { seen, fell, problems }); finish([...new Set(problems)], `${views} views: ${list.length} addresses x ${Object.keys(FAULTS).length} faults. ${fell.length} say "This screen broke". ${said.length} of ${list.length * 2} views with a wrong part name the part`);
