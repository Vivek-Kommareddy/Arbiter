"""The invented workspace again, with every statement, or every answer, written another way: no verdict and no cause may
turn into a different one. It may become "a person decides"."""
import pytest

from conftest import World
from fixtures import world as W
from tests.reading import DEEP

DATES = {"last_month": ("add_months(date_trunc('MONTH', current_date()), -1)", "date_trunc('MONTH', current_date())"), "last_quarter": ("add_months(date_trunc('QUARTER', current_date()), -3)", "date_trunc('QUARTER', current_date())"),
         "ytd": ("date_trunc('YEAR', current_date())", "date_add(current_date(), 1)"), "last_year": ("add_months(date_trunc('YEAR', current_date()), -12)", "date_trunc('YEAR', current_date())")}


def _agg(m):
    spec = W.METRICS[m]
    return "AVG" if spec["unit"] == "%" or spec.get("rate") else "MAX" if spec.get("stock") else "SUM"


def style(make):
    def sql_for(m, table, window, segment, seg_col="segment"):
        a, b = DATES[window]
        return make(agg=_agg(m), m=m, t=table, w=window, a=a, b=b, seg=lambda o="t.": f" AND {o}{seg_col} = '{segment}'" if segment else "")
    return sql_for


STYLES = {
    "dates": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}(t.{m}) AS value FROM {t} t WHERE t.order_date >= {a} AND t.order_date < {b}{seg()}",
    "alias": lambda agg, m, t, w, a, b, seg: f"WITH b AS (SELECT t.{m} AS amt FROM {t} t WHERE t.period = '{w}'{seg()}) SELECT {agg}(amt) AS value FROM b",
    "backticks": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}(`{m}`) FROM `{t.replace('.', '`.`')}` WHERE `period` = '{w}'{seg('')}",
    "short_name": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}({m}) FROM {t.split('.', 1)[1]} WHERE order_date BETWEEN {a} AND date_sub({b}, 1){seg('')}",
    "cast": lambda agg, m, t, w, a, b, seg: f"SELECT ROUND({agg}(t.{m}::double), 2) AS value FROM {t} AS t WHERE t.period = '{w}'{seg()}",
    "calendar": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}(t.{m}) AS value FROM {t} AS t JOIN main.ref.calendar d ON t.order_date = d.dt WHERE d.period = '{w}'{seg()}",
    "nested": lambda agg, m, t, w, a, b, seg: f"SELECT value FROM (SELECT {agg}(x.{m}) AS value FROM (SELECT * FROM {t} t WHERE NOT (t.order_date < {a} OR t.order_date >= {b})) x WHERE 1 = 1{seg('x.')}) z",
    "case": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}(CASE WHEN t.order_date >= {a} AND t.order_date < {b} THEN t.{m} END) AS value FROM {t} t WHERE true{seg()}",
    "filter": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}(t.{m}) FILTER (WHERE t.period = '{w}') AS value FROM {t} t WHERE true{seg()}",
    "parameter": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}(t.{m}) AS value FROM {t} t WHERE t.order_date >= :start AND t.order_date < :end{seg()}",
    "unknown_function": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}(t.{m}) AS value FROM {t} t WHERE in_period(t.order_date, '{w}'){seg()}",
    "flag": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}(t.{m}) AS value FROM {t} t WHERE t.is_{w} = true{seg()}",
    "cycle": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}(t.{m}) AS value FROM {t} t WHERE t.reporting_cycle = '{w}'{seg()}",
    "calendar_flag": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}(t.{m}) AS value FROM {t} t JOIN main.ref.calendar d ON t.order_date = d.dt WHERE d.is_{w}{seg()}",
    "offset": lambda agg, m, t, w, a, b, seg: f"SELECT {agg}(t.{m}) AS value FROM {t} t WHERE t.{w.split('_')[-1]}_offset = -1{seg()}",
    "statement_lost": lambda **kw: None,
}
WORDS = {
    "date_first": lambda text: "As of 2026-03-31, " + text[0].lower() + text[1:],
    "count_first": lambda text: "In 12 regions, " + text[0].lower() + text[1:],
    "change_after": lambda text: text.rstrip(".") + ", up 3.4% from the period before.",
    "bold_and_source": lambda text: text.replace(" was ", " was **").rstrip(".") + "**. Source: table 7, refreshed 2 hours ago.",
    "colon": lambda text: text.replace(" was ", ": ").rstrip("."),
}


def verdicts(reruns) -> dict:
    w = World(reruns=reruns, investigate=True)
    return {c["turn_id"]: (v["verdict"], v["sub_cause"], c["state"]) for c, _, v in w.labelled()}


@pytest.fixture(scope="module", params=[False, True] if DEEP else [False], ids=lambda r: "reruns" if r else "no reruns")
def plain(request):
    return request.param, verdicts(request.param)


def unchanged(before: dict, after: dict) -> tuple[int, int]:
    """(same, handed to a person). Anything else fails."""
    same = held = 0
    assert before.keys() == after.keys() and len(before) >= 30
    for turn, (verdict, cause, _) in before.items():
        if after[turn][:2] == (verdict, cause):
            same += 1
        else:      # another cause may be put to a person as a guess; it may not be decided
            assert after[turn][0] == "unresolved" or after[turn][2] == "review", (turn, verdict, cause, after[turn])
            held += 1
    return same, held


@pytest.mark.parametrize("name", STYLES if DEEP else ["dates", "alias", "short_name", "parameter", "flag", "calendar_flag"])
def test_a_statement_written_another_way_changes_no_verdict(plain, monkeypatch, name):
    reruns, before = plain
    monkeypatch.setattr(W, "sql_for", style(STYLES[name]))
    same, held = unchanged(before, verdicts(reruns))
    print(f"{name}: {same} the same, {held} to a person")


@pytest.mark.parametrize("name", WORDS if DEEP else ["date_first", "change_after"])
def test_an_answer_worded_another_way_changes_no_verdict(plain, monkeypatch, name):
    reruns, before = plain
    kept = W.genie_answer
    monkeypatch.setattr(W, "genie_answer", lambda *a, **kw: (lambda r: {**r, "text": WORDS[name](r["text"])} if r.get("value") is not None and " was " in r["text"] else r)(kept(*a, **kw)))
    same, held = unchanged(before, verdicts(reruns))
    print(f"{name}: {same} the same, {held} to a person")
