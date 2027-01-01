/* How a figure that somebody types is read, whichever way they write it. No browser and no server: src/format.ts itself. */
import { transform } from "esbuild";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { finish, here } from "./lib.mjs";

const { code } = await transform(readFileSync(join(here, "..", "src", "format.ts"), "utf8"), { loader: "ts" });
const { figure, exactly } = await import("data:text/javascript;base64," + Buffer.from(code).toString("base64"));
const READ = { "1200": 1200, "1,200": 1200, "1,200.50": 1200.5, "1.200,50": 1200.5, "1,5": 1.5, "1.5": 1.5, "1.200": 1.2, "0,5": 0.5, "0,125": 0.125, ".5": 0.5, "1 200": 1200, "1 200,5": 1200.5, "1\u00a0234\u00a0567.8": 1234567.8, "1'200.5": 1200.5,
  "1.234.567": 1234567, "1,234,567": 1234567, "1.234.567,89": 1234567.89, "12,34": 12.34, "-3,5": -3.5, "\u22123.5": -3.5, " 42 ": 42, "0": 0, "1234,567": 1234.567, "1234.5678": 1234.5678 };
const NOT = ["", " ", "-", ".", ",", "1e400", "1e3", "12 %", "%", "abc", "1,20,0", "1,2.3", "1.2,3.4", "12,34,567", "1 20", "1 2", "1,", "1..5", "--5", "1,234.567.8", "Infinity", "NaN", "0x10", "\u00bd", "1,5,"];
const problems = [];
for (const [text, want] of Object.entries(READ)) if (figure(text) !== want) problems.push(`"${text}" is read as ${figure(text)}, not ${want}`);
for (const text of NOT) if (figure(text) !== null) problems.push(`"${text}" is no figure and is read as ${figure(text)}`);
/* What the app writes itself is read back as the same number, and so is the same number written the German way. */
let back = 0;
for (let i = 0; i < 4000; i++) { const n = Math.round((i * 7919) % 99991 * 10 ** (i % 5)) / 10 ** (i % 4), text = exactly(n), other = text.replace(/[.,]/g, (m) => (m === "." ? "," : ".")); back++; if (figure(text) !== n) problems.push(`${n} written as ${text} is read as ${figure(text)}`); if (/[.,].*[.,]/.test(other) && figure(other) !== n) problems.push(`${n} written as ${other} is read as ${figure(other)}`); }
finish(problems, `${Object.keys(READ).length} ways to write a figure, ${NOT.length} texts that are none, ${back} numbers written and read back`);
