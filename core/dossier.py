"""The evidence dossier: everything that backs one verdict, arranged for the person who has to trust it.

Nothing here is new evidence. It is read from what the agents wrote (typed findings), what was rerun, the
verdict and how belief moved, and put in the order a reviewer asks questions: was the answer wrong, what did
the SQL do, what was tried and what did each trial show, how far does it reach, who relied on it, what
decided the verdict, and what is missing. Sentences are built from typed values only; no model writes them.
"""
from __future__ import annotations

from collections import defaultdict

from agents.friday import crossexam
from core import approvals, controls, privacy, replay, truth
from core.config import effective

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
    "clause_repair": ("Repair one clause", "Does changing one part of the query give the certified figure?"),
    "value_as_of": ("The table as it stood", "Does the figure come out the same on the table as it was at the time?"),
    "rate_comparison": ("Compare two rates", "Is the answer right more often with one table or agent taken away?"),
}
DIMENSIONS = [("source", "Source table"), ("measure", "Measure"), ("window", "Time window"), ("segment", "Segment filter"), ("agent", "Genie agent")]


SQL_KIND = {"aggregate": "The SQL calculates the figure in another way than the certified route", "extra_filter": "The SQL filters out rows the certified route keeps",
            "missing_filter": "The SQL leaves out a filter of the certified route", "segment": "The SQL covers another segment than the certified route",
            "fan_out": "The SQL joins tables in a way that counts rows more than once", "grain": "The SQL groups the rows differently from the certified route",
            "partial_rows": "The SQL reads only part of the rows"}
OBSERVED = {"filter": "The SQL filters differently from the certified route.", "join": "The SQL joins differently from the certified route.",
            "aggregate": "The SQL calculates differently from the certified route.", "rows": "The SQL reads only part of the rows.",
            "unit": "The unit or scale of the answer is off.", "unclear_sql": "Part of the SQL could not be read."}
IDENTITY = {"sum_of_parts": "the parts add up to the whole", "numerator_over_denominator": "numerator over denominator", "roll_forward": "opening balance plus movements",
            "sub_periods": "the shorter periods add up"}


# What a code is called on every screen (GET /api/meta).
VERDICT = {"ai_wrong": "The answer was wrong", "data_wrong": "The data was wrong", "belief_wrong": "The answer was right", "org_disagrees": "The definition is contested", "unresolved": "Not settled"}
CAUSE = {"wrong_source": "Read from the wrong table", "wrong_metric_definition": "Used another measure", "wrong_time_window": "Covered another period", "wrong_agent": "Answered by the wrong agent",
         "missing_knowledge": "No definition was written down", "should_have_asked": "Should have asked which figure was meant", "access_gap": "Refused access to the data", "tool_error": "A tool failed",
         "wrong_join_grain": "Counted rows more than once", "wrong_filter": "Used other filters", "wrong_aggregation": "Calculated in another way", "presentation_error": "Wrong unit or scale",
         "lost_context": "Lost what was set earlier", "no_fault": "Nobody was at fault", "unmodelled": "A cause on no list"}
FIX_TYPE = {"ontology_page": "Definition page", "agent_instruction": "Agent instruction", "clarification_rule": "Rule to ask first", "access_request": "Access request", "data_incident": "Data incident",
            "reply": "Reply", "decision_brief": "Decision brief", "follow_up": "Question to the person", "explanation": "Explanation", "recall_notice": "Recall notice"}
SQL_PART = {"source": "Table", "measure": "Measure", "aggregate": "Calculation", "window": "Period", "filter": "Filters", "join": "Joins", "grain": "Grouping", "rows": "Rows read", "agent": "Agent"}
RELATION = {"other": "another one", "missing": "missing", "extra": "one too many", "negated": "turned around", "shifted": "moved in time", "wider": "too wide", "narrower": "too narrow", "off_by_one_day": "one day off",
            "unbounded": "without an end", "fan_out": "repeats rows", "fan_out_possible": "may repeat rows"}
GAP_PART = {**{k: SQL_PART[k] for k in ("window", "filter", "measure", "aggregate", "join", "source")}, "unexplained": "Not explained"}


