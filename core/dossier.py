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

SHORT = {k.lower(): k for k in ("ROI", "ROAS", "ARR", "MRR", "LTV", "CAC", "NPS", "FTE", "HMO", "PPO", "ICU", "ID", "SKU", "SLA", "CTR", "GMV", "EBITDA", "SQL")} | {"avg": "average", "pct": "percent", "qty": "quantity"}
W = lambda s: " ".join(SHORT.get(w, w) for w in str(s or "").replace("ai_wrong:", "").replace("_", " ").split(" "))  # noqa: E731
many = lambda n, one, more=None: f"{n} {one if n == 1 else more or one + 's'}"  # noqa: E731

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
FIX_STATE = {"drafted": "Draft", "proving": "Being tested", "awaiting_approval": "Waiting for a decision", "held": "Held", "approved": "Approved, not sent", "sending": "Being sent",
             "check_at_target": "Sent, no answer from the target", "rejected": "Refused", "handed_off": "Sent", "watching": "Sent, being watched", "confirmed": "Sent, watch ended", "reverted": "Rolled back", "failed": "Could not be sent"}
FIX_TYPE = {"ontology_page": "Definition page", "agent_instruction": "Agent instruction", "clarification_rule": "Rule to ask first", "access_request": "Access request", "data_incident": "Data incident",
            "reply": "Reply", "decision_brief": "Decision brief", "follow_up": "Question to the person", "explanation": "Explanation", "recall_notice": "Recall notice"}
SQL_PART = {"source": "Table", "measure": "Measure", "aggregate": "Calculation", "window": "Period", "filter": "Filters", "join": "Joins", "grain": "Grouping", "rows": "Rows read", "agent": "Agent"}
RELATION = {"other": "another one", "missing": "missing", "extra": "one too many", "negated": "turned around", "shifted": "moved in time", "wider": "too wide", "narrower": "too narrow", "off_by_one_day": "one day off",
            "unbounded": "without an end", "fan_out": "repeats rows", "fan_out_possible": "may repeat rows"}
GAP_PART = {**{k: SQL_PART[k] for k in ("window", "filter", "measure", "aggregate", "join", "source")}, "unexplained": "Not explained"}
KIND_PART = {"aggregate": "calculation", "window": "period", "segment": "segment", "extra_filter": "filters", "missing_filter": "filters", "fan_out": "joins", "grain": "grouping", "partial_rows": "rows it reads", "source": "table"}
PROBE = {"recompute": "working the figure out again", "compare_window": "comparing it with other periods", "compare_neighbor": "comparing it with related metrics", "lineage_freshness": "looking at the state of the tables",
         "definition_lookup": "looking the definition up", "rating_review": "reading how others rated it"}
TEST = {"clause_repair": "putting the blamed part of the query right", "second_route": "a second way to the figure", "value_as_of": "the table as it stood before the change", "repeat_baseline": "asking the question again",
        "definition": "the statement read against the definition"}
THING = {"model": "the model", "ontology": "the ontology", "history": "the history of the table", "lineage": "where the table comes from", "visibility": "who may see the table", "route": "the certified route", "quality": "the quality checks"}
# Why an agent did not run, and what one that found nothing to do had looked at.
IDLE = {"flag_off": "it is switched off", "budget": "the budget is spent", "quiet_hours": "it is outside the hours set for it", "stopped": "everything is stopped", "no_identity": "no test identity is set up", "suspended": "it is suspended",
        "settled": "what it could test had been tested already", "not_built": "it is not part of this release", "not_applicable": "there was no work for it"}
NO_WORK = {"diagnoser": "No figure was found wrong, so there was no cause to look for.", "hunter": "No figure was found wrong, so there was no pattern to look for.",
           "context_keeper": "Something changed between two questions, but the statement could not be read, so whether it was followed is not known.", "sceptic": "No cause was named for a wrong figure and no figure was found right, so there was nothing to put to a test.",
           "access_steward": "Neither the answer nor its statement names a table, so there was no access policy to look for.", "reconciler": "No second definition, no second route and no parts of the figure were found to compare it with.",
           "analyst": "No explanation was left that could still be tested.", "lineage": "No table behind the answer has a state that is on record.", "forensic": "The question failed before it gave an answer, so there was no statement to compare.",
           "repairer": "There is no wrong figure to put right."}
