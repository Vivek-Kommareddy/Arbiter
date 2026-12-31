"""The evidence dossier: everything that backs one verdict, arranged for the person who has to trust it.

Nothing here is new evidence. It is read from what the agents wrote (typed findings), what was rerun, the
verdict and how belief moved, and put in the order a reviewer asks questions: was the answer wrong, what did
the SQL do, what was tried and what did each trial show, how far does it reach, who relied on it, what
decided the verdict, and what is missing. Sentences are built from typed values only; no model writes them.
"""
from __future__ import annotations

from collections import defaultdict

from agents.friday import crossexam
from core import privacy

W = lambda s: str(s or "").replace("ai_wrong:", "").replace("_", " ")  # noqa: E731

EXPERIMENT = {
    "source_health": ("Source health", "Are the cited tables fresh, complete and unchanged?"),
    "status": ("Run status", "Did the turn fail outright, and with what error?"),
    "ambiguity": ("Ambiguity", "Does the question name a term with more than one meaning?"),
    "baseline": ("Reproduce", "Does the failure repeat under a service identity?"),
    "access_removed": ("Remove access", "Does the answer come right when one table or agent is taken away?"),
    "sql_forensics": ("Read the SQL", "Does the statement differ from the certified route?"),
    "window_match": ("Other time windows", "Does the wrong figure equal the right figure for another period?"),
    "metric_match": ("Neighbouring metrics", "Does the wrong figure equal a neighbouring metric?"),
    "ontology_lookup": ("Definition lookup", "Does the ontology hold a definition for this metric?"),
}
DIMENSIONS = [("source", "Source table"), ("measure", "Measure"), ("window", "Time window"), ("segment", "Segment filter"), ("agent", "Genie agent")]


def num(v) -> str:
    if v is None:
        return "–"
    v = float(v)
    if abs(v) >= 1000 or v == int(v):
        return f"{v:,.0f}"
    return f"{v:,.2f}".rstrip("0").rstrip(".")