def called(cause: str | None) -> str:
    """The name of a cause or verdict, with or without the verdict in front of it."""
    name = str(cause or "").split(":")[-1]
    return CAUSE.get(name) or VERDICT.get(name) or W(name).capitalize()


def num(v, beside=None) -> str:
    """A figure as every other text shows it (core/truth.py), so that the case page and the reply agree."""
    if v is None:
        return "a figure that is not on record"
    return truth.num(float(v), beside)


# What a sentence cannot be said without. An older or half-filled finding is named as one instead of read out with holes in it.
NEEDS = {"stated_expectation": ["direction"], "answer_unverifiable": ["reason"], "context_cause": ["sub_cause"], "no_context_cause": ["experiments"], "intermittent": ["passes", "runs"], "experiment": ["name", "subject"],
         "source_unhealthy": ["asset"], "source_healthy": ["assets"], "source_changed": ["asset"], "source_unknown": ["asset"], "dual_definition": ["metric", "definitions"], "definition_match": ["definition"],
         "visibility_scoped": ["asset"], "minimal_repair": ["clause"], "no_single_repair": ["tried"], "gap_part": ["part"], "failure_region": ["tested", "failed", "rounds"],
         "impact": ["tier", "follow_ups", "similar_turns"], "rating_split": ["ratings"], "deep_dive": ["hypothesis", "outcome", "rank"], "sql_diff": ["kind"], "fix_conflict": ["asset", "with_definition"], "skipped": ["reason"]}


