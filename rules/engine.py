"""The verdict engine: code, not a model.

The first rule whose evidence is on the board gives the verdict. Beside it stand every other cause the evidence
carries, and how the leading cause was established: seen or tested (`experiment`), a figure that happens to match
(`coincidence`), or nothing else left (`elimination`).
"""
from __future__ import annotations

import copy
import json
from functools import lru_cache
from pathlib import Path

import yaml

from board.findings import CLAIMS
from board.schema import SUB_CAUSES, VERDICTS
from core.log import setting
from core.reasoning import SQL_KINDS, other_definition, standing
from core.util import same_number

RULES_PATH = Path(__file__).with_name("rules.yaml")
# The part of a statement that departs from the certified route -> the cause it shows. Groups and dropped rows have no cause of their own.
PART_CAUSES = {"agent": "wrong_agent", "source": "wrong_source", "measure": "wrong_metric_definition", "aggregate": "wrong_aggregation",
               "window": "wrong_time_window", "filter": "wrong_filter", "join": "wrong_join_grain"}
SLOT_PARTS = {"metric": "measure", "window": "window", "segment": "filter", "grain": "grain"}      # what a lost request shows up as in the SQL
GUESSES = {"window_match": "coincidence", "metric_match": "coincidence", "deep_dive": "coincidence", "ontology_lookup": "elimination",
           "ambiguity": "elimination"}      # that a question can be read two ways does not show that this answer took the other one
ROW_COUNT = ("all_rows", "row_count")
# Every name a rule may ask for: the claims, and what `board` derives from them.
DERIVED = ("sql_diff.found", "context_cause.status", "context_cause.elimination", "context_cause.coincidence", "rating_split.team_lines", "source_unhealthy.material",
           "source_unhealthy.suspect", "source_unhealthy.untested", "context_cause.unchecked", "visibility_scoped.affects", "visibility_scoped.limits", "visibility_scoped.open", "unit_or_scale_mismatch.wrong", "unit_or_scale_mismatch.shown", "definition_match.other")
EVIDENCE = frozenset(CLAIMS) | set(DERIVED)
SHAPE = {"version", "order", "rules", "review_if", "confidence", "always_review"}
RULE_SHAPE = {"verdict", "sub_cause", "needs", "needs_any", "not"}
NUMBERS = {"corroboration_bonus", "contradiction_penalty", "max_bonus", "precedent_bonus", "binding_precedent"}


@lru_cache(maxsize=8)
def _file(path: str, stamp: tuple) -> dict:
    return yaml.safe_load(Path(path).read_text())


def load_rules(path=None) -> dict:
    """A rule file, read again only when it changed. The caller may change what it gets: it is its own copy."""
    path = Path(path or RULES_PATH)
    at = path.stat()
    return copy.deepcopy(_file(str(path), (at.st_mtime_ns, at.st_size)))


def valid_rules(rules) -> bool:
    """Can this engine run the rule set as it stands? One it cannot run must never decide by falling through to nothing.
    A misspelt word counts: evidence that no board can hold leaves its rule silent, and as a guard it guards nothing."""
    words = lambda v: isinstance(v, list) and all(isinstance(x, str) and x for x in v)  # noqa: E731
    known = lambda v: words(v) and set(v) <= EVIDENCE  # noqa: E731
    if not isinstance(rules, dict) or not isinstance(rules.get("version"), str) or not rules["version"] or not isinstance(rules.get("rules"), dict) \
            or not words(rules.get("order")) or not rules["order"] or len(set(rules["order"])) != len(rules["order"]) \
            or set(rules) - SHAPE:
        return False
    for name in rules["order"]:
        r = rules["rules"].get(name)
        if not isinstance(r, dict) or set(r) - RULE_SHAPE or r.get("verdict") not in VERDICTS or r.get("sub_cause") not in (None, *SUB_CAUSES) \
                or not all(known(r.get(k, [])) for k in ("needs", "needs_any", "not")) or not (r.get("needs") or r.get("needs_any")):
            return False
    always, asks = rules.get("always_review"), rules.get("review_if") or []
    if not words(always) or "unresolved" not in always or set(always) - set(VERDICTS) or not words(asks) or not known([n for c in asks for n in c.split("+")]):
        return False
    numbers = rules.get("confidence", {})
    return isinstance(numbers, dict) and not set(numbers) - NUMBERS and all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 for v in numbers.values())


@lru_cache(maxsize=8)
def _approved(version: str, text: str) -> dict | None:
    rules = json.loads(text)
    return rules if valid_rules(rules) and rules["version"] == version else None


