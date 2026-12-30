"""The verdict engine: code, not a model."""
from __future__ import annotations

from pathlib import Path

import yaml

RULES_PATH = Path(__file__).with_name("rules.yaml")


def load_rules(path=None) -> dict:
    return yaml.safe_load(Path(path or RULES_PATH).read_text())


def _board(findings: list[dict]) -> dict[str, dict]:
    """The latest finding of each claim type, plus the derived evidence names rules use."""
    b: dict[str, dict] = {}
    for f in findings:
        if f["claim"] == "context_cause" and "context_cause" in b and b["context_cause"]["_confidence"] > f["confidence"]:
            continue      # two agents named a cause: the better-evidenced one stands
        b[f["claim"]] = {**(f["value"] or {}), "_confidence": f["confidence"]}
    diff = b.get("sql_diff")
    if diff and diff.get("kind") not in (None, "none"):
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
    return b


def _expectation_agrees(b: dict) -> bool | None:
    """Does the person's stated expectation point the same way as the Verifier's correction?"""
    exp, wrong = b.get("stated_expectation"), b.get("answer_incorrect")
    if not exp or not wrong or exp.get("direction") not in ("higher", "lower"):
        return None
    truth_is_higher = wrong["verified_value"] > wrong["answer_value"]
    return truth_is_higher == (exp["direction"] == "higher")


def decide(findings: list[dict], rules: dict | None = None, precedents: list[dict] | None = None,
           review_threshold: float = 0.7) -> dict:
    rules = rules or load_rules()
    b = _board(findings)
    conf = rules.get("confidence", {})
    precedents = precedents or []
    cited = [p["precedent_id"] for p in precedents]

    binding = next((p for p in precedents if p.get("binding") and p.get("state") == "active"), None)
    if binding:
        return _result(binding["verdict"], binding.get("sub_cause"), conf.get("binding_precedent", 0.95), "binding_precedent",
                       rules, cited, ["precedent"], [], review_threshold)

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
            region = b.get("failure_region")
            if region and region.get("tested"):
                if region.get("failed"):
                    support.append("failure_region")
                elif "identity_differs" not in b:     # a service identity that sees other data proves nothing
                    against.append("failure_region")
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
        if same:
            confidence += conf.get("precedent_bonus", 0.03)
        sub = b["context_cause"].get("sub_cause") if verdict == "ai_wrong" else None
        return _result(verdict, sub, confidence, name, rules, cited, support, against, review_threshold)

    return _result("unresolved", None, 0.3, "none", rules, cited, [], [], review_threshold)


def _result(verdict, sub, confidence, rule, rules, cited, support, against, threshold) -> dict:
    confidence = round(max(0.05, min(0.99, confidence)), 3)
    review = verdict in rules.get("always_review", []) or confidence < threshold
    return {"verdict": verdict, "sub_cause": sub, "confidence": confidence, "rule": rule,
            "rules_version": rules.get("version", "?"), "precedents": cited,
            "support": {"for": support, "against": against}, "needs_review": review}


def follow_up_would_decide(findings: list[dict]) -> bool:
    """One question to the rater is worth asking only when its answer would change the verdict."""
    b = _board(findings)
    return "answer_correct" in b and "source_healthy" in b and "stated_expectation" not in b and "rating_split.team_lines" not in b and "dual_definition" not in b