def describe(f: dict) -> str:
    """One sentence for one finding, from its typed values."""
    v, c = f.get("value") or {}, f["claim"]
    if any(v.get(k) in (None, "", []) for k in NEEDS.get(c, ())) or (c == "sql_diff" and v.get("kind") != "none" and not (v.get("expected") or v.get("found"))):
        return f"{W(c).capitalize()}: a part of what was found is not on record."
    if c == "answer_incorrect":
        return f"Recomputed {num(v.get('verified_value'), v.get('answer_value'))} from the certified route; the answer said {num(v.get('answer_value'), v.get('verified_value'))}" + \
               (f", {float(v['difference']):.0%} apart (tolerance {float(v.get('tolerance') or 0):.0%})." if v.get("difference") is not None else ".")
    if c == "answer_correct":
        return f"Recomputed {num(v.get('verified_value'))} from the certified route; the answer said {num(v.get('answer_value'))}. They agree."
    if c == "answer_unverifiable":
        return "Could not recompute the answer: " + {"no_number": "the answer holds no figure to compare", "no_route": "no certified route exists for this question",
                                                     "route_failed": "the verification route failed", "not_cleared": "the verification route is not cleared for use",
                                                     "ambiguous_number": "the answer holds several figures and it is not clear which one answers the question",
                                                     "shape": "the answer is a list or a table, not one figure", "scale": "the unit or scale of the answer is not clear",
                                                     "period_mismatch": "the check covered a different period", "segment_mismatch": "the check covered a different segment"}.get(v.get("reason"), W(v.get("reason"))) + "."
    if c == "sql_diff":
        if v.get("kind") == "none":
            return f"The SQL matches the certified route: {W(v.get('found_measure') or 'the measure')} from {v.get('found_source') or ', '.join(v.get('tables') or []) or 'the certified table'}."
        if v.get("kind") == "agent":
            return f"The question was answered by {v.get('found') or 'an agent that is not on record'}; the certified route sends it to {v.get('expected') or 'another one'}."
        if v.get("kind") == "unclear":
            return "Part of the SQL could not be compared with the certified route, so nothing is concluded from it."
        if v.get("kind") in SQL_KIND:
            return f"{SQL_KIND[v['kind']]}."
        return f"The SQL used {W(v.get('kind'))} {v.get('found') or 'that could not be read'}; the certified route uses {v.get('expected') or 'another'}."
    if c == "sql_unavailable":
        return {"no_sql": "The trace holds no SQL for this turn.", "no_definition": "No certified route exists to compare the SQL with.", "unparsed": "The SQL could not be read.",
                "unknown_syntax": "The SQL uses syntax that could not be read, so it was not compared.", "bound_parameter": "The SQL holds a parameter whose value is not in the trace.",
                "dynamic_table": "The SQL picks its table while it runs, so the table is not known.", "not_a_query": "The statement is not a query.", "too_large": "The SQL is too long to be read."}.get(v.get("reason"), "No SQL to read.")
    if c == "context_cause":
        return f"Cause: {W(v.get('sub_cause'))}" + (f" at {v['asset']}" if v.get("asset") else "") + f", shown by the experiment \"{W(EXPERIMENT.get(v.get('experiment'), (v.get('experiment'),))[0]).lower()}\"."
    if c == "no_context_cause":
        return f"{v.get('experiments', 0)} experiments found no cause in the context." + (f" {OBSERVED[v['observation']]}" if v.get("observation") in OBSERVED else "")
    if c == "intermittent":
        return f"The answer varies from run to run: right in {v.get('passes', 0)} of {v.get('runs', 0)} runs" + \
               (f", between {num(v['low'])} and {num(v['high'])}." if v.get("low") is not None and v.get("high") is not None else ".")
    if c == "source_unhealthy":
        hours = f"{truth.hours(v['age_hours'])} hours" if v.get("age_hours") is not None else None
        what = {"freshness": f"is stale: last loaded {hours} before the answer" if hours else "had not been updated when the answer was given", "quality": "failed a quality check",
                "changed_just_before": f"changed {hours or 'shortly'} before the answer",
                "schema_change": "had its columns changed before the answer", "partial_load": "was only partly loaded", "null_spike": "holds far more empty values than usual",
                "duplicate_keys": "holds the same key more than once"}.get(v.get("check"), W(v.get("check")) or "was not sound")
        moved = {"yes": " That changed the figure.", "no": " That did not change the figure."}.get(v.get("material"), "")
        return f"{v.get('asset')} {what}." + moved
    if c == "source_healthy":
        return f"Sources healthy at the time of the answer: {', '.join(v.get('assets') or [])}."
    if c == "source_changed":
        return f"{v.get('asset')} was changed ({W(v.get('operation') or 'unknown')})" + (f" {truth.hours(v['hours_before'])} hours before the answer." if v.get("hours_before") is not None else " before the answer.")
    if c == "source_unknown":
        return f"The state of {v.get('asset')} is not known: " + {"no_history": "it keeps no history", "no_access": "Arbiter may not read its history", "not_a_table": "it is not a table",
                                                                  "unreachable": "it did not answer"}.get(v.get("reason"), "no reason given") + "."
    if c == "dual_definition":
        return f"{W(v.get('metric')).capitalize()} has {v.get('definitions')} certified definitions."
    if c == "unit_or_scale_mismatch":
        return f"The figure is right and its unit or scale is {'not stated' if v.get('stated') == 'missing' else 'wrong'}" + (f": off by a factor of {num(v['factor'])}." if v.get("factor") is not None else ".")
    if c == "reconciles":
        return f"The figure agrees with its own parts ({IDENTITY.get(v.get('identity'), 'the declared check')})."
    if c == "does_not_reconcile":
        side = {"answer": "The answer does", "verified": "The certified figure does"}.get(v.get("side"), "One of the two figures does")
        return f"{side} not agree with its own parts ({IDENTITY.get(v.get('identity'), 'the declared check')})."
    if c == "definition_match":
        return f"Under the {'default ' if v.get('is_default') else ''}definition {v.get('definition')} the figure is {num(v.get('value'))}: the answer {'matches' if v.get('matches') else 'does not match'} it."
    if c == "check_conflict":
        return {"sql_matches_route": "The SQL follows the certified route, yet the check gives another figure.", "second_route": "Two independent checks give different figures.",
                "reconciliation": "The certified figure does not agree with its own parts."}.get(v.get("between"), "Two checks disagree.") + " A person should settle which is right."
    if c == "resolved_request":
        return f"Read with {max(0, (v.get('turns_used') or 1) - 1)} earlier question(s)" + (f": {W(v['metric'])}" if v.get("metric") else "") + \
               (f", from {v['window_start']} to {v['window_end']}." if v.get("window_start") and v.get("window_end") else ".")
    if c == "context_lost":
        return f"Genie One dropped the {W(v.get('slot') or 'setting')} the person had set earlier."
    if c == "context_overcarried":
        return f"Genie One kept the earlier {W(v.get('slot') or 'setting')} after the person had changed it."
    if c == "ambiguous_slot":
        return f"The question leaves the {W(v.get('slot') or 'request')} open: {v.get('candidates') or 'several'} readings fit."
    if c == "visibility_full":
        return "No policy limits what a person sees in the cited tables."
    if c == "visibility_scoped":
        return f"A policy on {v.get('asset')} can limit what a person sees ({W(v.get('mechanism') or 'mechanism not known')}). Whether it limited this person is not known."
    if c == "visibility_unknown":
        return "Whether a policy limits what a person sees in the cited tables is not known."
    if c == "minimal_repair":
        return (f"Changing only the {W(v.get('clause'))} gives {num(v.get('value'), v.get('target'))}, " + ("the certified figure" if v.get("matches") else f"not the certified {num(v.get('target'), v.get('value'))}")
                + (f". {v['alternatives']} different changes fit, so this names no cause." if (v.get("alternatives") or 0) > 1 else "."))
    if c == "no_single_repair":
        return f"No single change to the query gives the certified figure ({v.get('tried', 0)} tried)."
    if c == "gap_part":
        return (f"{float(v.get('share') or 0):.0%} of the gap is not explained." if v.get("part") == "unexplained" else f"The {W(v.get('part'))} explains {float(v.get('share') or 0):.0%} of the gap.")
    if c == "sceptic_test":
        return {"survived": "The explanation held up against a test meant to break it", "broke": "A test broke the explanation",
                "could_not_test": "The explanation could not be put to a test"}.get(v.get("outcome"), "The explanation was tested") + f" ({W(v.get('test') or 'no test')})."
    if c == "sql_part":
        what, how = W(v.get("part") or "part"), {"same": "is the same as in the certified route", "different": "differs from the certified route"}.get(v.get("outcome"), "could not be compared with the certified route")
        return f"The {what} of the SQL {how}" + (f" ({W(v['relation'])})." if v.get("relation") not in (None, "none") else ".")
    if c == "fix_conflict":
        return f"A fix here would contradict the definition {v.get('with_definition')} of {v.get('asset')}."
    if c == "blast_radius":
        n, risk = v.get("questions") or 0, v.get("at_risk") or 0
        return f"The fix touches {n} known question{'' if n == 1 else 's'}. " + (f"{risk} of them {'was' if risk == 1 else 'were'} not reported wrong and could change; the benchmark would notice {v.get('covered') or 0} of those." if risk else "It takes nothing away from a question that is right today.")
    if c == "could_not_check":
        return f"Could not check the {W(v.get('what') or 'source')}: " + {"unreachable": "it did not answer", "no_access": "Arbiter may not read it", "not_configured": "it is not set up",
                                                                          "malformed": "its reply could not be read"}.get(v.get("reason"), "no reason given") + "."
    if c == "identity_differs":
        return f"The failure does not repeat under {'the service identity ' + v['identity'] if v.get('identity') else 'a service identity'}: the person's own access or context matters."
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
        return "Nothing to check here." if v.get("reason") == "not_applicable" else f"Did not run: {W(v.get('reason'))}."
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
                "inconclusive": f"Without {v.get('subject')} the answer came right once and did not repeat{votes}: not counted."}.get(out, f"{v.get('subject')} was taken away{votes}.")
    if name in ("window_match", "metric_match"):
        what = "period" if name == "window_match" else "metric"
        return (f"The wrong figure {num(v.get('compared_with'), v.get('value'))} equals the right figure for another {what} ({v.get('subject')}: {num(v.get('value'), v.get('compared_with'))})." if out == "supports"
                else f"Not the figure for {v.get('subject')} ({num(v.get('value'), v.get('compared_with'))} against {num(v.get('compared_with'), v.get('value'))}).")
    if name == "sql_forensics":
        return f"The statement departs from the certified route at {v.get('subject')}." if out == "supports" else "The statement follows the certified route."
    if name == "source_health":
        return f"{v.get('subject')} was not healthy when the answer was given." if out == "supports" else "Every cited table was healthy when the answer was given."
    if name == "ontology_lookup":
        return f"The ontology {'holds no' if v.get('points_to') == 'missing_knowledge' else 'holds a'} definition for {W(v.get('subject'))}."
    if name == "status":
        return f"The turn failed outright: {W(v.get('points_to'))}."
    if name == "clause_repair":
        return f"Changing only the {W(v.get('subject'))} gives {num(v.get('value'), v.get('compared_with'))} against {num(v.get('compared_with'), v.get('value'))}" + (": that explains the gap." if out == "supports" else ".")
    if name == "value_as_of":
        return f"On {v.get('subject')} as it stood at the time the figure is {num(v.get('value'), v.get('compared_with'))}, against {num(v.get('compared_with'), v.get('value'))}."
    if name == "rate_comparison":
        return f"Without {v.get('subject')}, {passed or 0} of {runs or 0} runs are right" + {"supports": ": more often than with it.", "refutes": ": no more often than with it."}.get(out, ": too close to call.")
    if name == "ambiguity":
        return f"'{W(v.get('subject'))}' has more than one meaning and no clarifying question was asked."
    return W(name or "an experiment")