def active_rules(store) -> dict:
    """The rule set that decides today: the one an admin approved, or the file while none is approved.

    A stored set that this engine cannot run decides nothing: the file does, as before the approval."""
    held = setting(store, "rules.active", None)
    if isinstance(held, dict) and held.get("rules"):
        rules = _approved(str(held.get("version")), json.dumps(held["rules"], sort_keys=False, default=str))
        if rules:
            return copy.deepcopy(rules)
    return load_rules()


class Board(dict):
    """The latest finding of each claim type, plus the derived evidence names rules use.

    `lists` keeps every finding of a claim: a case can have several causes, several unhealthy tables and several
    differences in its SQL, and one entry per claim would silently drop all but the last."""

    def __init__(self):
        super().__init__()
        self.lists: dict[str, list[dict]] = {}

    def some(self, name: str, claim: str, test) -> None:
        """Put `name` on the board when any finding of `claim` passes the test."""
        hit = next((v for v in self.lists.get(claim, []) if test(v)), None)
        if hit:
            self[name] = hit


def board(findings: list[dict]) -> Board:
    b = Board()
    for f in findings:
        b.lists.setdefault(f["claim"], []).append({**(f["value"] or {}), "_confidence": f["confidence"]})
        if f["claim"] == "context_cause" and "context_cause" in b and standing(b["context_cause"], b["context_cause"]["_confidence"]) > standing(f["value"] or {}, f["confidence"]):
            continue      # two agents named a cause: the better-evidenced one stands
        b[f["claim"]] = {**(f["value"] or {}), "_confidence": f["confidence"]}
    diff = b.get("sql_diff")
    if diff and diff.get("kind") not in (None, "none", "unclear"):      # `unclear` says the statement was not read whole: it found nothing
        b["sql_diff.found"] = diff
    cause = b.get("context_cause")
    if cause and cause.get("experiment") == "status":
        b["context_cause.status"] = cause
    split = b.get("rating_split")
    if split and split.get("follows_team_lines"):
        b["rating_split.team_lines"] = split
    exp = b.get("stated_expectation")
    if exp and exp.get("direction") in (None, "none"):
        b.pop("stated_expectation")
    # What rule set 2027.01-4 asks for (rules/challenger.yaml). The live rules use none of these.
    for basis in ("elimination", "coincidence"):
        if cause and basis_of(cause, b) == basis:
            b["context_cause." + basis] = cause
    b.some("source_unhealthy.material", "source_unhealthy", lambda v: v.get("material") == "yes")
    b.some("source_unhealthy.suspect", "source_unhealthy", lambda v: v.get("material") != "no")
    if "source_unhealthy.suspect" in b and "source_unhealthy.material" not in b:
        b["source_unhealthy.untested"] = b["source_unhealthy.suspect"]
    b.some("context_cause.unchecked", "context_cause", lambda v: v.get("experiment") == "metric_match" and v.get("basis") == "experiment")
    b.some("visibility_scoped.limits", "visibility_scoped", lambda v: v.get("affects_measure") == "yes")
    b.some("visibility_scoped.open", "visibility_scoped", lambda v: v.get("affects_measure") == "yes" or v.get("affects_measure") != "no" and not reproduced(b))
    b.some("visibility_scoped.affects", "visibility_scoped", lambda v: v.get("affects_measure") != "no")
    b.some("unit_or_scale_mismatch.wrong", "unit_or_scale_mismatch", lambda v: v.get("stated") == "wrong")
    b.some("unit_or_scale_mismatch.shown", "unit_or_scale_mismatch", lambda v: v.get("stated") == "wrong" or as_certified(b))
    if other_definition(b.lists.get("definition_match", [])):
        b.some("definition_match.other", "definition_match", lambda v: v.get("matches"))
    return b


def _expectation_agrees(b: dict) -> bool | None:
    """Does the person's stated expectation point the same way as the Verifier's correction?"""
    exp, wrong = b.get("stated_expectation"), b.get("answer_incorrect")
    if not exp or not wrong or exp.get("direction") not in ("higher", "lower") or wrong.get("verified_value") is None or wrong.get("answer_value") is None:
        return None
    truth_is_higher = wrong["verified_value"] > wrong["answer_value"]
    return truth_is_higher == (exp["direction"] == "higher")


def same_table(a: str, b: str) -> bool:
    """One table, though one of the names leaves the catalog or the schema out."""
    a, b = a.lower(), b.lower()
    return a == b or a.endswith("." + b) or b.endswith("." + a)


