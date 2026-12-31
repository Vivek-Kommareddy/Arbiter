"""Cross-examination: agents question each other's findings.

Each agent looks at a case from its own angle, and the angles can disagree. When
one agent's finding sits badly with another's, the first objects and the second
has to answer from what is on the board. Both sides are fixed checks over typed
findings: no model argues, and nothing here can change a verdict.

An answer has one of three outcomes:

* `upheld`    the challenged finding stands, and the board shows why
* `conceded`  it stands only in a narrower sense, which the case file now says
* `open`      nothing on the board settles it, so the case file lists it as a gap
"""
from __future__ import annotations

SHOWN_BY_SQL = {"source": "wrong_source", "measure": "wrong_metric_definition", "window": "wrong_time_window", "agent": "wrong_agent"}


def examine(findings: list[dict]) -> list[dict]:
    """[{sender, recipient, point, values, outcome, because}] in the order the points are raised."""
    by: dict[str, dict] = {}
    trials: list[dict] = []
    for f in findings:
        if f["claim"] == "experiment":
            trials.append(f["value"] or {})
        else:
            by.setdefault(f["claim"], f)
    v = lambda claim: (by.get(claim) or {}).get("value") or {}  # noqa: E731
    out: list[dict] = []

    def raise_(sender, against, point, outcome, because, **values):
        recipient = by[against]["agent"]
        if sender != recipient:
            out.append({"sender": sender, "recipient": recipient, "point": point, "outcome": outcome, "because": because, "values": {k: x for k, x in values.items() if x is not None}})

    wrong, right = "answer_incorrect" in by, "answer_correct" in by
    kind = v("sql_diff").get("kind")
    cause = v("context_cause").get("sub_cause")

    if right and kind in SHOWN_BY_SQL:
        raise_("forensic", "answer_correct", "right_figure_wrong_route", "conceded", "same_figure_by_another_route", kind=kind)
    if wrong and kind == "none":
        ok = cause == "missing_knowledge"
        raise_("forensic", "answer_incorrect", "clean_sql_wrong_figure", "upheld" if ok else "open", "no_definition_to_follow" if ok else "not_explained",
               answered=v("answer_incorrect").get("answer_value"), verified=v("answer_incorrect").get("verified_value"))
    if right and "source_unhealthy" in by:
        raise_("diagnoser", "answer_correct", "right_figure_bad_source", "conceded", "faithful_to_a_bad_source", asset=v("source_unhealthy").get("asset"))
    if wrong and "source_unhealthy" in by:
        ok = kind in SHOWN_BY_SQL
        raise_("diagnoser", "answer_incorrect", "wrong_figure_bad_source", "upheld" if ok else "open", "sql_departs_anyway" if ok else "not_explained",
               asset=v("source_unhealthy").get("asset"), kind=kind)
    if wrong and "identity_differs" in by:
        raise_(by["identity_differs"]["agent"], "answer_incorrect", "right_when_asked_again", "upheld", "the_recorded_answer_was_wrong",
               answered=v("answer_incorrect").get("answer_value"), verified=v("answer_incorrect").get("verified_value"))
    if right and v("stated_expectation").get("expected_value") is not None:
        raise_("reader", "answer_correct", "person_expected_otherwise", "upheld", "recomputed_independently",
               expected=v("stated_expectation")["expected_value"], verified=v("answer_correct").get("verified_value"))
    if right and v("rating_split").get("follows_team_lines"):
        dual = "dual_definition" in by
        raise_("tracer", "answer_correct", "teams_disagree", "conceded" if dual else "open", "one_of_several_definitions" if dual else "not_explained",
               definitions=v("dual_definition").get("definitions"))
    if cause and kind in SHOWN_BY_SQL and SHOWN_BY_SQL[kind] != cause:
        shown = any(t.get("outcome") == "supports" and str(t.get("points_to") or "").endswith(cause) for t in trials)
        raise_("forensic", "context_cause", "sql_shows_another_cause", "upheld" if shown else "open", "an_experiment_showed_it" if shown else "not_explained", kind=kind, cause=cause)
    region = v("failure_region")
    if cause and region.get("tested") and not region.get("failed"):
        base = next((t for t in trials if t.get("name") == "baseline"), {})
        shown = base.get("outcome") == "supports"
        raise_("hunter", "context_cause", "failure_does_not_spread", "upheld" if shown else "open", "it_repeats_on_this_question" if shown else "it_did_not_repeat",
               tested=region["tested"], cause=cause)
    return out


