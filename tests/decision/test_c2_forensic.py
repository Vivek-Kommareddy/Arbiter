"""What Forensic may call clear, different or unclear: the question the holds rest on."""
from datetime import date

import pytest

from agents.forensic.agent import _told
from core import periods, sqldiff, sqlshape
from core.platform import CertifiedRoute, Interval
from fixtures.foundry import harness
from fixtures.foundry.spec import Scenario

T, AT = "main.sales.orders", "2025-07-31T16:52:00.000Z"
JULY = Interval(date(2025, 7, 1), date(2025, 7, 31))


def parts(sql, route, asked=None, fiscal=None):
    shape = sqlshape.read(sql, AT, "UTC", fiscal)
    return {p.part: p for p in _told(sqldiff.compare(shape, route), shape, asked)}


def test_a_ratio_whose_totals_were_not_read_is_no_other_measure():
    route = CertifiedRoute(T, "state", "rate", JULY, {}, time_column="day")
    where = f"FROM {T} WHERE day >= '2025-07-01' AND day < '2025-07-31'"
    ratio = parts(f"SELECT 100.0 * SUM(CASE WHEN state = 'settled' THEN 1 ELSE 0 END) / COUNT(*) AS value {where}", route)
    assert ratio["aggregate"].outcome == ratio["measure"].outcome == "cannot_tell"
    other = parts(f"SELECT SUM(fee * 2) AS value {where}", CertifiedRoute(T, "amount", "sum", JULY, {}, time_column="day"))
    assert other["measure"].outcome == "different", "an expression that was read is still another measure"


def test_a_period_asked_for_by_name_and_named_so_in_the_statement_is_the_same_period():
    """Whose fiscal year? The certified route starts it in April and the settings in January: the statement is not at fault."""
    route = CertifiedRoute(T, "amount", "sum", Interval(date(2025, 4, 1), date(2025, 7, 1)), {}, time_column="period")
    sql = f"SELECT SUM(amount) FROM {T} WHERE period = '{{}}'"
    named = periods.spell("last_fiscal_quarter")
    plain = sqldiff.compare(sqlshape.read(sql.format(named), AT, "UTC", 2), route)
    assert next(p for p in plain if p.part == "window").outcome == "different", "the dates alone would accuse it"
    assert parts(sql.format(named), route, "last_fiscal_quarter", 2)["window"].outcome == "cannot_tell"
    assert parts(sql.format("last_month"), route, "last_fiscal_quarter", 2)["window"].outcome == "different", "another name is another period"


@pytest.mark.parametrize("faults,kind", [((), "none"), ((("window", "previous"),), "window"), ((("filter", "other_segment"),), "segment")])
def test_a_plain_total_is_no_breakdown_so_a_clean_statement_can_be_called_clean(faults, kind):
    s = Scenario.from_json({"faults": [list(f) for f in faults], "segment": "region"})
    r = harness.run(s, keep=True)
    store = r.detail["store"]
    diff = [f["value"] for f in store.select("findings", {"claim": "sql_diff"})]
    store._db.close()
    assert diff and diff[0]["kind"] == kind and diff[0]["quality"] == "exact"


def test_what_the_statement_leaves_in_doubt_is_told_apart_from_what_the_route_does_not_say():
    """Both read `cannot_tell`. Only the first is a doubt about this case, and only its `relation` says so."""
    route = CertifiedRoute(T, "amount", "sum", JULY, {}, time_column="day")
    july = "day >= '2025-07-01' AND day < '2025-07-31'"
    may_be = parts(f"SELECT SUM(amount) FROM {T} WHERE {july} AND is_last_month = true", route)["filter"]
    assert (may_be.outcome, may_be.relation) == ("cannot_tell", "extra")
    two = parts(f"SELECT SUM(amount) AS a, SUM(CASE WHEN region = 'west' THEN amount END) AS b FROM {T} WHERE {july}", route)["filter"]
    assert (two.outcome, two.why, two.relation) == ("cannot_tell", "several_figures", "other")
    route.unknown = ["filters"]
    for more in ("", " AND region = 'west'"):
        silent = parts(f"SELECT SUM(amount) FROM {T} WHERE {july}{more}", route)["filter"]
        assert (silent.outcome, silent.relation) == ("cannot_tell", "none")
