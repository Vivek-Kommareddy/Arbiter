"""Every code the API can send has a plain sentence in src/words.json. The lists are read from the Python that owns them,
so a code added there without words fails here. Pure files, no browser: python -m pytest tests/interface -q"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from board import findings, messages, schema
from board.schema import ALERT_KINDS, CASE_STATES, DECISIONS, FIX_STATES, FIX_TYPES, HOLD_REASONS, VERDICTS
from core import approvals, breaker, duties, health, incidents, reconcile

ROOT = Path(__file__).resolve().parents[2]
WORDS = json.loads((ROOT / "app/frontend/src/words.json").read_text())
CONFIG = yaml.safe_load((ROOT / "config/arbiter.yaml").read_text())
GATE = yaml.safe_load((ROOT / "config/compliance.azure.yaml").read_text())
RULES = yaml.safe_load((ROOT / "rules/rules.yaml").read_text())


def _enum(claim: str, field: str) -> list[str]:
    return findings.CLAIMS[claim][field].split(":", 1)[1].split("|")


def _source(*folders: str) -> str:
    return "\n".join(p.read_text() for d in folders for p in sorted((ROOT / d).rglob("*.py")) if not p.name.startswith("test_"))


def _logged() -> set[str]:
    """Action names the code writes to the activity log: `activity(store, who, "a.b"` and `log(who, "a.b"`."""
    text = _source("core", "agents", "intake", "rules", "app/backend", "jobs")
    return set(re.findall(r"""\b(?:activity|log)\((?:[^()"']|\([^()]*\)|"[a-z_.]*",)*?\s*"([a-z_]+\.[a-z_]+)\"""", text))


LISTS = {
    "verdict": VERDICTS, "verdict_says": VERDICTS, "cause": [*schema.CORE_SUB_CAUSES, *schema.PROPOSED_SUB_CAUSES, "data_wrong", "belief_wrong", "org_disagrees", "no_fault", "unmodelled"],
    "case_state": CASE_STATES, "case_step": CASE_STATES, "fix_state": FIX_STATES, "fix_type": FIX_TYPES, "decision": DECISIONS, "sent_back": approvals.SENT_BACK,
    "claim": findings.CLAIMS, "hold": HOLD_REASONS, "alert": ALERT_KINDS, "message": messages.KINDS, "work": schema.WORK_KINDS,
    "change": duties.ACTIONS, "change_state": duties.REQUEST_STATES, "dependency": breaker.DEPENDENCIES, "invariant": reconcile.RULES,
    "flag": CONFIG["features"], "flag_says": CONFIG["features"], "rule": [*RULES["order"], "none", "human_review", "known_pattern"],
    "sql_part": _enum("sql_part", "part"), "sql_outcome": _enum("sql_part", "outcome"), "sql_relation": _enum("sql_part", "relation"), "gap_part": _enum("gap_part", "part"),
    "clause": _enum("minimal_repair", "clause"), "sql_unavailable": _enum("sql_unavailable", "reason"), "unverifiable": _enum("answer_unverifiable", "reason"), "skipped": _enum("skipped", "reason"),
    "could_not_check": _enum("could_not_check", "what") + _enum("could_not_check", "reason"), "basis": _enum("context_cause", "basis"),
    "experiment": _enum("experiment", "name") + _enum("context_cause", "experiment"), "outcome": _enum("experiment", "outcome") + _enum("sceptic_test", "outcome"),
    "proposal": re.findall(r"""_propose\(store, "(\w+)\"""", _source("core", "rules")), "recall_state": re.findall(r"""\("recalls",[^\n]*?"state": "(\w+)\"""", _source("core")),
    "check_waits": [*re.findall(r"""return "(\w+)\"""", (ROOT / "core/controls.py").read_text().split("def reruns_allowed")[1].split("\ndef ")[0]), health.NO_CHECKER],
    "incident": incidents.RUNBOOK, "clearance": GATE["other_checks"], "action": sorted(_logged()),
}


@pytest.mark.parametrize("kind", LISTS)
def test_every_code_has_words(kind):
    missing = sorted(set(LISTS[kind]) - set(WORDS[kind]))
    assert len(list(LISTS[kind])) >= 3 and not missing, f"src/words.json has no words for {kind}: {missing}"


def test_every_agent_and_every_job_has_a_name():
    from agents.friday import agent as friday
    assert set(friday.ROSTER) | {"friday", "steward", "sentinel", "librarian", "auditor"} <= set(WORDS["agent"])
    from app.backend import views           # the list the route checks a job against
    jobs = {*views.JOBS, "pulse", "all"}
    assert len(jobs) >= 10 and jobs <= set(WORDS["job"])


def test_a_guardrail_has_words():
    struck = {s for s in re.findall(r"""\bstrike\([^"\n]*(?<!f)"([a-z_]+)\"""", _source("agents")) if s != "strike" and not s.endswith("_")}
    assert len(struck) >= 5 and struck <= set(WORDS["guard"])


MID = {"sql_relation", "clause", "sql_unavailable", "unverifiable", "skipped", "could_not_check", "basis", "signal"}      # printed in the middle of a sentence


def test_the_words_are_plain():
    """Written for a person: a capital first where it stands alone, no code, no dash used as a pause, short enough for a line."""
    for kind, table in WORDS.items():
        for code, text in table.items():
            assert (text[0] == text[0].upper() or kind in MID) and "_" not in text and "\u2014" not in text and "  " not in text and len(text) <= 130, (kind, code, text)


def test_the_screens_ask_only_for_lists_that_exist():
    src = ROOT / "app/frontend/src"
    used = {m for p in [*src.glob("*.ts*"), *src.glob("pages/*.tsx")] for m in re.findall(r"""\b(?:says?|codes)\("(\w+)\"""", p.read_text())}
    used |= {m for p in src.glob("pages/*.tsx") for m in re.findall(r"""<StateChip kind="(\w+)\"""", p.read_text())}
    assert len(used) >= 25 and used <= set(WORDS), used - set(WORDS)


def test_what_the_server_names_is_named_here_too():
    """The server's own text wins on the screen. Before it has answered, and in the checks, these are what is printed."""
    labels = pytest.importorskip("app.backend.labels", reason="the server does not send its own words yet").LABELS
    for kind, table in labels.items():
        assert not {c.replace("ai_wrong:", "") for c in table} - set(WORDS.get(kind, {})), kind


def test_what_a_verdict_rests_on_is_said_for_every_name_the_rules_use():
    """`context_cause.status` was printed as "Status (context cause)": the page took the part after the dot for a claim."""
    from rules import engine
    assert set(WORDS["rests_on"]) == set(engine.DERIVED)
    assert not [s for s in WORDS["rests_on"].values() if "(" in s or "_" in s]


def test_no_cause_is_explained_as_the_misuse_of_sound_data():
    """A query that timed out was said to be certified data that Genie One used wrongly."""
    assert set(WORDS["cause_says"]) == {*schema.CORE_SUB_CAUSES, *schema.PROPOSED_SUB_CAUSES}
    for s in (WORDS["verdict_says"]["ai_wrong"], *WORDS["cause_says"].values()):
        assert "sound" not in s
    assert all("no answer came" in WORDS["cause_says"][c] for c in ("tool_error", "access_gap"))


def test_a_figure_that_matches_a_broken_table_is_not_called_right():
    from app.backend import labels
    assert "right" not in WORDS["rule"]["data_wrong"] and "right" not in labels.LABELS["rule"]["data_wrong"]


def test_the_share_of_planted_breaks_is_the_measured_one_wherever_it_is_said():
    """Three pages went on saying 75% after the sample that gave 90%."""
    got = yaml.safe_load((ROOT / "tests/mutants.yaml").read_text())["by_chance"]
    share, sizes = f"{got['noticed'] * 100 // got['tried']}%", (str(got["noticed"]), str(got["tried"]))
    for path, mark in (("README.md", "planted in the code by chance"), ("docs/handback.md", "put into the code by chance")):
        line = next(x for x in (ROOT / path).read_text().splitlines() if mark in x)
        assert share in line and all(n in line for n in sizes), (path, line)
    line = next(x for x in (ROOT / "docs/untested.md").read_text().splitlines() if "put into the code by chance" in x)
    assert f"{got['tried'] - got['noticed']} of {got['tried']}" in line
    assert f"{got['noticed']} of {got['tried']}" in (ROOT / "docs/test-honesty.md").read_text()