# An agent that found nothing to do because there was no answer at all says that, and not why it has nothing to do with one.
NO_ANSWER = {"sceptic": "The question failed before it gave an answer, so there was no figure to put to a test.", "reconciler": "The question failed before it gave an answer, so there was no figure to compare.",
             "repairer": "The question failed before it gave an answer, so there was no figure to put right."}


def spoken(payload: dict) -> dict:
    """The typed values of an exchange between two agents, with their codes in words: what goes into the sentences of crossexam."""
    p = dict(payload)
    return {**p, **({"cause": f'"{called(p["cause"])}"'} if p.get("cause") else {}), **({"kind": KIND_PART.get(p["kind"], W(p["kind"]))} if p.get("kind") else {})}


def reply(payload: dict, findings: list[dict]) -> str:
    """What an agent answers when it is questioned. An experiment that only hints at the cause is not said to have shown it."""
    hint = [f for f in findings if f["claim"] == "context_cause" and (f["value"] or {}).get("basis") in ("coincidence", "elimination")]
    if payload.get("because") == "an_experiment_showed_it" and hint:
        return "I stand by it. An experiment points to it as well. It is a hint and no proof."
    return crossexam.answer(spoken(payload))


def agent_name(name: str | None) -> str:
    return "FRIDAY" if name == "friday" else W(name).title()


def the(name: str | None, start: bool = False) -> str:
    """An agent in the middle of a sentence: "the Verifier", "the Lineage agent", and FRIDAY, which is a name."""
    said = agent_name(name) if name == "friday" else f"the {agent_name(name)}" + (" agent" if name in ("lineage", "forensic") else "")
    return said[:1].upper() + said[1:] if start else said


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
NEEDS = {"stated_expectation": ["direction"], "answer_unverifiable": ["reason"], "context_cause": ["sub_cause"], "no_context_cause": ["experiments"], "intermittent": ["passes", "runs"], "experiment": ["name"],
         "answer_incorrect": ["verified_value", "answer_value"], "answer_correct": ["verified_value", "answer_value"],
         "source_unhealthy": ["asset"], "source_healthy": ["assets"], "source_changed": ["asset"], "source_unknown": ["asset"], "dual_definition": ["metric", "definitions"], "certified_definition": ["definition"], "definition_match": ["definition"],
         "visibility_scoped": ["asset"], "minimal_repair": ["clause", "value", "target"], "no_single_repair": ["tried"], "gap_part": ["part"], "failure_region": ["tested", "failed", "rounds"],
         "impact": ["tier", "follow_ups", "similar_turns"], "rating_split": ["ratings"], "deep_dive": ["hypothesis", "outcome", "rank"], "sql_diff": ["kind"], "fix_conflict": ["asset", "with_definition"], "skipped": ["reason"]}


def ended_early(findings) -> bool:
    """Whether the question of this case failed before it gave an answer: the Diagnoser records that as a trial of its own."""
    return any(f["claim"] == "experiment" and (f["value"] or {}).get("name") == "status" for f in findings)


def told_share(share: float) -> str:
    """A share of the gap. Parts can work against each other, so one may be below nought and another above the whole."""
    return "less than 1% of the gap" if abs(share) < 0.005 else f"{share:.0%} of the gap" if share > 0 else f"{-share:.0%} of the gap, in the other direction"


ABOUT = {"stated_expectation": "what the person expected", "answer_unverifiable": "the check of the figure", "answer_incorrect": "the check of the figure", "answer_correct": "the check of the figure", "context_cause": "the cause",
         "no_context_cause": "the cause", "experiment": "a trial", "deep_dive": "a trial", "intermittent": "how steady the answer is", "source_unhealthy": "a table", "source_healthy": "the tables", "source_changed": "a table", "source_unknown": "a table",
         "dual_definition": "the definitions", "definition_match": "the definitions", "certified_definition": "the definitions", "fix_conflict": "the definitions", "visibility_scoped": "who may see the figure", "minimal_repair": "changes to the query", "no_single_repair": "changes to the query",
         "gap_part": "the gap", "failure_region": "related questions", "impact": "who relied on the answer", "rating_split": "the ratings", "sql_diff": "the SQL", "skipped": "an agent that did not run"}


