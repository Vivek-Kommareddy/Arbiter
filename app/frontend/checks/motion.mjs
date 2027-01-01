/* A person who asked for less motion gets none: no animation or transition runs longer than a blink, on any screen.
   And with motion allowed nothing goes on for ever: no animation of the style sheet, no drawing that a script repeats, and
   the colour field behind the glass is the same picture later on. */
import { BASE, browser, finish, save, settled } from "./lib.mjs";
import { FIXED } from "./routes.mjs";

const b = await browser(), problems = [], ever = {}, frames = {}; let least = Infinity;
for (const motion of ["reduce", "no-preference"]) {
  const c = await b.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: motion, extraHTTPHeaders: { "x-arbiter-dev-role": "admin", "x-arbiter-dev-user": `motion.${motion}@example.invalid` } }), p = await c.newPage();
  await p.addInitScript(() => { const ask = window.requestAnimationFrame.bind(window); window.asked = 0; window.requestAnimationFrame = (f) => { window.asked++; return ask(f); }; });
  const field = () => p.evaluate(() => document.querySelector(".aurora-canvas")?.toDataURL() || "");
  for (const route of FIXED) {
    await p.goto(BASE + route); await settled(p); if (motion !== "reduce") await p.waitForTimeout(2200);
    const runs = await p.evaluate(() => document.getAnimations().map((a) => { const t = a.effect.getComputedTiming(), e = a.effect.target; return { ms: t.duration, ever: t.iterations === Infinity, on: e ? `${e.tagName.toLowerCase()}.${typeof e.className === "string" ? e.className : ""}${a.effect.pseudoElement || ""}` : "" }; }));
    for (const r of runs) if (motion === "reduce" ? r.ms > 10 || r.ever : r.ever) { ever[r.on] = r.ms; problems.push(`${route} (${motion}): ${r.on} runs ${r.ever ? "for ever" : r.ms + " ms"}`); }
    const was = await field(), asked = await p.evaluate(() => window.asked); await p.waitForTimeout(700);
    const more = (await p.evaluate(() => window.asked)) - asked; least = Math.min(least, was.length); frames[`${route} ${motion}`] = more;
    if (was.length < 500) problems.push(`${route} (${motion}): the colour field is not painted`); else if (was !== await field()) problems.push(`${route} (${motion}): the colour field moves`);
    if (more > 1) problems.push(`${route} (${motion}): a script goes on drawing, ${more} frames in 0.7 s`);
  }
  await c.close();
}
await b.close(); save("motion.json", { ever, frames, problems });
finish(problems, `${FIXED.length} addresses, with and without motion: animations, frames that a script asks for, and the colour field`);
