/* A person who asked for less motion gets none: no animation or transition runs longer than a blink, on any screen.
   And with motion allowed, nothing but the slow colour field goes on for ever. */
import { BASE, browser, finish, save, settled } from "./lib.mjs";
import { FIXED } from "./routes.mjs";

const b = await browser(), problems = [], ever = {};
for (const motion of ["reduce", "no-preference"]) {
  const c = await b.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: motion, extraHTTPHeaders: { "x-arbiter-dev-role": "admin", "x-arbiter-dev-user": `motion.${motion}@example.invalid` } }), p = await c.newPage();
  for (const route of FIXED) {
    await p.goto(BASE + route); await settled(p); if (motion !== "reduce") await p.waitForTimeout(2200);
    const runs = await p.evaluate(() => document.getAnimations().map((a) => { const t = a.effect.getComputedTiming(), e = a.effect.target; return { ms: t.duration, ever: t.iterations === Infinity, on: e ? `${e.tagName.toLowerCase()}.${typeof e.className === "string" ? e.className : ""}${a.effect.pseudoElement || ""}` : "" }; }));
    for (const r of runs) if (motion === "reduce" ? r.ms > 10 || r.ever : r.ever) { ever[r.on] = r.ms; if (motion === "reduce" || !/aurora|liquid|wave|i\b/.test(r.on)) problems.push(`${route} (${motion}): ${r.on} runs ${r.ever ? "for ever" : r.ms + " ms"}`); }
  }
  await c.close();
}
await b.close(); save("motion.json", { ever, problems });
finish(problems, `${FIXED.length} addresses, with and without motion. What never stops when motion is allowed: ${Object.entries(ever).map(([k, v]) => `${k} (${v} ms)`).join(", ") || "nothing"}`);