def every_cause(verdict: dict | None, fixes: list[dict]) -> list[dict]:
    """Each cause the verdict carries, the headline first, with the fix drafted for it or a word that there is none."""
    if not verdict:
        return []
    head = verdict["verdict"] + (f":{verdict['sub_cause']}" if verdict.get("sub_cause") else "")
    rows = [{"cause": head, "asset": None, "confidence": verdict["confidence"], "basis": verdict.get("basis")}]
    for c in verdict.get("contributing") or []:
        same = next((r for r in rows if r["cause"].split(":")[-1] == str(c.get("cause")).split(":")[-1]), None)
        if same:            # the list may name the headline again: it adds the table, not another cause
            same["asset"] = same["asset"] or c.get("asset")
        elif c.get("cause"):
            rows.append({k: c.get(k) for k in ("cause", "asset", "confidence", "basis")})
    out = []
    for i, r in enumerate(rows):
        name = r["cause"].split(":")[-1]
        mine = [f for f in fixes if f["type"] not in truth.TELLING or f["type"] == "explanation"]
        fix = next((f for f in reversed(mine) if str(f.get("cause") or "").split(":")[-1] == name), None) or (next((f for f in reversed(mine) if not f.get("cause")), None) if i == 0 else None)
        said = called(r["cause"]) + (f" ({r['asset']})" if r["asset"] else "") + ". "
        said += f"{FIX_TYPE[fix['type']]}: {W(fix['state'])}." if fix else "Nothing to send for this." if name == "unresolved" else "No explanation is drafted yet." if name == "belief_wrong" else "No fix is drafted for it."
        out.append({**r, "headline": i == 0, "fix_id": fix and fix["fix_id"], "fix_state": fix and fix["state"], "sentence": said})
    return out


