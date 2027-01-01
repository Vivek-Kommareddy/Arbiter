"""Every code a screen can show has words, and every word belongs to a code."""
import re
from pathlib import Path

import pytest

from app.backend.labels import LABELS
from board.findings import CLAIMS
from board.schema import CASE_STATES, FIX_STATES, FIX_TYPES, SUB_CAUSES, VERDICTS
from core import approvals, dossier, outcome

ROOT = Path(__file__).resolve().parents[2]
KNOWN = {"verdict": set(VERDICTS), "claim": set(CLAIMS), "sent_back": set(approvals.SENT_BACK), "feedback": set(outcome.SAID), "sql_part": set(dossier.SQL_PART), "gap_part": set(dossier.GAP_PART)}


@pytest.mark.parametrize("kind,codes", [*KNOWN.items(), ("cause", {*SUB_CAUSES, *VERDICTS}), ("case_state", set(CASE_STATES)), ("fix_state", set(FIX_STATES)), ("fix_type", set(FIX_TYPES))])
def test_every_code_has_words(kind, codes):
    assert codes - set(LABELS[kind]) == set()
    if kind in KNOWN:
        assert set(LABELS[kind]) - codes == set(), "words for a code that does not exist"


def test_words_are_words():
    for kind, table in LABELS.items():
        for code, text in table.items():
            assert text and text[0].isupper() and "_" not in text and not text.endswith("."), (kind, code, text)


def test_every_action_the_code_can_log_has_words():
    """Read from the source: an action is the text given to activity(), to an intent, or put in a row of the log."""
    found = set()
    for folder in ("agents", "app/backend", "core", "jobs", "rules"):
        for p in (ROOT / folder).rglob("*.py"):
            found |= set(re.findall(r'''["']([a-z_]+\.[a-z_]+)["']''', "\n".join(line for line in p.read_text().splitlines() if re.search(r"activity\(|\"action\"|intents\.log|\baction=|_log\(", line))))
    found = {a for a in found if not a.endswith((".py", ".yaml", ".yml", ".json"))}
    missing = {a for a in found if a.split(".")[0] in {x.split(".")[0] for x in LABELS["action"]}} - set(LABELS["action"])
    assert missing == set()
    assert len(found) > 60, "the pattern no longer finds the actions"
