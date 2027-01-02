"""What a case page says of a figure in the wrong unit, and of a part of the query that was tried and cleared."""
import pytest

from core import dossier


def _said(claim, **value):
    return dossier.describe({"claim": claim, "value": value, "agent": "x"})


@pytest.mark.parametrize("value, right, wrong", [
    ({"factor": 1000.0, "stated": "wrong"}, "is wrong: the right figure is 1,000 times the number in the answer.", "off by"),
    ({"factor": 0.001, "stated": "missing"}, "is not stated: the number in the answer is 1,000 times the right figure.", "0.001"),
    ({"factor": 1.0, "unit": "usd", "stated": "wrong"}, "is wrong: the figure is in USD.", "1 times"),
    ({"factor": 1.0, "stated": "wrong"}, "is wrong.", "1 times"), ({"stated": "missing"}, "is not stated.", "times")])
def test_which_way_a_unit_is_off(value, right, wrong):
    """`factor` is what the number in the answer has to be multiplied by. One means that the unit alone is wrong: nobody is told "off by a factor of 1"."""
    said = _said("unit_or_scale_mismatch", **value)
    assert said.endswith(right) and wrong not in said


def test_a_wrong_unit_is_not_blamed_on_a_table_or_on_reading_the_sql():
    """The Diagnoser finds it by comparing figures. The query and its table are right."""
    unit = _said("context_cause", sub_cause="presentation_error", asset="main.a.daily", experiment="sql_forensics", basis="experiment")
    other = _said("context_cause", sub_cause="wrong_filter", asset="main.a.daily", experiment="sql_forensics", basis="experiment")
    assert unit.startswith("Wrong unit or scale.") and "comparing the figures" in unit and "main.a.daily" not in unit and "Read the SQL" not in unit
    assert "main.a.daily" in other and "Read the SQL" in other


@pytest.mark.parametrize("part, name", [("window", "period"), ("measure", "measure")])
def test_a_part_that_was_read_well_is_not_said_to_have_been_wrong(part, name):
    """A trial also clears a part that was as certified all along, so "putting it right" would claim a mistake that nobody made."""
    clear = dossier.trial({"name": "clause_repair", "outcome": "refutes", "subject": part})
    assert "right" not in clear and f"certified {name}" in clear and "does not change the figure" in clear and "not the cause" in clear


def test_a_trial_that_gave_a_figure_and_settled_nothing_says_the_figure():
    said = dossier.trial({"name": "clause_repair", "outcome": "inconclusive", "subject": "window", "value": 120.0, "compared_with": 150.0})
    assert "120" in said and "150" in said and "not show whether this is the cause" in said
    assert "could not be told" in dossier.trial({"name": "clause_repair", "outcome": "inconclusive", "subject": "window"})