def _all(names: list[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def describe(f: dict, among=()) -> str:
    """One sentence for one finding, from its typed values. `among`: what else was found in the case, where that decides what is true."""
    v, c = f.get("value") or {}, f["claim"]
    if any(v.get(k) in (None, "", []) for k in NEEDS.get(c, ())) or (c == "sql_diff" and v.get("kind") in ("source", "measure", "window", "agent") and not (v.get("expected") or v.get("found"))):
        return f"Part of a finding about {ABOUT.get(c, 'this case')} is not on record, so it is not read out."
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
        found, want = v.get("found"), v.get("expected")
        if v.get("kind") == "window":
            return ("The SQL sets no period" if found == "missing" else f"The SQL covers {'another period, which could not be named' if found in (None, '', 'other_value') else W(found)}") + f"; the certified route covers {W(want) if want else 'another one'}."
        verb, thing = ("reads", "table") if v.get("kind") == "source" else ("uses", "measure")
        return f"The SQL {verb} {f'another {thing}, which could not be named' if found in (None, '', 'other_value', 'missing') else f'the {thing} {found}'}; the certified route {verb} {want or 'another one'}."
    if c == "sql_unavailable":
        return {"no_sql": "The trace holds no SQL for this turn.", "no_definition": "No certified route exists to compare the SQL with.", "unparsed": "The SQL could not be read.",
                "unknown_syntax": "The SQL uses syntax that could not be read, so it was not compared.", "bound_parameter": "The SQL holds a parameter whose value is not in the trace.",
                "dynamic_table": "The SQL picks its table while it runs, so the table is not known.", "not_a_query": "The statement is not a query.", "too_large": "The SQL is too long to be read."}.get(v.get("reason"), "No SQL to read.")
    if c == "context_cause" and (v["sub_cause"], v.get("basis")) == ("presentation_error", "experiment"):       # no part of the query and no table is at fault
        return f"{called(v['sub_cause'])}. The answer gives the digits its query comes to, in another unit or scale: comparing the figures shows it."
    if c == "context_cause":
        how = {"coincidence": "Hinted at by", "elimination": "Left over after"}.get(v.get("basis"), "Shown by")
        return called(v.get("sub_cause")) + (f": {v['asset']}" if v.get("asset") else "") + f". {how} the trial \"{EXPERIMENT.get(v.get('experiment'), (W(v.get('experiment') or 'not named'),))[0]}\"."
    if c == "no_context_cause":
        if any(x["claim"] == "context_cause" for x in among):          # a cause stands beside this: it says what that cause leaves open
            parts = [SQL_PART[p].lower() for p in SQL_PART if any(x["claim"] == "sql_part" and (x["value"] or {}).get("part") == p and x["value"].get("outcome") == "cannot_tell" for x in among)]
            if v.get("observation") == "unclear_sql":
                return (f"{_all(['the ' + p for p in parts]).capitalize()} could not be read from the SQL" if parts else "Part of the SQL could not be read") + ", so a second cause cannot be ruled out."
            return (OBSERVED[v["observation"]] if v.get("observation") in OBSERVED else "Part of the difference has no name.") + " The cause that was found does not cover that."
        return ("No cause was found, and no trial could be run." if not v["experiments"] else f"{many(v['experiments'], 'trial')} found no cause.") + (f" {OBSERVED[v['observation']]}" if v.get("observation") in OBSERVED else "")
    if c == "intermittent":
        return f"The answer is not the same every time: right in {v['passes']} of {many(v['runs'], 'run')}" + \
               (f". In the long run that fits a rate between {float(v['low']):.0%} and {float(v['high']):.0%}." if v.get("low") is not None and v.get("high") is not None else ".")
    if c == "source_unhealthy":
        hours = f"{truth.hours(v['age_hours'])} hours" if v.get("age_hours") is not None else None
        what = {"freshness": f"is stale: last loaded {hours} before the answer" if hours else "had not been updated when the answer was given", "quality": "failed a quality check",
                "changed_just_before": f"changed {hours or 'shortly'} before the answer",
                "schema_change": "had its columns changed before the answer", "partial_load": "was only partly loaded", "null_spike": "holds far more empty values than usual",
                "duplicate_keys": "holds the same key more than once"}.get(v.get("check"), W(v.get("check")) or "was not sound")
        moved = {"yes": " That changed the figure.", "no": " That did not change the figure."}.get(v.get("material"), "")
        if v.get("figure_before") is not None and v.get("figure_after") is not None:
            moved = f" The figure moved with it, from {truth.num(v['figure_before'])} to {truth.num(v['figure_after'])}, and stayed. It may be a fault or a correction: nothing on record says which figure is right."
        if v.get("at_turn") is False:          # only a look taken shortly after the answer showed it (agents/lineage/agent.py)
            what = f"was still called on time when the answer was given and was late soon after, with no load in between: last loaded {hours} before the answer" if hours else "was late soon after the answer"
        return f"{v.get('asset')} {what}." + moved
    if c == "source_healthy":
        return f"Sources healthy at the time of the answer: {', '.join(v.get('assets') or [])}."
    if c == "source_changed":
        return f"{v.get('asset')} was changed ({W(v.get('operation') or 'unknown')})" + (f" {truth.hours(v['hours_before'])} hours before the answer." if v.get("hours_before") is not None else " before the answer.")
    if c == "source_unknown":
        return f"The state of {v.get('asset')} is not known: " + {"no_history": "it keeps no history", "no_access": "Arbiter may not read its history", "not_a_table": "it is not a table",
                                                                  "unreachable": "it did not answer"}.get(v.get("reason"), "no reason given") + "."
    if c == "dual_definition":
        return f"{W(v.get('metric')).capitalize()} has {many(v['definitions'], 'certified definition')}."
    if c == "unit_or_scale_mismatch":
        off, known = v.get("factor") or 1, (f": the figure is {'a percentage' if v['unit'] == 'percent' else 'in ' + v['unit'].upper()}" if v.get("unit") else "")      # a factor of one: the unit alone
        return f"The figure is right and its unit or scale is {'not stated' if v.get('stated') == 'missing' else 'wrong'}" + \
            (f": the right figure is {num(off)} times the number in the answer." if off > 1 else f": the number in the answer is {num(1 / off)} times the right figure." if off < 1 else f"{known}.")
    if c == "reconciles":
        return f"The figure agrees with its own parts ({IDENTITY.get(v.get('identity'), 'the declared check')})."
    if c == "does_not_reconcile":
        side = {"answer": "The answer does", "verified": "The certified figure does"}.get(v.get("side"), "One of the two figures does")
        return f"{side} not agree with its own parts ({IDENTITY.get(v.get('identity'), 'the declared check')})."
    if c == "certified_definition":
        how = ", ".join([*([f"{W(v['aggregate'])} of {v['measure']}"] if v.get("aggregate") and v.get("measure") else []), *([f"from {v['source']}"] if v.get("source") else [])])
        return f"{'The default' if v.get('is_default') else 'A'} certified definition is {v.get('definition')}" + (f": {how}." if how else ".") + (f" It gives {num(v['value'])}." if v.get("value") is not None else "")
    if c == "definition_match":
        which = f"the {'default ' if v.get('is_default') else ''}definition {v.get('definition')}"
        return f"Under {which} the figure is {num(v['value'])}: the answer {'matches' if v.get('matches') else 'does not match'} it." if v.get("value") is not None else f"No figure could be worked out under {which}."
    if c == "check_conflict":
        return {"sql_matches_route": "The SQL follows the certified route, yet the check gives another figure.", "second_route": "Two independent checks give different figures.",
                "reconciliation": "The certified figure does not agree with its own parts."}.get(v.get("between"), "Two checks disagree.") + " A person should settle which is right."
    if c == "resolved_request":
        before = max(0, (v.get("turns_used") or 1) - 1)
        return (f"Read together with {many(before, 'earlier question')}" if before else "Read by itself") + (f": {W(v['metric'])}" if v.get("metric") else "") + \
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
                + (f". {v['alternatives']} different changes give it, so this names no cause." if (v.get("alternatives") or 0) > 1 else "."))
    if c == "no_single_repair":
        return f"No single change to the query gives the certified figure ({v['tried']} tried)."
    if c == "gap_part":
        return (f"{GAP_PART.get(v['part'], W(v['part']).capitalize())}: " + (f"{told_share(float(v['share']))}." if v.get("share") is not None else "a part of the gap that could not be measured."))
    if c == "sceptic_test":
        return {"survived": "The explanation held up against a test meant to break it", "broke": "A test broke the explanation",
                "could_not_test": "The explanation could not be put to a test"}.get(v.get("outcome"), "The explanation was tested") + (f": {TEST.get(v['test'], W(v['test']))}." if v.get("test") else ".")
    if c == "sql_part":
        return sql_parts([v])[0]["sentence"]
    if c == "fix_conflict":
        return f"A fix here would contradict the definition {v.get('with_definition')} of {v.get('asset')}."
    if c == "blast_radius":
        n, risk = v.get("questions") or 0, v.get("at_risk") or 0
        return f"The fix touches {n} known question{'' if n == 1 else 's'}. " + (f"{risk} of them {'was' if risk == 1 else 'were'} not reported wrong and could change; the benchmark would notice {v.get('covered') or 0} of those." if risk else "It takes nothing away from a question that is right today.")
    if c == "could_not_check":
        if (v.get("what"), v.get("reason")) == ("route", "not_configured"):
            return "No single change could be tried: the certified route gives no query that Arbiter can change part by part." if f.get("agent") == "repairer" else "There is no certified route for this question that Arbiter could run itself."
        return f"Could not check {THING.get(v.get('what'), 'the source')}: " + {"unreachable": "no answer came back", "no_access": "Arbiter may not read it", "not_configured": "that is not set up",
                                                                                "malformed": "what came back could not be read"}.get(v.get("reason"), "no reason given") + "."
    if c == "identity_differs":
        return f"Asked again under {'the service identity ' + v['identity'] if v.get('identity') else 'a service identity'}, it came right. The person's access, chance, or a change since then may explain that."
    if c == "experiment":
        return trial(v)
    if c == "failure_region":
        kinds, n, bad = ", ".join(W(k) for k in v.get("failing_kinds") or []), v["tested"], v["failed"]
        return ("No related question was asked." if not n else (f"{bad} of {many(n, 'related question')} {'fails' if bad == 1 else 'fail'} the same way" if bad else f"Not one of {many(n, 'related question')} fails the same way")
                + (f" ({kinds})" if kinds and bad else "") + f", asked in {many(v['rounds'], 'round')}.")
    if c == "impact":
        used = [w for w, k in (("shared", "shared"), ("scheduled", "scheduled"), ("saved as an artifact", "artifact"), ("sent as a notification", "notified")) if v.get(k)]
        after = many(v["follow_ups"], "follow-up question was asked", "follow-up questions were asked") if v["follow_ups"] else "No follow-up question was asked"
        return f"{after}. {many(v['similar_turns'], 'question')} like it on record." + (f" An answer in this case was {' and '.join(used)}." if used else "")
    if c == "rating_split":
        return f"{many(v['ratings'], 'rating')} of questions like this one. " + ("Some teams accept the answer and others do not." if v.get("follows_team_lines") else "Teams do not differ in how they rate them.")
    if c == "stated_expectation" and v["direction"] == "none":
        return f"What the person said next was about the {W(v.get('about') or 'answer')} and not about the figure they expected."
    if c == "stated_expectation":
        what = {"higher": "a higher figure", "lower": "a lower figure"}.get(v["direction"], "another figure")
        return f"The person expected {what}" + (f", about {num(v['expected_value'])}." if v.get("expected_value") is not None else ".")
    if c == "no_expectation":
        return "The person did not say what they expected."
    if c == "deep_dive":
        said = {"supports": "that bears it out", "refutes": "that rules it out"}.get(v.get("outcome"), "that could not tell")
        return f"Another explanation was tried, \"{called(v['hypothesis'])}\", by {PROBE.get(v.get('probe'), 'no test')}: {said}."
    if c == "skipped":
        if v["reason"] == "not_applicable" and f.get("agent") in NO_ANSWER and ended_early(among):
            return NO_ANSWER[f["agent"]]
        return NO_WORK[f["agent"]] if v["reason"] == "not_applicable" and f.get("agent") in NO_WORK else f"Did not run: {IDLE.get(v['reason'], W(v['reason']))}."
    return W(c)


def trial(v: dict) -> str:
    """One trial in a sentence. Each asks whether something is the cause: `supports` bears that out, `refutes` clears it, and
    `inconclusive` is neither. What was not measured is left out or said to be so."""
    name, out, runs, passed, about = v.get("name"), v.get("outcome"), v.get("runs"), v.get("passed"), v.get("subject") or ""
    votes = f" ({passed or 0} of {many(runs, 'run')} gave the right figure)" if runs else ""
    value, beside = v.get("value"), v.get("compared_with")
    if name == "baseline":
        return {"supports": "Asked again under the service identity, it goes wrong again", "refutes": "Asked again under the service identity, it does not go wrong"}.get(out, "Asked again under the service identity, it goes wrong some of the time") + votes + "."
    if name == "access_removed":
        gone = f"Without {about or 'one source'}"
        return {"supports": f"{gone} the answer comes right{votes}: that is where it goes wrong.", "refutes": f"{gone} the answer is still wrong{votes}: not the cause."}.get(out, f"{gone} {passed or 0} of {many(runs, 'run')} gave the right figure. That does not settle whether it is the cause." if runs else f"Whether the answer comes right without {about or 'one source'} could not be told.")
    if name == "rate_comparison":
        sides = f" ({many(passed, 'right answer')} without it, {many(runs, 'run')} on both sides together)" if runs and passed is not None else ""
        return f"Asked with and without {about or 'one source'}{sides}: " + {"supports": "without it the answer is right more often.", "refutes": "without it the answer is right no more often."}.get(out, "the difference is too small to prove anything.")
    if name in ("window_match", "metric_match"):
        what = "period" if name == "window_match" else "metric"
        if value is None or beside is None:
            return f"The answer could not be compared with the figure for another {what}." if out != "supports" else f"The answer is the figure for another {what}."
        return f"The answer, {num(beside)}, is also the figure for another {what}." if out == "supports" else f"The figure for another {what} is {num(value, beside)}. The answer, {num(beside, value)}, is not that."
    if name == "sql_forensics":
        return {"supports": "The statement departs from the certified route" + (f" ({about})" if about else "") + ", and that changes the figure.",
                "refutes": "Nothing in the statement departs from the certified route in a way that changes the figure."}.get(out, "Whether the statement departs from the certified route in a way that matters could not be told.")
    if name == "source_health":
        what = about or "A table"
        return {"supports": f"{what} was not sound when the answer was given, and that changed the figure.", "refutes": f"The state of {about or 'the table'} does not explain the figure."}.get(out, f"{what} may not have been sound when the answer was given. Whether it made the figure wrong is not known.")
    if name == "ontology_lookup":
        what = W(about) or "this metric"
        return {"supports": f"The ontology holds no definition of {what}.", "refutes": f"The ontology holds a definition of {what}, so a missing one is not the cause."}.get(out, f"Whether the ontology holds a definition of {what} could not be told.")
    if name == "status":
        return f"The question ended in an error before it gave an answer{': ' + about if about else ''}."
    if name == "clause_repair" and about in GAP_PART:
        part = GAP_PART[about].lower()
        if out == "supports":
            return f"With only the {part} put right the figure changes" + (f", to {num(value, beside)}." if value is not None else ". Which figure it then gives is not known.")
        if out == "refutes":            # it may have been as certified all along: this does not say that it was wrong
            return f"Putting the certified {part} in its place does not change the figure, so this is not the cause."
        if None not in (value, beside):
            return f"With only the {part} put right the figure is {num(value, beside)}, against the certified {num(beside, value)}. That does not show whether this is the cause."
        return f"Whether putting the {part} right changes the figure could not be told."
    if name == "clause_repair":     # the whole certified query, or the statement's own measure on the certified table
        what = "The measure the statement used, on the certified table," if v.get("points_to") == "missing_knowledge" else "The certified query, run as it is written,"
        if value is None:
            return f"{what} could not be run."
        return f"{what} gives {num(value, beside)}" + (f". The check gave {num(beside, value)}." if beside is not None else ".")
    if name == "value_as_of":
        return f"On {about or 'the table'} as it stood at the time " + (f"the figure is {num(value, beside)}" + (f", against {num(beside, value)} today." if beside is not None else ".") if value is not None else "no figure could be worked out.")
    if name == "ambiguity":
        return f"\"{W(about)}\" has more than one meaning, and no question was asked about which one was meant." if about else "The question has more than one meaning, and no question was asked about which one was meant."
    return f"{W(name).capitalize() or 'A trial'}: what it showed is not on record."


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
        said += f"{FIX_TYPE[fix['type']]}: {FIX_STATE.get(fix['state'], W(fix['state'])).lower()}." if fix else "Nothing to send for this." if name == "unresolved" else "No explanation is drafted yet." if name == "belief_wrong" else "No fix is drafted for it."
        out.append({**r, "headline": i == 0, "fix_id": fix and fix["fix_id"], "fix_state": fix and fix["state"], "sentence": said})
    return out


def _filter(column: str | None, several: bool) -> str:
    return f"Filter on {column}" if column and column != "other_value" else "One of the filters" if several else "Filters"


def _departs(part: str | None, want: str | None, got: str | None, rel: str | None) -> str:
    """How one part of the SQL differs. A filter on the right column can still keep other rows than the certified one."""
    if part == "filter":
        return {"missing": "the certified route has it and the SQL does not.", "extra": "the SQL has it and the certified route does not.", "negated": "the SQL keeps the rows the certified route leaves out.", "other": "it keeps other rows than the certified route.",
                "wider": "it keeps more rows than the certified route.", "narrower": "it keeps fewer rows than the certified route."}.get(rel or "", "different from the certified route" + (f" ({RELATION.get(rel, W(rel))})." if rel else "."))
    return (f"{got} instead of {want}" if got and want else "different from the certified route") + (f" ({RELATION.get(rel, W(rel))})." if rel else ".")


def sql_parts(rows: list[dict]) -> list[dict]:
    """Every part of the SQL that was compared, the ones that could not be read included: not read is not the same."""
    out = []
    for v in rows:
        dates = lambda side: " to ".join(filter(None, (v.get(side + "_start"), v.get(side + "_end")))) or None      # noqa: E731
        want, got, name, how = v.get("expected") or dates("expected"), v.get("found") or dates("found"), SQL_PART.get(v.get("part"), W(v.get("part")).capitalize() or "Part"), v.get("outcome")
        rel = v.get("relation") if v.get("relation") not in (None, "none") else None
        if v.get("part") == "filter":           # a statement has as many filters as it has conditions: each one is said by the column it is on
            name = _filter(want or got, sum(x.get("part") == "filter" for x in rows) > 1)
        said = {"same": f"{name}: the same as in the certified route.", "different": f"{name}: " + _departs(v.get("part"), want, got, rel)}
        out.append({"part": v.get("part"), "label": name, "outcome": how if how in said else "cannot_tell", "relation": rel, "expected": want, "found": got,
                    "sentence": said.get(how, f"{name}: not read. Nothing is concluded from it" + (f" ({RELATION.get(rel, W(rel))})." if rel not in (None, "other") else "."))})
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
                     "sentence": f"{name}: " + (f"{num(value)} of the difference" if value is not None else "part of the difference") + (f" ({told_share(v['share'])})." if v.get("share") is not None else ".")})
    if left is None and all(r["value"] is not None for r in rows):
        left = whole - sum(r["value"] for r in rows)
    return {"answer": check["answer_value"], "verified": check["verified_value"], "difference": whole, "parts": rows, "unexplained": left}