# ---- every cause the evidence carries --------------------------------------------------------------
def read_whole(b: Board) -> bool:
    """Was the whole statement read? Only then can a difference in it accuse, or the lack of one clear."""
    return "sql_diff" in b and b["sql_diff"].get("quality") in (None, "exact")


def departures(b: Board) -> dict[str, list[dict]]:
    """{part: its rows} for every part of the statement that departs from the certified route."""
    out: dict[str, list[dict]] = {}
    for p in b.lists.get("sql_part", []):
        if p.get("outcome") == "different":
            out.setdefault(p["part"], []).append(p)
    diff = b.get("sql_diff.found")
    if diff and not b.lists.get("sql_part"):      # a board with the headline alone
        out[{"unclear": "rows"}.get(k := SQL_KINDS.get(diff["kind"], diff["kind"]), k)] = [diff]
    return out


def doubts(b: Board) -> dict[str, dict]:
    """{part: its row} for every part of the statement that could not be told against what the route says of it.

    A period, a condition or a calculation the route is silent about cannot be told in any case of this workspace, and says
    nothing about this one. The rows and the joins are the statement's own: a HAVING or a join that may repeat rows is in
    doubt whatever the route says. So is any part Forensic gives a suspicion for (`relation`). A part that was tried both ways
    and did not move the figure is in doubt no longer."""
    tried = {t.get("subject") for t in b.lists.get("experiment", []) if t.get("name") == "clause_repair" and t.get("outcome") == "refutes"}
    return {p["part"]: p for p in b.lists.get("sql_part", []) if p.get("outcome") == "cannot_tell" and p["part"] not in tried
            and (p["part"] in ("rows", "join") or p.get("expected") or p.get("expected_start") or p.get("relation") not in (None, "none"))}


def undefined(b: Board) -> bool:
    """Does the statement add up something the route has no word for? Not when the same measure, with all else as certified, gives the checked
    figure to the digit: then it is the certified one, and only its page is missing."""
    if any(t.get("name") == "clause_repair" and t.get("points_to") == "missing_knowledge" and t.get("outcome") == "refutes" and same_number(t.get("value"), t.get("compared_with"), 0.001) for t in b.lists.get("experiment", [])):
        return False
    return any(p["part"] == "measure" and p.get("outcome") == "cannot_tell" and not p.get("expected") for p in b.lists.get("sql_part", []))


def as_certified(b: Board) -> bool:
    """Was the whole statement read, and does it do in every part what the certified route does? Its figure is then the certified one,
    whatever the answer made of it."""
    return read_whole(b) and bool(b.lists.get("sql_part")) and not departures(b) and not doubts(b) and not undefined(b)


def check_confirmed(b: Board) -> bool:
    """Was the figure the answer was held against reached by a second route as well?"""
    return any((v.get("routes_agree") or 0) > 1 for v in b.lists.get("answer_incorrect", []))


def metric_matched(b: Board) -> bool:
    """Is the answer another metric's own figure, asked for by name?"""
    return any(t.get("name") == "metric_match" and t.get("outcome") == "supports" for t in b.lists.get("experiment", []))


def _one_metric(b: Board) -> bool:
    """Did the Diagnoser find that what was added up, and how, is another metric's own way? It then names the metric alone."""
    named = {c.get("sub_cause"): c for c in b.lists.get("context_cause", [])}
    return named.get("wrong_metric_definition", {}).get("basis") == "experiment" and "wrong_aggregation" not in named and not any(c.get("observation") == "aggregate" for c in b.lists.get("no_context_cause", []))


def shown_causes(b: Board) -> dict[str, dict]:
    """{sub-cause: the row that shows it}: what a full reading of the statement proves by itself.

    One mistake can show in two places. The wrong agent brings its own table; a count of rows where people should be
    counted is a wrong calculation, not also a wrong metric; another metric, whose figure the answer is, comes with its own
    way of adding up; and what a person set earlier and Genie One dropped is missing from the statement because it was
    dropped. That it was dropped shows nothing where the comparison with the certified route does not show it missing."""
    seen = departures(b)
    out = {PART_CAUSES[p]: rows[0] for p, rows in seen.items() if p in PART_CAUSES and (read_whole(b) or p == "agent")}
    if "wrong_agent" in out:
        out.pop("wrong_source", None)
    if "wrong_aggregation" in out and out.get("wrong_metric_definition", {}).get("found") in ROW_COUNT:
        out.pop("wrong_metric_definition")
    elif {"wrong_aggregation", "wrong_metric_definition"} <= set(out) and (metric_matched(b) or _one_metric(b)):
        out.pop("wrong_aggregation")
    for claim in ("context_lost", "context_overcarried"):
        for v in b.lists.get(claim, []):
            if out.pop(PART_CAUSES.get(SLOT_PARTS.get(v.get("slot"), ""), ""), None):
                out["lost_context"] = v
    return out


