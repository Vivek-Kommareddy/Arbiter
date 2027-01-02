import own from "./words.json";

/* What to print for every code the API can send. The server sends its own text (`labels` in GET /api/meta) and that
   wins. words.json holds a sentence for every code of every closed list as well, so that a screen has words before the
   server has answered, and for the lists the server does not name. tests/interface/test_words.py fails when one is missing. */

export type Kind = keyof typeof own | (string & {});
let served: Record<string, Record<string, string>> = {};
export const serve = (labels: any) => { if (labels && typeof labels === "object") served = labels; };

export const words = (s?: string | null) => (s || "").replace(/_/g, " ");
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export function say(kind: Kind, code?: string | null): string {
  if (!code) return "";
  const mine = (own as Record<string, Record<string, string>>)[kind];
  return served[kind]?.[code] ?? mine?.[code] ?? cap(words(code));
}
/** Is there a text for this code in this list? */
export const named = (kind: Kind, code: string) => !!(served[kind]?.[code] ?? (own as Record<string, Record<string, string>>)[kind]?.[code]);
/** The same in the middle of a sentence. Names (FRIDAY, Genie One) keep their capitals. */
export const says = (kind: Kind, code?: string | null) => { const s = say(kind, code); return /^[A-Z][a-z' ]/.test(s) && !/^(Genie|Verifier)/.test(s) ? s.charAt(0).toLowerCase() + s.slice(1) : s; };

/** A candidate cause, whichever way it is written: `wrong_source`, `ai_wrong:wrong_source`, `data_wrong`. */
export const cause = (h?: string | null) => (h ? served.cause?.[h] ?? say("cause", h.replace(/^ai_wrong:/, "")) : "");
/** The verdict and what made it so, in one line. */
export const verdictLine = (v?: string | null, sub?: string | null) => (v ? say("verdict", v) + (sub ? ": " + says("cause", sub) : "") : "Under investigation");
/** What the verdict means, said for its cause: a run that stopped is no misuse of sound data. */
export const verdictSays = (v?: string | null, sub?: string | null) => (v === "ai_wrong" && sub && named("cause_says", sub) ? say("cause_says", sub) : say("verdict_says", v));
/** What a verdict rests on: `answer_incorrect`, or a claim and what about it counted, as `context_cause.status`. */
export const evidence = (s: string) => (named("rests_on", s) ? say("rests_on", s) : say("claim", s.split(".")[0]));
export const agent = (a?: string | null) => (a && a.includes("@") ? a.split("@")[0] : say("agent", a));
export const codes = (kind: keyof typeof own) => Object.keys(own[kind]);
