"""What would have to be different for the verdict to be another one.

The fixed rules are run again on the case's own findings with one thing changed, then with two, and the first change that
alters the verdict is what the page shows. Nothing is stored and no agent is asked: this reads what is there. It says what
the rules rest on. It does not say what is likely, and it is no evidence about the case.
"""
from __future__ import annotations

from itertools import combinations

from rules import engine

GONE = {
    "answer_incorrect": "the figure had not been found wrong", "answer_correct": "the figure had not been found right", "context_cause": "no cause had been found",
    "source_unhealthy": "nothing had been found wrong with the tables", "source_healthy": "the tables had not been found sound", "dual_definition": "there were only one certified definition",
    "rating_split": "the ratings did not differ by team", "stated_expectation": "the person had not said what they expected", "definition_match": "no other certified definition gave the answer's figure",
    "unit_or_scale_mismatch": "the unit had been right", "visibility_scoped": "no policy limited who sees the tables", "check_conflict": "the two checks agreed", "intermittent": "the answer were the same every time",
    "answer_unverifiable": "the figure could have been checked", "failure_region": "related questions had not been tried", "sql_diff": "the SQL had not been compared"}
ADDED = {
    "answer_incorrect": ({"answer_value": 1.0, "verified_value": 2.0}, "the figure had been checked and found wrong"), "answer_correct": ({}, "the figure had been checked and found right"),
    "context_cause": ({"sub_cause": "wrong_source"}, "a cause had been found"), "source_unhealthy": ({"material": "yes"}, "something had been found wrong with the tables"),
    "source_healthy": ({}, "the tables had been checked and found sound"), "dual_definition": ({"definitions": 2}, "there were a second certified definition"),
    "rating_split": ({"follows_team_lines": True}, "the ratings differed by team"), "stated_expectation": ({"direction": "different"}, "the person had said which figure they expected"),
    "unit_or_scale_mismatch": ({"factor": 100.0, "stated": "wrong"}, "the figure had been right and its unit wrong"), "definition_match": ({"definition": "another", "matches": True, "is_default": False}, "another certified definition had given the answer's figure"),
    "visibility_scoped": ({"affects_measure": "yes"}, "a policy had limited this figure")}
FIELD = {
    ("source_unhealthy", "material"): {"yes": "what was wrong with the table had changed the figure", "no": "what was wrong with the table had not changed the figure"},
    ("visibility_scoped", "affects_measure"): {"no": "the policy did not touch this figure", "yes": "the policy limited this figure"},
    ("context_cause", "basis"): {"experiment": "an experiment had shown the cause"},
    ("rating_split", "follows_team_lines"): {True: "the ratings followed the teams", False: "the ratings did not follow the teams"}}


def _key(v: dict) -> tuple:
    return v["verdict"], v["sub_cause"]


def apply(findings: list[dict], change: dict) -> list[dict]:
    """The findings with one change made."""
    if change["how"] == "gone":
        return [f for f in findings if f["claim"] != change["claim"]]
    if change["how"] == "changed":
        return [{**f, "value": {**(f["value"] or {}), change["field"]: change["to"]}} if f["claim"] == change["claim"] else f for f in findings]
    return findings + [{"finding_id": None, "agent": "", "claim": change["claim"], "value": ADDED[change["claim"]][0], "confidence": 0.9}]


def _changes(findings: list[dict], used: list[str]) -> list[dict]:
    """Every single change worth trying: what the verdict rests on first, then what else was found, then what was not."""
    there = {f["claim"]: f for f in findings}
    order = sorted((c for c in there if c in GONE), key=lambda c: (c not in used, list(GONE).index(c)))
    out = [{"claim": c, "how": "gone", "finding_id": there[c].get("finding_id"), "sentence": f"If {GONE[c]}"} for c in order]
    for (c, field), words in FIELD.items():
        if c in there:
            out += [{"claim": c, "how": "changed", "field": field, "to": to, "finding_id": there[c].get("finding_id"), "sentence": f"If {text}"} for to, text in words.items() if (there[c]["value"] or {}).get(field) != to]
    return out + [{"claim": c, "how": "added", "finding_id": None, "sentence": f"If {text}"} for c, (_, text) in ADDED.items() if c not in there]


def shortest(findings: list[dict], verdict: dict, rules: dict, precedents: list[dict], threshold: float) -> tuple[dict | None, str | None]:
    """(the shortest change that gives another verdict, or None; why there is none to show)."""
    decide = lambda rows: engine.decide(rows, rules, precedents=precedents, review_threshold=threshold)       # noqa: E731
    if verdict.get("reviewer") and verdict.get("rule") == "human_review":
        return None, "A person gave this verdict, so no change to the evidence would alter it by itself."
    now = decide(findings)
    if verdict.get("rule") == "known_pattern":
        return None, "This verdict was taken over from an earlier case with the same problem."
    if now["rule"] == "binding_precedent":
        return None, "A ruling decides this case, whatever the evidence says. It would take another ruling."
    if _key(now) != (verdict["verdict"], verdict["sub_cause"]):
        return None, "The rules in use today would decide this case differently from when it was decided."
    singles = _changes(findings, [s.split(".")[0] for s in now["support"]["for"]])
    first, other = None, []
    for n in (1, 2):
        for group in combinations(singles, n):
            if n == 2 and group[0]["claim"] == group[1]["claim"]:
                continue
            rows = findings
            for c in group:
                rows = apply(rows, c)
            then = decide(rows)
            if _key(then) == _key(now):
                continue
            if first is None:
                first = (group, then)
            elif n == 1 and len(other) < 3:
                other.append(group[0]["sentence"])
        if first:
            break
    if first is None:
        return None, "No one or two changes to the evidence would give another verdict."
    group, then = first
    said = group[0]["sentence"] + "".join(", and " + c["sentence"][0].lower() + c["sentence"][1:] for c in group[1:])
    return {"changes": [{k: c.get(k) for k in ("finding_id", "claim", "how", "sentence")} for c in group], "verdict": then["verdict"], "sub_cause": then["sub_cause"],
            "review": then["needs_review"], "sentence": said, "others": other, "edits": list(group)}, None