def sql_parts(rows: list[dict]) -> list[dict]:
    """Every part of the SQL that was compared, the ones that could not be read included: not read is not the same."""
    out = []
    for v in rows:
        dates = lambda side: " to ".join(filter(None, (v.get(side + "_start"), v.get(side + "_end")))) or None      # noqa: E731
        want, got, name, how = v.get("expected") or dates("expected"), v.get("found") or dates("found"), SQL_PART.get(v.get("part"), W(v.get("part")).capitalize() or "Part"), v.get("outcome")
        rel = v.get("relation") if v.get("relation") not in (None, "none") else None
        said = {"same": f"{name}: the same as in the certified route.", "different": f"{name}: " + (f"{got} instead of {want}" if got and want else "different from the certified route") + (f" ({RELATION.get(rel, W(rel))})." if rel else ".")}
        out.append({"part": v.get("part"), "label": name, "outcome": how if how in said else "cannot_tell", "relation": rel, "expected": want, "found": got,
                    "sentence": said.get(how, f"{name}: not read. Nothing is concluded from it" + (f" ({RELATION.get(rel, W(rel))})." if rel else "."))})
    order = {"different": 0, "cannot_tell": 1, "same": 2}
    return sorted(out, key=lambda r: order[r["outcome"]])


def gap(check: dict | None, parts: list[dict]) -> dict | None:
    """How the distance between the answer and the certified figure divides over the parts of the query."""
    if not check or not parts or check.get("answer_value") is None or check.get("verified_value") is None:
        return None
    whole, rows, left = check["answer_value"] - check["verified_value"], [], None
    for v in parts:
        value = v.get("value") if v.get("value") is not None else whole * v["share"] if v.get("share") is not None else None
        if v.get("part") == "unexplained":
            left = value
            continue
        name = GAP_PART.get(v.get("part"), W(v.get("part")).capitalize())
        rows.append({"part": v.get("part"), "label": name, "share": v.get("share"), "value": value,
                     "sentence": f"{name}: " + (f"{num(value)} of the difference" if value is not None else "part of the difference") + (f" ({v['share']:.0%})." if v.get("share") is not None else ".")})
    if left is None and all(r["value"] is not None for r in rows):
        left = whole - sum(r["value"] for r in rows)
    return {"answer": check["answer_value"], "verified": check["verified_value"], "difference": whole, "parts": rows, "unexplained": left}