def _n(x) -> str:
    return "–" if x is None else f"{x:,.2f}".rstrip("0").rstrip(".") if isinstance(x, (int, float)) else str(x).replace("_", " ")


def objection(p: dict) -> str:
    """The objection as a sentence. `p` is the typed payload of an objection message."""
    g = lambda k: _n(p.get(k))  # noqa: E731
    return {
        "right_figure_wrong_route": f"You call the answer correct, but its SQL departs from the certified route at the {g('kind')}. How can both hold?",
        "clean_sql_wrong_figure": f"The SQL follows the certified route, yet you call {g('answered')} wrong against {g('verified')}. Where does the error come from?",
        "right_figure_bad_source": f"You call the answer correct, but {p.get('asset')} was unhealthy at the time. Correct against what?",
        "wrong_figure_bad_source": f"{p.get('asset')} was unhealthy at the time. Is the answer wrong, or is the table?",
        "right_when_asked_again": f"Asked again, Genie One gets it right. Are you sure {g('answered')} was wrong?",
        "person_expected_otherwise": f"The person expected about {g('expected')}. Your figure is {g('verified')}. Why should they believe it?",
        "teams_disagree": "The ratings split along team lines. Is there one correct figure here?",
        "sql_shows_another_cause": f"You name {g('cause')}, but the SQL departs at the {g('kind')}, which points elsewhere.",
        "failure_does_not_spread": f"You name {g('cause')} as the cause, but none of the {g('tested')} related questions fail. A cause should reach further than one question.",
    }.get(p.get("point"), "That does not fit what I found.")


def answer(p: dict) -> str:
    g = lambda k: _n(p.get(k))  # noqa: E731
    said = {
        "same_figure_by_another_route": "The figure matches within tolerance here. The route is still wrong and may not match next time.",
        "no_definition_to_follow": "From missing knowledge: no definition page exists for this metric, so clean SQL was written against the wrong idea of it.",
        "faithful_to_a_bad_source": "Correct against the table as it stood. I read the same table, so this only shows the answer was faithful to it, not that the table was right.",
        "sql_departs_anyway": f"The answer: its SQL also departs at the {g('kind')}, which explains the gap whatever the state of the table.",
        "the_recorded_answer_was_wrong": f"Yes. The person was given {g('answered')} and the certified route gives {g('verified')}. A later pass means it varies, or was since fixed.",
        "recomputed_independently": f"{g('verified')} was recomputed from the certified route without seeing the original SQL. The gap is with the expectation.",
        "one_of_several_definitions": f"No. There are {g('definitions')} certified definitions, and I checked only one of them.",
        "an_experiment_showed_it": "An experiment showed it directly; the difference in the SQL follows from that.",
        "it_repeats_on_this_question": "It fails again on this question under a service identity, so the cause holds. It is a narrow one.",
        "it_did_not_repeat": "It did not fail again when asked under a service identity either. I cannot settle this from the board.",
        "not_explained": "Nothing on the board settles that. It goes in the case file as an open question.",
    }.get(p.get("because"), "")
    return {"upheld": "I stand by it. ", "conceded": "Fair. ", "open": "Open. "}.get(p.get("outcome"), "") + said


def post(store, case_id: str, findings: list[dict]) -> int:
    """Put the exchange on the board. Returns how many points stayed open."""
    from board import messages
    points = examine(findings)
    for x in points:
        payload = {"point": x["point"], **x["values"]}
        asked = messages.post(store, case_id, x["sender"], x["recipient"], "objection", payload)
        messages.post(store, case_id, x["recipient"], x["sender"], "answer", {**payload, "outcome": x["outcome"], "because": x["because"]}, reply_to=asked)
    return sum(x["outcome"] == "open" for x in points)
