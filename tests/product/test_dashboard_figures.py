"""The workspace dashboard says what its titles say: held against the rows, not only run."""
import random
import re

from core import util
from dashboards import build
from product import stores


def _run(s, name):
    query = build.sql(name, "A").replace("A.", "").replace("= false", "= 0")
    return [dict(zip(build._columns(build.QUERIES[name][1]), r.values() if isinstance(r, dict) else r)) for r in s._run(query, [])]


def test_least_trusted_shows_each_asset_once_as_it_stands_now():
    s, rng, last = stores.empty(), random.Random(2), {}
    for day in range(5, 0, -1):         # trust is computed every night and every night is kept
        for i in range(8):
            row = {"asset": f"main.a.t{i}", "asset_type": "table", "domain": "finance", "trust": round(rng.random(), 3), "low": 0.0, "high": 1.0, "volume": 5, "trend": 0.0, "computed_at": util.ago(days=day)}
            s.insert("asset_trust", row)
            last[row["asset"]] = row["trust"]
    got = _run(s, "least_trusted_assets")
    assert {r["asset"]: r["trust"] for r in got} == last and len(got) == 8 and [r["trust"] for r in got] == sorted(last.values())


def test_the_counts_are_those_of_the_rows():
    s = stores.empty()
    rows = stores.fill(s, 150, random.Random(4))
    count = lambda it: {k: list(it).count(k) for k in set(it)}       # noqa: E731
    real = [c for c in rows["cases"] if not c["planted"]]
    assert {r["state"]: r["cases"] for r in _run(s, "cases_by_state")} == count([c["state"] for c in real])
    assert {r["sub_cause"]: r["cases"] for r in _run(s, "ai_wrong_sub_causes")} == count([c["sub_cause"] for c in real if c["cause"] == "ai_wrong"])
    assert {(r["type"], r["state"]): r["fixes"] for r in _run(s, "fixes_by_state")} == count([(f["type"], f["state"]) for f in rows["fixes"]])
    assert {(r["mode"], r["decision"]): r["approvals"] for r in _run(s, "approvals_by_mode")} == count([(a["mode"], a["decision"]) for a in rows["approvals"]])


def test_a_title_names_the_step_it_is_drawn_in():
    for name, (title, query, *_rest) in build.QUERIES.items():
        assert ("per day" in title) == bool(re.search(r"AS DATE\) AS day", query)) and "week" not in title, name