def describe(f: dict) -> str:
    """One sentence for one finding, from its typed values."""
    v, c = f.get("value") or {}, f["claim"]
    if c == "answer_incorrect":
        return f"Recomputed {num(v.get('verified_value'))} from the certified route; the answer said {num(v.get('answer_value'))}" + \
               (f", {float(v['difference']):.0%} apart (tolerance {float(v.get('tolerance') or 0):.0%})." if v.get("difference") is not None else ".")
    if c == "answer_correct":
        return f"Recomputed {num(v.get('verified_value'))} from the certified route; the answer said {num(v.get('answer_value'))}. They agree."
    if c == "answer_unverifiable":
        return "Could not recompute the answer: " + {"no_number": "the answer holds no figure to compare", "no_route": "no certified route exists for this question",
                                                     "route_failed": "the verification route failed", "not_cleared": "the verification route is not cleared for use"}.get(v.get("reason"), W(v.get("reason"))) + "."
    if c == "sql_diff":
        if v.get("kind") == "none":
            return f"The SQL matches the certified route: {W(v.get('found_measure') or 'the measure')} from {v.get('found_source') or ', '.join(v.get('tables') or []) or 'the certified table'}."
        if v.get("kind") == "agent":
            return f"The question was answered by {v.get('found')}; the certified route sends it to {v.get('expected')}."
        return f"The SQL used {W(v.get('kind'))} {v.get('found')}; the certified route uses {v.get('expected')}."
    if c == "sql_unavailable":
        return {"no_sql": "The trace holds no SQL for this turn.", "no_definition": "No certified route exists to compare the SQL with.", "unparsed": "The SQL could not be read."}.get(v.get("reason"), "No SQL to read.")
    if c == "context_cause":
        return f"Cause: {W(v.get('sub_cause'))}" + (f" at {v['asset']}" if v.get("asset") else "") + f", shown by the experiment \"{W(EXPERIMENT.get(v.get('experiment'), (v.get('experiment'),))[0]).lower()}\"."
    if c == "no_context_cause":
        return f"{v.get('experiments', 0)} experiments found no cause in the context."
    if c == "source_unhealthy":
        what = {"freshness": f"is stale: last loaded {num(v.get('age_hours'))} hours before the answer", "quality": "failed a quality check",
                "changed_just_before": f"changed {num(v.get('age_hours'))} hours before the answer"}.get(v.get("check"), W(v.get("check")))
        return f"{v.get('asset')} {what}."
    if c == "source_healthy":
        return f"Sources healthy at the time of the answer: {', '.join(v.get('assets') or [])}."
    if c == "dual_definition":
        return f"{W(v.get('metric')).capitalize()} has {v.get('definitions')} certified definitions."
    if c == "identity_differs":
        return f"The failure does not repeat under the service identity {v.get('identity')}: the person's own access or context matters."
    if c == "experiment":
        return trial(v)
    if c == "failure_region":
        kinds = ", ".join(W(k) for k in v.get("failing_kinds") or [])
        return f"{v.get('failed', 0)} of {v.get('tested', 0)} related questions fail the same way" + (f" (across {kinds})" if kinds else "") + f", in {v.get('rounds', 1)} round(s)."
    if c == "impact":
        used = [w for w, k in (("shared", "shared"), ("scheduled", "scheduled"), ("saved as an artifact", "artifact"), ("sent as a notification", "notified")) if v.get(k)]
        return f"Impact tier {v.get('tier', 0)}: {v.get('follow_ups', 0)} follow-up question(s), {v.get('similar_turns', 0)} similar question(s) asked" + (", answer " + " and ".join(used) if used else "") + "."
    if c == "rating_split":
        return f"{v.get('ratings', 0)} ratings split between teams" + (" along team lines." if v.get("follows_team_lines") else ", not along team lines.")
    if c == "stated_expectation":
        return f"The person expected a {W(v.get('direction'))} figure" + (f", about {num(v['expected_value'])}." if v.get("expected_value") is not None else ".")
    if c == "no_expectation":
        return "The person did not say what they expected."
    if c == "deep_dive":
        return f"Hypothesis {v.get('rank')}: {W(v.get('hypothesis'))}. Tested by {W(v.get('probe'))}: {W(v.get('outcome'))}."
    if c == "skipped":
        return f"Did not run: {W(v.get('reason'))}."
    return W(c)


def trial(v: dict) -> str:
    name, out = v.get("name"), v.get("outcome")
    runs, passed = v.get("runs"), v.get("passed")
    votes = f" ({passed} of {runs} runs gave the right figure)" if runs else ""
    if name == "baseline":
        return ("The failure repeats under the service identity" if out == "supports" else "The failure does not repeat under the service identity") + votes + "."
    if name == "access_removed":
        return {"supports": f"Without {v.get('subject')} the answer comes right, twice{votes}: that is where it goes wrong.",
                "refutes": f"Without {v.get('subject')} the answer is still wrong{votes}: not the cause.",
                "inconclusive": f"Without {v.get('subject')} the answer came right once and did not repeat{votes}: not counted."}.get(out, "")
    if name in ("window_match", "metric_match"):
        what = "period" if name == "window_match" else "metric"
        return (f"The wrong figure {num(v.get('compared_with'))} equals the right figure for another {what} ({v.get('subject')}: {num(v.get('value'))})." if out == "supports"
                else f"Not the figure for {v.get('subject')} ({num(v.get('value'))} against {num(v.get('compared_with'))}).")
    if name == "sql_forensics":
        return f"The statement departs from the certified route at {v.get('subject')}." if out == "supports" else "The statement follows the certified route."
    if name == "source_health":
        return f"{v.get('subject')} was not healthy when the answer was given." if out == "supports" else "Every cited table was healthy when the answer was given."
    if name == "ontology_lookup":
        return f"The ontology {'holds no' if v.get('points_to') == 'missing_knowledge' else 'holds a'} definition for {W(v.get('subject'))}."
    if name == "status":
        return f"The turn failed outright: {W(v.get('points_to'))}."
    if name == "ambiguity":
        return f"'{W(v.get('subject'))}' has more than one meaning and no clarifying question was asked."
    return W(name)