def visibility(by: dict) -> dict:
    """What a text may say about the certified figure, given who may see the tables."""
    f = {"findings": [x for rows in by.values() for x in rows]}
    if truth.sees_all(f):
        return {"state": "full", "sentence": "No policy limits who sees this figure, so a reply may give it."}
    scoped = by.get("visibility_scoped")
    return {"state": "scoped" if scoped else "unknown",
            "sentence": (describe(scoped[-1]) if scoped else "Whether a policy limits who sees this figure was not established.") + " A reply leaves the certified figure out."}


ENDED = ("rejected", "reverted", "failed")


def what_next(cfg, case: dict, verdict: dict | None, fixes: list[dict], stopped: bool = False) -> dict:
    """What happens now, who has to act, and where. From the state of the case and its fixes alone."""
    since = case.get("reopened_at") or ""
    now = [f for f in fixes if f["type"] == "recall_notice" or (f["created_at"] or "") >= since]
    of = lambda *states: [f for f in now if f["state"] in states]      # noqa: E731
    name = lambda f: FIX_TYPE.get(f["type"], W(f["type"])).lower()      # noqa: E731
    causes = [f for f in now if f["type"] not in truth.TELLING and f["state"] != "rejected"]
    state, waiting = case["state"], of("awaiting_approval")

    def say(sentence, who, to=None):
        return {"sentence": sentence, "who": who, "to": to}
    if state in ("open", "enrich", "investigate", "verdict"):
        n = say("Arbiter is looking into it again: what was sent before did not hold." if case.get("reopened") else "Arbiter is looking into it. Nobody has to do anything yet.", "arbiter")
    elif state == "review":
        asked = [f for f in waiting if f["type"] == "follow_up"]
        n = say("A reviewer reads the evidence and confirms the verdict or gives another one." + (" One question to the person waits for approval first." if asked else ""), "reviewer")
    elif of("check_at_target"):
        n = say("A send ended without an answer. Somebody has to look whether it arrived, and say so.", "approver", "/desk/" + of("check_at_target")[0]["fix_id"])
    elif waiting:
        n = say(f"The {name(waiting[0])} waits for a decision" + (f", and {len(waiting) - 1} more" if len(waiting) > 1 else "") + ".", "approver", "/desk/" + waiting[0]["fix_id"])
    elif of("failed"):
        n = say(f"The {name(of('failed')[0])} could not be sent. Somebody has to try again or take it by hand.", "approver", "/desk/" + of("failed")[0]["fix_id"])
    elif of("approved"):
        why = "everything is stopped" if stopped else "sending is switched off" if not cfg.flag("outbound") else None
        n = say(f"The {name(of('approved')[0])} is approved and has not left" + (f", because {why}. An admin can change that." if why else ". It is being sent."), "admin" if why else "arbiter")
    elif state in ("act", "prove"):
        n = say("Arbiter is drafting and testing what to send.", "arbiter")
    elif of("watching"):
        until = max((f["watch_until"] or "" for f in of("watching")), default="")[:10]
        n = say("The fix has been sent. Arbiter watches whether the question goes right" + (f" until {until}." if until else "."), "arbiter")
    else:
        n = say("Nothing more is planned. The case opens again if the same question goes wrong.", None)
    done = [("Looked into", state not in ("open", "enrich", "investigate")), ("Verdict", bool(verdict))]
    if verdict and (verdict.get("reviewer") or state == "review"):
        done.append(("Read by a person", bool(verdict.get("reviewer")) and state != "review"))
    if causes:
        done += [("Fix approved", all(f["state"] in ("approved", "handed_off", "watching", "confirmed", "check_at_target", "failed") for f in causes)), ("Fix sent", all(f["state"] in truth.SENT for f in causes))]
    told = [f for f in now if f["type"] in ("reply", "explanation") and f["state"] != "rejected"]
    if told:
        done.append(("Person told", any(f["state"] in truth.SENT for f in told)))
    done.append(("Closed", state in ("close", "learn")))
    return {**n, "steps": [{"sentence": s, "done": d} for s, d in done]}


