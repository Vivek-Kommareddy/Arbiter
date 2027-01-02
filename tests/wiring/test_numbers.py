"""Numbers that are none, and ids that look like somebody's number."""
import json
import math
import re
import uuid

import pytest

from core import privacy, util
from core.log import change_setting, set_setting, setting

NONE = (math.nan, math.inf, -math.inf)


def test_no_setting_takes_a_number_that_is_none(store):
    """Whichever route it comes by: every change of a setting goes through one place."""
    set_setting(store, "approval", {"types": {"ontology_page": {"min_confidence": 0.9}}, "list": [1.5, (2.5,)]}, "admin@example.invalid")
    kept = setting(store, "approval")
    for bad in NONE:
        for value in (bad, {"a": bad}, {"a": {"b": [1.0, {"c": bad}]}}, [(1.0, bad)]):
            with pytest.raises(ValueError, match="ordinary numbers only"):
                change_setting(store, "approval", lambda _, value=value: value, "admin@example.invalid")
    assert setting(store, "approval") == kept and store.count("activity_log", {"action": "setting.changed"}) == 1


def test_a_figure_that_is_no_number_is_stored_as_no_figure(store):
    """A warehouse can answer NaN. Written out as it stands the row is no JSON, and nothing but this program could read it."""
    for i, bad in enumerate(NONE):
        store.insert("reruns", {"rerun_id": f"r{i}", "case_id": "c", "answer_value": bad, "expected_value": 1.5, "created_at": util.iso()})
        store.insert("findings", {"finding_id": f"f{i}", "case_id": "c", "agent": "a", "claim": "x", "value": {"figure": bad, "beside": [2.5, bad, "nan"], "n": 3}, "confidence": 0.5, "created_at": util.iso()})
        assert store.get("reruns", f"r{i}")["answer_value"] is None and store.get("reruns", f"r{i}")["expected_value"] == 1.5
        assert store.get("findings", f"f{i}")["value"] == {"figure": None, "beside": [2.5, None, "nan"], "n": 3}
    raw = [r[0] for r in store._db.execute("SELECT value FROM findings")]
    for text in raw:
        json.loads(text, parse_constant=lambda c: pytest.fail(f"{c} was written"))


def test_an_id_is_never_taken_for_somebodys_number(monkeypatch):
    """Drawn, and with the draws that were redacted before put first: ten digits in a row, twelve, and nine at either end."""
    bad = ["c1157927252b", "123456789012", "123456789abc", "abc123456789"]
    real, queue = uuid.uuid4, [b + "0" * 20 for b in bad]
    monkeypatch.setattr(util.uuid, "uuid4", lambda: type("U", (), {"hex": queue.pop(0)}) if queue else real())
    ids = [util.new_id("note") for _ in range(3000)]
    assert not queue and not any(i.endswith(b) for i in ids for b in bad) and len(set(ids)) == 3000
    assert all(re.fullmatch(r"note_[0-9a-f]{12}", i) and privacy.redact(f"See {i}.") == f"See {i}." for i in ids)
    assert privacy.redact("See note_123456789012.") != "See note_123456789012.", "a number that somebody typed is still removed"


@pytest.mark.parametrize("name", ["case_0d123456789b", "fix_1234567890ab", "trc_a12345678901", "main.raw.orders_20260115103000", "raw.orders_202601151030", "main.raw.orders_20260115_103000"])
def test_digits_inside_an_id_or_the_name_of_a_table_are_no_number_of_a_person(name):
    """Ids made before they were drawn without nine digits in a row are still on record, and an owner has to find the case."""
    for text in (f"The evidence is with case {name}.", f"Data incident: {name}", f"`{name}`, and more"):
        assert privacy.redact(text) == text
    assert privacy.redact(f"{name} and 123456789") == f"{name} and [NUMBER]"


@pytest.mark.parametrize("number", ["case_123456789012", "a_0d123456789b", "W123456789", "case_0d123456789b7", "case-0d123456789", "x.y_99991231120000", "orders_20260115103000", "main.raw.orders_20261315103000", "member 4991-0d-123456789",
                                    "mrn_12345678901a", "acct_4111111111ab", "passport_c01234567890", "ssn_a12345678901", "claim.jane.ssn_201212312359", "main.raw.member_id_202601151030"])
def test_what_only_looks_like_an_id_is_still_removed(number):
    assert not re.search(r"\d{9}", privacy.redact(f"Look at {number} again")), number


def test_a_long_number_is_removed_wherever_the_sentence_ends():
    """It was kept before a full stop or a comma, and after one, because a figure can have decimals."""
    for text in ("See note_123456789012.", "Her reference is 123456789, as before.", "It was 4991 1866 5246.", "no.123456789", "Is it 1234567890123?", "a,123456789"):
        assert "[NUMBER]" in privacy.redact(text) and not re.search(r"\d{4}", privacy.redact(text)), text
    for figure in ("It was 1,234,567,890.50.", "It was 123456789.25.", "It was $123456789.", "It was 12345678.", "0.123456789", "123456789%"):
        assert privacy.redact(figure) == figure