def visibility(by: dict) -> dict:
    """What a text may say about the certified figure, given who may see the tables."""
    f = {"findings": [x for rows in by.values() for x in rows]}
    if truth.sees_all(f) and (doubt := truth.doubt(f)):
        return {"state": "full", "sentence": "No policy limits who sees this figure. A reply leaves it out all the same, because " + {"disputed": "two checks of it gave different figures.", "unsound": "a table it is worked out from may not have been right."}[doubt]}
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
    live = [f for f in fixes if f["state"] == "reverted" and approvals.taken_back(f)["live"] is not False]        # however old: taken back here, and nobody has said that it is gone at its target

    def say(sentence, who, to=None, also=False):        # `also`: something else waits for a person first, and what may still be live is said beside it
        return {"sentence": sentence + (" A fix that was taken back may still be live at its target: somebody has to look there." if also and live else ""), "who": who, "to": to}
    why = "everything is stopped" if stopped else "sending is switched off" if not cfg.flag("outbound") else None
    if state in ("open", "enrich", "investigate", "verdict"):
        n = say("Arbiter is looking into it again: what was sent before did not hold." if case.get("reopened") else "Arbiter is looking into it." + ("" if live else " Nobody has to do anything yet."), "arbiter", also=True)
    elif state == "review":
        asked = [f for f in waiting if f["type"] == "follow_up"]
        n = say("A reviewer reads the evidence and confirms the verdict or gives another one." + (" One question to the person waits for approval first." if asked else ""), "reviewer", also=True)
    elif of("check_at_target"):
        n = say("A send ended without an answer. Somebody has to look whether it arrived, and say so.", "approver", "/desk/" + of("check_at_target")[0]["fix_id"], also=True)
    elif waiting:
        n = say(f"The {name(waiting[0])} waits for a decision" + (f", and {len(waiting) - 1} more" if len(waiting) > 1 else "") + ".", "approver", "/desk/" + waiting[0]["fix_id"], also=True)
    elif of("failed"):
        n = say(f"The {name(of('failed')[0])} could not be sent. Somebody has to try again or take it by hand.", "approver", "/desk/" + of("failed")[0]["fix_id"], also=True)
    elif live and not (why and of("approved")):
        n = say("A fix was taken back here and may still be live at its target. Somebody has to look there, undo it by hand, and say so.", "approver", "/desk/" + live[0]["fix_id"])
    elif of("approved"):
        n = say(f"The {name(of('approved')[0])} is approved and has not left" + (f", because {why}. An admin can change that." if why else ". It is being sent."), "admin" if why else "arbiter", also=True)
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
        done += [("Fix approved", all(f["state"] in ("reverted", "approved", "handed_off", "watching", "confirmed", "check_at_target", "failed") for f in causes)), ("Fix sent", all(f["state"] in (*truth.SENT, "reverted") for f in causes))]      # only what was sent can be taken back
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

    statements = [{"agent": f["agent"], "claim": f["claim"], "sentence": describe(f, findings), "confidence": f["confidence"], "cost": f["cost"],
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
    experiments += [{"name": "deep_dive", "label": "Another explanation", "asks": f"Is it \"{called(v.get('hypothesis'))}\"?",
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

    sources = [{"asset": f["value"].get("asset"), "healthy": False, "check": f["value"].get("check"), "age_hours": f["value"].get("age_hours"), "material": f["value"].get("material")} for f in by.get("source_unhealthy", [])]
    sources += [{"asset": a, "healthy": True, "check": None, "age_hours": None, "material": None} for f in by.get("source_healthy", []) for a in f["value"].get("assets") or []]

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

    debate = [{k: x[k] for k in ("sender", "recipient", "outcome")} | {"asks": crossexam.objection(spoken({"point": x["point"], **x["values"]})),
               "answers": reply({**x["values"], "outcome": x["outcome"], "because": x["because"]}, findings)} for x in crossexam.examine(findings)]
    gaps = [f"The question of {the(x['sender'])} to {the(x['recipient'])} stayed open: {x['asks']}" for x in debate if x["outcome"] == "open"]
    # An agent that has no work yet, or none on this case, is not a gap in this case.
    skipped = {f["agent"]: (f["value"] or {}).get("reason") for f in by.get("skipped", []) if (f["value"] or {}).get("reason") not in ("not_built", "not_applicable")}
    for agent, why in skipped.items():
        gaps.append(f"{the(agent, True)} did not run: {IDLE.get(why, W(why))}.")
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
        change, why = replay.shortest(findings, verdict, engine.active_rules(store), precedents.for_case(store, case), cfg.threshold("review_confidence"))
        if change:
            change = {**{k: v for k, v in change.items() if k != "edits"}, "sentence": f"{change['sentence']}, the verdict would be: {called(change['sub_cause'] or change['verdict']).lower()}" + (", and a person would read it." if change["review"] else ".")}
    return {"causes": every_cause(verdict, fixes), "sql_parts": sql_parts([f["value"] or {} for f in by.get("sql_part", [])]), "gap": gap(check, [f["value"] or {} for f in by.get("gap_part", [])]),
            "visibility": visibility(by), "next": what_next(cfg, case, verdict, fixes, controls.stopped(store)), "would_change": change, "would_change_note": why,
            "statements": statements, "recompute": recompute, "sql": sql, "experiments": experiments, "reach": reach, "sources": sources,
            "impact": last("impact"), "expectation": last("stated_expectation"), "split": last("rating_split"), "decision": decision, "gaps": gaps, "debate": debate,
            "cost": {"findings": round(sum(f["cost"] or 0 for f in findings), 3), "reruns": len(runs), "rerun_cost": round(sum(r["cost"] or 0 for r in runs), 3)}}