def repaired(b: Board) -> set[str]:
    """The sub-cause whose undoing alone gives the certified figure. Two changes that both give it point at neither."""
    hits = {PART_CAUSES[r["clause"]] for r in b.lists.get("minimal_repair", []) if r.get("matches") and (r.get("alternatives") or 0) < 2 and r.get("clause") in PART_CAUSES}
    return hits if len(hits) == 1 else set()


def reproduced(b: Board) -> bool:
    """Did a query of ours give the very answer the person got? Then no policy kept rows from them that this figure needs."""
    if any(v.get("difference") is not None and v["difference"] <= 0.001 for v in b.lists.get("answer_correct", [])) or metric_matched(b):
        return True
    answer = (b.get("answer_incorrect") or {}).get("answer_value")
    return bool(answer) and any(p.get("part") == "unexplained" and p.get("value") is not None and abs(p["value"]) <= 0.001 * abs(answer) for p in b.lists.get("gap_part", []))


def basis_of(cause: dict, b: Board) -> str | None:
    """How a named cause was established. A cause the statement itself shows is proven, whatever first suggested it."""
    sub, given = cause.get("sub_cause"), cause.get("basis")
    if sub in shown_causes(b) or sub in repaired(b):
        return "experiment"
    other = metric_matched(b)
    if other and cause.get("experiment") == "ambiguity":
        return "experiment"      # the figure is the one the other reading gives
    if sub == "missing_knowledge" and cause.get("experiment") == "ontology_lookup":
        # That no page defines the metric does not show that this answer is wrong: where the statement follows the route in all the
        # route says, a wrong check looks the same. It takes the figure of another metric, or a second route to the checked figure.
        # An answer that is the other metric's whole figure leaves nothing open in the statement that could still matter.
        bare = undefined(b) and not departures(b)
        return "experiment" if bare and (other or read_whole(b) and not doubts(b) and check_confirmed(b)) else "elimination"
    return given or (GUESSES.get(cause["experiment"], "experiment") if cause.get("experiment") else None)


def _causes(b: Board, right: bool) -> list[dict]:
    """Every cause on the board, the best evidenced of each. A figure that is right has no cause in its statement."""
    out: list[dict] = []

    def add(cause, asset, basis, confidence):
        # Two unsound tables, or two wrong ones, are two things to put right. A second wrong period is the same one again.
        same = next((c for c in out if c["cause"] == cause and (cause not in ("data_wrong", "ai_wrong:wrong_source") or not (c["asset"] and asset) or same_table(c["asset"], asset))), None)
        if same is None:
            out.append({"cause": cause, "asset": asset or None, "basis": basis, "confidence": round(confidence, 3)})
        elif basis == "experiment" != same["basis"]:
            same["basis"] = basis
    for c in sorted(b.lists.get("context_cause", []), key=lambda c: standing(c, c["_confidence"]), reverse=True):
        if c.get("sub_cause"):
            add("ai_wrong:" + c["sub_cause"], c.get("asset"), basis_of(c, b), c["_confidence"])
    if not right:
        for sub, row in shown_causes(b).items():
            at = row.get("found") if sub in ("wrong_agent", "wrong_source") and row.get("found") != "other_value" else None
            add("ai_wrong:" + sub, at, "experiment", row["_confidence"])
    if "unit_or_scale_mismatch.shown" in b:
        add("ai_wrong:presentation_error", None, "experiment", b["unit_or_scale_mismatch.shown"]["_confidence"])
    for v in b.lists.get("source_unhealthy", []):
        if v.get("material") == "yes":
            add("data_wrong", v.get("asset"), "experiment", v["_confidence"])
    if "definition_match.other" in b:
        add("org_disagrees", None, "experiment", b["definition_match.other"]["_confidence"])
    return out


def _beside(verdict: str, sub: str | None, causes: list[dict]) -> tuple[list[dict], str | None]:
    """(the causes beside the verdict, the basis of the verdict's own cause)."""
    own = f"ai_wrong:{sub}" if verdict == "ai_wrong" else verdict
    mine = next((c for c in causes if c["cause"] == own), None)
    rest = [c for c in causes if c is not mine and (c["cause"] != own or c["asset"])]
    if verdict == "org_disagrees":      # the answer is right by its own definition: that is what the measure and the sum show
        rest = [c for c in rest if c["cause"] not in ("ai_wrong:wrong_metric_definition", "ai_wrong:wrong_aggregation")]
    return rest, mine and mine["basis"]


