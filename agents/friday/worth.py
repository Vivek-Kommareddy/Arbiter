"""Is a paid experiment worth its cost?

Before FRIDAY pays for an agent it tries every kind of answer that agent could bring, on a copy of the board, and lets
the fixed rules decide each time. When the verdict, the need for a person and the causes to be fixed come out the same
whatever the agent finds, the agent has nothing to add to this case and is left out. A person is needed for what the rules
and the holds say, and where FRIDAY's belief would not go along with the verdict (`doubted`).

The answers below are kinds, not predictions. An agent whose question does not arise on this board (no wrong figure to
explain) is not judged here: it says so itself, at no cost.
"""
from __future__ import annotations

from agents.friday import holds
from board.schema import CORE_SUB_CAUSES, SUB_CAUSES
from core.reasoning import HYPOTHESES
from rules.engine import decide

CLAUSES = ("window", "filter", "measure", "aggregate", "join", "source")


def _answers(agent: str, claims: set[str], failed: bool) -> list[list[dict]] | None:
    """Every kind of finding this agent could post on such a board, one list per outcome. None: its question does not arise."""
    f = lambda claim, confidence=0.9, **value: {"agent": agent, "claim": claim, "value": value, "confidence": confidence}  # noqa: E731
    wrong = "answer_incorrect" in claims
    if agent == "reconciler":
        two = [f("dual_definition", definitions=2)]
        if failed:
            return [two]
        return [two, [f("definition_match", matches=True, is_default=False), f("definition_match", matches=False, is_default=True)], [f("definition_match", matches=True, is_default=True)],
                [f("check_conflict", between="second_route")], [f("does_not_reconcile", side="answer")], [f("does_not_reconcile", side="verified")]]
    if agent == "diagnoser" and (wrong or failed):
        if failed:
            return [[f("context_cause", sub_cause=s, experiment="status")] for s in ("access_gap", "tool_error")]
        return [[f("context_cause", c, sub_cause=s, basis=basis, experiment="access_removed")] for s in SUB_CAUSES for basis, c in (("experiment", 0.9), ("coincidence", 0.6))] \
            + [[f("no_context_cause")], [f("intermittent")]]
    if agent == "repairer" and wrong:
        return [[f("minimal_repair", clause=c, matches=True, alternatives=1), f("gap_part", part="unexplained", share=0.0, value=0.0)] for c in CLAUSES] + [[f("no_single_repair", tried=6)]]
    if agent == "sceptic":
        return [[f("sceptic_test", outcome="broke")], [f("sceptic_test", outcome="survived")], [f("experiment", name="metric_match", outcome="supports")]]
    if agent == "analyst":
        named = [[f("context_cause", 0.65, sub_cause=s, basis="coincidence", experiment="deep_dive")] for s in SUB_CAUSES] if "context_cause" not in claims else []
        return [[f("deep_dive", outcome="supports", hypothesis=h, probe="compare_window")] for h in HYPOTHESES if h != "unmodelled"] + [[f("deep_dive", outcome="inconclusive")], *named]
    if agent == "hunter" and (wrong or failed):
        return [[f("failure_region", tested=8, failed=n)] for n in (0, 8)]
    return None


def could_matter(agent: str, findings: list[dict], rules: dict, precedents: list[dict], threshold: float, held: list[str], failed: bool = False,
                 approved=CORE_SUB_CAUSES, doubted=lambda board, v: False, **about) -> bool:
    """Could anything this agent finds change the verdict, whether a person is asked, or what is to be fixed?"""
    answers = _answers(agent, {f["claim"] for f in findings}, failed)
    if answers is None or agent == "hunter":      # how far a failure reaches is written into the fix itself
        return True

    def end(board: list[dict]) -> tuple:
        v = decide(board, rules, precedents, threshold)
        asked = bool(held or v["needs_review"] or holds.reasons(board, v, approved, **about)) or bool(v["sub_cause"] and v["sub_cause"] not in approved) or doubted(board, v)
        fixed = {(c["cause"], c.get("asset")) for c in v["contributing"]} if v["verdict"] != "unresolved" else set()      # nothing is drafted for a case nobody settled
        return v["verdict"], v["sub_cause"], asked, fixed
    now = end(findings)
    if agent in ("reconciler", "analyst", *(["repairer"] if any(f["claim"] == "answer_incorrect" for f in findings) else [])) and now[0] == "unresolved" and not any(f["claim"] in ("context_cause", "minimal_repair", "definition_match") for f in findings):
        return True          # a person decides this one, with nothing to go on: what was tested and held is what they get
    return any(end([*findings, *more]) != now for more in answers)