def told(store, fixes: list[dict], most: int = 10) -> dict[str, list[dict]]:
    """For each text to a person that has not left yet: its sentences, each with whether it is true now."""
    rows = [f for f in fixes if f["type"] in truth.TELLING and f["state"] in approvals.UNSENT][:most]
    return {f["fix_id"]: truth.report(f["draft"], truth.facts(store, f)) for f in rows}


def unmet(rows: list[dict]) -> list[str]:
    return [r["sentence"] for r in rows if r["true"] is False]


def build(store, cfg, case: dict, findings: list[dict], verdicts: list[dict], fixes: list[dict] | None = None) -> dict:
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
    # An agent that has no work yet, or none on this case, is not a gap in this case.
    skipped = {f["agent"]: (f["value"] or {}).get("reason") for f in by.get("skipped", []) if (f["value"] or {}).get("reason") not in ("not_built", "not_applicable")}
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

    from rules import engine, precedents
    fixes = store.select("fixes", {"case_id": case["case_id"]}, order="created_at asc") if fixes is None else fixes
    cfg = effective(cfg, store)
    change, why = None, None
    if verdict:
        change, why = replay.shortest(findings, verdict, engine.active_rules(store), precedents.for_case(store, case), cfg.threshold("review_confidence", 0.7))
        if change:
            change = {**{k: v for k, v in change.items() if k != "edits"}, "sentence": f"{change['sentence']}, the verdict would be: {called(change['sub_cause'] or change['verdict']).lower()}" + (", and a person would read it." if change["review"] else ".")}
    return {"causes": every_cause(verdict, fixes), "sql_parts": sql_parts([f["value"] or {} for f in by.get("sql_part", [])]), "gap": gap(check, [f["value"] or {} for f in by.get("gap_part", [])]),
            "visibility": visibility(by), "next": what_next(cfg, case, verdict, fixes, controls.stopped(store)), "would_change": change, "would_change_note": why,
            "statements": statements, "recompute": recompute, "sql": sql, "experiments": experiments, "reach": reach, "sources": sources,
            "impact": last("impact"), "expectation": last("stated_expectation"), "split": last("rating_split"), "decision": decision, "gaps": gaps, "debate": debate,
            "cost": {"findings": round(sum(f["cost"] or 0 for f in findings), 3), "reruns": len(runs), "rerun_cost": round(sum(r["cost"] or 0 for r in runs), 3)}}