def build(store, cfg, case: dict, findings: list[dict], verdicts: list[dict]) -> dict:
    by = defaultdict(list)
    for f in findings:
        by[f["claim"]].append(f)
    last = lambda claim: (by[claim][-1]["value"] or {}) if by.get(claim) else None  # noqa: E731
    verdict = next((v for v in reversed(verdicts) if not v.get("superseded")), verdicts[-1] if verdicts else None)
    support = (verdict or {}).get("support") or {}
    backs = {s.split(".")[0] for s in support.get("for") or []}
    weighs = {s.split(".")[0] for s in support.get("against") or []}

    statements = [{"agent": f["agent"], "claim": f["claim"], "sentence": describe(f), "confidence": f["confidence"], "cost": f["cost"],
                   "stance": "for" if f["claim"] in backs else "against" if f["claim"] in weighs else "context"}
                  for f in findings if f["claim"] not in ("experiment", "skipped")]

    check = last("answer_incorrect") or last("answer_correct")
    recompute = None
    if check:
        recompute = {"verified": check.get("verified_value"), "answered": check.get("answer_value"), "difference": check.get("difference"),
                     "tolerance": check.get("tolerance"), "route": check.get("route"), "agrees": bool(by.get("answer_correct")) and not by.get("answer_incorrect")}

    sql, d = None, last("sql_diff")
    if d:
        rows = []
        for key, label in DIMENSIONS:
            exp, got = d.get(f"expected_{key}"), d.get(f"found_{key}")
            if not exp and not got:
                continue
            match = None if not exp or not got else (str(exp).lower() == str(got).lower() if d.get("kind") == "agent" else key != d.get("kind")) and got != "missing"
            rows.append({"dimension": key, "label": label, "expected": exp or "", "found": got or "", "match": match})
        sql = {"kind": d.get("kind"), "rows": rows, "tables": d.get("tables") or [], "joins": d.get("joins"), "aggregates": d.get("aggregates") or [], "filters": d.get("filters")}

    experiments = [{**(f["value"] or {}), "label": EXPERIMENT.get(f["value"].get("name"), (W(f["value"].get("name")), ""))[0],
                    "asks": EXPERIMENT.get(f["value"].get("name"), ("", ""))[1], "sentence": trial(f["value"] or {})} for f in by.get("experiment", [])]
    experiments += [{"name": "deep_dive", "label": "Model-proposed hypothesis", "asks": f"Is it {W(v.get('hypothesis'))}? Tested on the platform by {W(v.get('probe'))}.",
                     "outcome": v.get("outcome"), "points_to": v.get("hypothesis"), "sentence": describe(f)} for f in by.get("deep_dive", []) for v in [f["value"] or {}]]

    # A case that reopened was investigated more than once. The dossier shows the investigation behind the current findings.
    since = min((f["created_at"] for f in findings if f.get("created_at")), default="")
    runs = [r for r in store.select("reruns", {"case_id": case["case_id"]}, order="created_at asc") if r["created_at"] >= since]
    variants: dict = {}
    for r in runs:
        if r["purpose"] != "hunt":
            continue
        v = variants.setdefault(r["question"], {"kind": r["variant_kind"], "runs": 0, "failed": 0, "answer": None, "expected": r["expected_value"]})
        v["runs"] += 1
        v["failed"] += r["judge"] == "fail"
        if r["answer_value"] is not None:
            v["answer"] = r["answer_value"]
    kinds: dict = defaultdict(lambda: {"tested": 0, "failed": 0})
    for v in variants.values():
        kinds[v["kind"]]["tested"] += 1
        kinds[v["kind"]]["failed"] += v["failed"] * 2 > v["runs"]
    region = last("failure_region")
    reach = None
    if region or variants:
        shown = sorted(variants.items(), key=lambda kv: (-(kv[1]["failed"] * 2 > kv[1]["runs"]), kv[1]["kind"]))[:36]
        reach = {"tested": (region or {}).get("tested", len(variants)), "failed": (region or {}).get("failed", sum(1 for v in variants.values() if v["failed"] * 2 > v["runs"])),
                 "rounds": (region or {}).get("rounds"), "assets": (region or {}).get("assets") or [],
                 "by_kind": [{"kind": k, **n} for k, n in sorted(kinds.items())],
                 # A reworded variant can carry words from the person's question, so it is shown redacted like any other text.
                 "variants": [{"question": privacy.redact(q), "kind": v["kind"], "runs": v["runs"], "failed": v["failed"], "fails": v["failed"] * 2 > v["runs"],
                               "answer": v["answer"], "expected": v["expected"]} for q, v in shown]}

    sources = [{"asset": f["value"].get("asset"), "healthy": False, "check": f["value"].get("check"), "age_hours": f["value"].get("age_hours")} for f in by.get("source_unhealthy", [])]
    sources += [{"asset": a, "healthy": True, "check": None, "age_hours": None} for f in by.get("source_healthy", []) for a in f["value"].get("assets") or []]

    beliefs = store.select("beliefs", {"case_id": case["case_id"]}, order="step asc")
    final = (beliefs[-1]["posterior"] if beliefs else {}) or {}
    ranked = sorted(final.items(), key=lambda kv: -kv[1])
    decision = None
    if verdict:
        decision = {"verdict": verdict["verdict"], "sub_cause": verdict["sub_cause"], "rule": verdict["rule"], "rules_version": verdict["rules_version"],
                    "confidence": verdict["confidence"], "for": support.get("for") or [], "against": support.get("against") or [],
                    "precedents": len(verdict.get("precedents") or []), "reviewer": verdict.get("reviewer"), "review_outcome": verdict.get("review_outcome"),
                    "review_reason": verdict.get("review_reason"), "reviewed_at": verdict.get("reviewed_at"), "decided_at": verdict["created_at"],
                    "earlier": [{"verdict": v["verdict"], "sub_cause": v["sub_cause"], "rule": v["rule"], "at": v["created_at"], "review_outcome": v.get("review_outcome")}
                                for v in verdicts if v is not verdict],
                    "belief": [{"hypothesis": h, "p": round(p, 4)} for h, p in ranked[:6]],
                    "ruled_out": [h for h, p in ranked if p < 0.02][:8], "steps": len(beliefs)}

    debate = [{k: x[k] for k in ("sender", "recipient", "outcome")} | {"asks": crossexam.objection({"point": x["point"], **x["values"]}),
               "answers": crossexam.answer({**x["values"], "outcome": x["outcome"], "because": x["because"]})} for x in crossexam.examine(findings)]
    gaps = [f"{x['sender'].capitalize()}'s question to the {x['recipient']} stayed open: {x['asks']}" for x in debate if x["outcome"] == "open"]
    skipped = {f["agent"]: (f["value"] or {}).get("reason") for f in by.get("skipped", [])}
    for agent, why in skipped.items():
        gaps.append(f"{agent.capitalize()} did not run ({W(why)}).")
    if by.get("answer_unverifiable"):
        gaps.append(describe(by["answer_unverifiable"][-1]))
    if by.get("sql_unavailable"):
        gaps.append(describe(by["sql_unavailable"][-1]))
    if not runs:
        gaps.append("No question was asked again: reruns were off or not needed, so reach is not measured.")
    if by.get("identity_differs"):
        gaps.append("Reruns use a service identity, and here the failure did not repeat under it: the access experiments could not be read.")
    if verdict and not verdict.get("reviewer"):
        gaps.append("No person has reviewed this verdict.")

    return {"statements": statements, "recompute": recompute, "sql": sql, "experiments": experiments, "reach": reach, "sources": sources,
            "impact": last("impact"), "expectation": last("stated_expectation"), "split": last("rating_split"), "decision": decision, "gaps": gaps, "debate": debate,
            "cost": {"findings": round(sum(f["cost"] or 0 for f in findings), 3), "reruns": len(runs), "rerun_cost": round(sum(r["cost"] or 0 for r in runs), 3)}}