def decide(findings: list[dict], rules: dict | None = None, precedents: list[dict] | None = None,
           review_threshold: float = 0.7) -> dict:
    """The first rule whose evidence is on the board gives the verdict.

    `contributing` lists every other cause the evidence carries: [{cause, asset, basis, confidence}], a cause written as
    `ai_wrong:<sub-cause>` or as the verdict alone. `basis` says how the verdict's own cause was established, None where
    nothing says. `review_reasons` names the rule set's own `review_if` conditions that hold; the live rules have none.

    Earlier cases never give a verdict. A binding ruling says which definition stands, so it settles a dispute the evidence of this
    case shows by itself, and only where nothing else is wrong beside it. Earlier cases that merely ended the same way may add a little
    confidence, but never the part that would keep a person from reading this one: nobody approved that."""
    rules = rules or load_rules()
    b = board(findings)
    causes = _causes(b, "answer_correct" in b)
    asks = [c for c in rules.get("review_if") or [] if all(n in b for n in c.split("+"))]
    conf = rules.get("confidence", {})
    precedents = precedents or []
    cited = [p["precedent_id"] for p in precedents]

    for name in rules["order"]:
        rule = rules["rules"][name]
        needs, any_of = rule.get("needs", []), rule.get("needs_any", [])
        if any(n not in b for n in needs) or (any_of and not any(n in b for n in any_of)) or any(n in b for n in rule.get("not", [])):
            continue
        used = list(needs) + [n for n in any_of if n in b]
        base = min(b[n]["_confidence"] for n in used)
        support, against = list(used), []
        verdict = rule["verdict"]
        if verdict == "ai_wrong":
            agrees = _expectation_agrees(b)
            if agrees is True:
                support.append("stated_expectation")
            elif agrees is False:
                against.append("stated_expectation")
            if "source_unhealthy" in b:
                against.append("source_unhealthy")
            if "sql_diff.found" in b and b.get("context_cause", {}).get("experiment") != "sql_forensics":
                support.append("sql_diff")          # the SQL independently shows a defect
        elif verdict == "data_wrong":
            if "stated_expectation" in b:
                support.append("stated_expectation")
            if "context_cause" in b:
                against.append("context_cause")
        elif verdict == "org_disagrees":
            if "rating_split.team_lines" in b and "dual_definition" in b:
                support.append("both_signals")
            if "source_unhealthy" in b:
                against.append("source_unhealthy")
        elif verdict == "belief_wrong":
            if "rating_split" in b:
                against.append("rating_split")
        extra = len(support) - len(used)
        confidence = base + min(conf.get("max_bonus", 0.08), extra * conf.get("corroboration_bonus", 0.04))
        confidence -= len(against) * conf.get("contradiction_penalty", 0.15)
        same = [p for p in precedents if p.get("verdict") == verdict]
        if any(not p.get("binding") for p in same) and confidence >= review_threshold:
            confidence += conf.get("precedent_bonus", 0.03)
        sub = rule.get("sub_cause") or b.get("context_cause", {}).get("sub_cause") if verdict == "ai_wrong" else None
        out = _result(verdict, sub, confidence, name, rules, cited, support, against, review_threshold, asks, causes)
        if any(p.get("binding") and p.get("state") == "active" for p in same) and not against and not out["contributing"]:
            return _result(verdict, sub, max(confidence, conf.get("binding_precedent", 0.95)), "binding_precedent", rules, cited, support + ["precedent"], [], review_threshold, asks, causes)
        return out

    return _result("unresolved", None, 0.3, "none", rules, cited, [], [], review_threshold, asks, causes)


def _result(verdict, sub, confidence, rule, rules, cited, support, against, threshold, asks, causes) -> dict:
    confidence = round(max(0.05, min(0.99, confidence)), 3)
    beside, basis = _beside(verdict, sub, causes)
    review = verdict in rules.get("always_review", []) or confidence < threshold or bool(asks)
    return {"verdict": verdict, "sub_cause": sub, "confidence": confidence, "rule": rule,
            "rules_version": rules.get("version", "?"), "precedents": cited,
            "support": {"for": support, "against": against}, "needs_review": review,
            "contributing": beside, "basis": basis, "review_reasons": asks}


def follow_up_would_decide(findings: list[dict]) -> bool:
    """One question to the rater is worth asking only when its answer would change the verdict."""
    b = board(findings)
    return "answer_correct" in b and "source_healthy" in b and "stated_expectation" not in b and "rating_split.team_lines" not in b and "dual_definition" not in b
