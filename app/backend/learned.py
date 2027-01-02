"""What Arbiter learned, from which case, and what that has changed since.

Each ruling of a person is one row in the memory. Its effects are not written down anywhere, so they are counted here from what
happened after it: cases sent to a person because of a corrected verdict, investigations that began with the test that had
settled earlier ones, and findings that were trusted less because of an agent's record.
"""
from __future__ import annotations

from collections import defaultdict

from core import learning, reasoning
from core.dossier import W, called, many, the


def _after(times: list[str], at: str | None) -> int:
    return sum((t or "") > (at or "") for t in times)


def _kind(key: str) -> str:
    domain, trigger, *_ = key.split("|")
    return f" ({W(trigger)}, {'any subject area' if domain == '*' else W(domain)})"


def _said(v: dict, ruled: dict | None, replaced: dict | None) -> str:
    """What was said before, and what a person made of it. Both are read from the verdicts themselves: the memory keeps the cause in
    a form for counting, in which "could not be settled" and "nobody was at fault" are one."""
    truth = f'"{called(v["truth"])}"'
    if replaced:
        return (f"Arbiter could not settle it, and a person ruled {truth}." if replaced["verdict"] == "unresolved" else f'Arbiter said "{called(replaced["sub_cause"] or replaced["verdict"])}", and a person ruled {truth}.')
    if (ruled or {}).get("verdict") == "unresolved":
        return f"Arbiter could not settle it, and a person confirmed that. The figure had been checked and was right, so the case counts as {truth}."
    return f"A person {'ruled' if v.get('lesson') or (ruled or {}).get('rule') == 'human_review' else 'confirmed'} {truth}."


def rows(store, most: int = 40) -> dict:
    """{"from": [...], "effects": {...}}: what was learned from each case, newest first, and what it all came to."""
    kept = {m["scope"]: m["value"] for m in store.select("memory", {"kind": "absorbed"})}
    newest = sorted(kept, key=lambda c: ((kept[c].get("ruled") or [None, None])[1] or "", c), reverse=True)[:most]
    warned = defaultdict(list)          # the evidence of a corrected verdict -> when a later case with the same evidence was sent to a person
    escalated = [m for m in store.select("messages", {"kind": "escalate"}, columns=["case_id", "payload", "time"]) if (m["payload"] or {}).get("truth_then")]
    plans = [m for m in store.select("messages", {"kind": "plan"}, columns=["case_id", "payload", "time"]) if (m["payload"] or {}).get("reason") == "playbook"]
    about = sorted({m["case_id"] for m in escalated + plans if m["case_id"]})
    cases = {c["case_id"]: c for c in store.select("cases", {"case_id": ("in", about)}, columns=["case_id", "domain", "trigger", "turn_id", "state"])} if about else {}
    found = defaultdict(list)
    for f in store.select("findings", {"case_id": ("in", sorted({m["case_id"] for m in escalated}))}, order="created_at asc") if escalated else []:
        found[f["case_id"]].append(f)
    turns = {t["turn_id"]: t for t in store.select("turns_redacted", {"turn_id": ("in", [cases[m["case_id"]]["turn_id"] for m in escalated if m["case_id"] in cases])})} if escalated else {}
    for m in escalated:
        if m["case_id"] in cases:
            seen = reasoning.observe(found[m["case_id"]], turns.get(cases[m["case_id"]]["turn_id"]))
            warned[learning.signature(seen)].append((m["time"], m["case_id"]))
    led = defaultdict(list)             # the kind of case -> when one was begun with the test that had settled the others
    for m in plans:
        c = cases.get(m["case_id"])
        if c:
            led[f"{c['domain'] or '*'}|{c['trigger']}"].append(m["time"])
    verdicts = defaultdict(list)
    for x in store.select("verdicts", {"case_id": ("in", sorted(newest))}, columns=["verdict_id", "case_id", "verdict", "sub_cause", "rule", "review_outcome", "created_at"], order="created_at asc") if newest else []:
        verdicts[x["case_id"]].append(x)
    out = []
    for case_id in newest:
        v = kept[case_id]
        ruled = next((x for x in verdicts[case_id] if x["verdict_id"] == (v.get("ruled") or [None])[0]), None)
        replaced = next((x for x in reversed(verdicts[case_id]) if x["review_outcome"] == "overturned" and x["rule"] != "human_review"), None) if ruled and ruled["rule"] == "human_review" else None
        at, lesson, book = (v.get("ruled") or [None, None])[1], v.get("lesson"), v.get("playbook")
        taught, since = [], []
        if lesson:
            taught.append("When the rules say the same of a new case with the same evidence, a person reads it.")
            n = len({c for t, c in warned.get(lesson[0], []) if (t or "") > (at or "") and c != case_id})
            since.append(f"{many(n, 'later case')} with the same evidence went to a person for this reason." if n else "No later case has gone to a person for this reason.")
        if book:
            kind = "|".join(book[0].split("|")[:2])
            n = _after(led.get(kind, []), at)
            taught.append(f"In a case of this kind{_kind(book[0])}, {the(book[1])} removed most of the doubt.")
            since.append(f"{many(n, 'later investigation')} of this kind began with the test that had settled the earlier ones." if n else "No later investigation has begun with it yet.")
        out.append({"case_id": case_id, "at": at, "truth": v["truth"], "domain": v.get("domain"), "corrected": bool(lesson), "said": replaced and (f"{replaced['verdict']}:{replaced['sub_cause']}" if replaced["sub_cause"] else replaced["verdict"]), "taught": taught, "since": since,
                    "sentence": _said(v, ruled, replaced)})
    out.sort(key=lambda r: (r["at"] or "", r["case_id"]), reverse=True)
    held = {c for hits in warned.values() for _, c in hits}
    return {"from": out, "effects": {"cases_sent_to_a_person": len(held), "investigations_led": sum(map(len, led.values())), "confidence_lowered": store.count("guard_events", {"rule": "confidence_above_record"}),
                                            "changes_approved": store.count("proposals", {"state": "approved"})}}


def prior_sentence(p: dict) -> str:
    """Where FRIDAY starts from in one subject area, and how far that is from where it was built to start."""
    top = max(p["shift"], key=lambda x: abs(x["learned"] - x["design"]), default=None) if p.get("shift") else None
    if not top:
        return "What was learned here comes from too few people to be shown."
    where = "Across every subject area" if p["domain"] == "*" else f"In {W(p['domain'])}"
    return f"{where}, \"{called(top['hypothesis'])}\" is now assumed in {top['learned']:.0%} of cases before any test. It was built with {top['design']:.0%}."
