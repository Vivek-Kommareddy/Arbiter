"""Figures counted by the database must be the figures one gets by reading the rows, for the store as it is and for the
store as somebody sees it who may not know every verdict."""
import os
import random
from collections import Counter

import pytest

from core import privacy, util
from core.store import SqliteStore, StoreError

DEEP = os.environ.get("ARBITER_DEEP") == "1"
SUBJECTS = ["claims", "finance", "tiny", "rare", None]


def board(seed: int) -> SqliteStore:
    """A small organisation in which some subjects never reach five people, some reach them late, some questions are past
    retention, and some cases were given another subject than their question had."""
    r, s = random.Random(seed), SqliteStore(":memory:")
    s.ensure_schema()
    crowd = {d: r.choice([2, 4, 5, 6, 30]) for d in SUBJECTS}
    turns, cases, verdicts, fixes, log = [], [], [], [], []
    for i in range(60):
        d = r.choice(SUBJECTS)
        at = util.ago(hours=r.randint(0, 24 * 60))
        turns.append({"turn_id": f"t{i}", "time": at, "domain": d, "person_hash": r.choice([None] + [f"p{d}{n}" for n in range(crowd[d])] * 9), "status": r.choice(["ok", "ok", "error", None]),
                      "cited_assets": r.choice([["main.a.b"], [], None]), "question": "What was revenue?"})
        if i % 3 == 0:
            c = f"case_{i}"
            cases.append({"case_id": c, "turn_id": r.choice([f"t{i}", f"t{i}", f"t{i}", f"sentinel_{i}", None]), "state": r.choice(["learn", "review", "act", "close"]), "cause": r.choice(["ai_wrong", "belief_wrong"]),
                          "domain": r.choice([d, d, d, *SUBJECTS]), "opened_at": r.choice([at, util.ago(hours=1)]), "updated_at": at, "planted": r.random() < .1, "trigger": "thumb_down"})
            verdicts.append({"verdict_id": f"v{i}", "case_id": c, "verdict": cases[-1]["cause"], "superseded": r.random() < .2, "confidence": r.random(), "created_at": at})
            fixes.append({"fix_id": f"fix_{i}", "case_id": c, "type": "reply", "state": r.choice(["awaiting_approval", "confirmed"]), "created_at": at})
            log += [{"activity_id": f"a{i}{k}", "time": at, "actor": "x", "action": a, "subject": sub, "detail": det, "cost": .5}
                    for k, (a, sub, det) in enumerate([("case.opened", c, {}), ("verdict.issued", c, {}), ("fix.submitted", f"fix_{i}", {}), ("note", "", {"case_id": c}), ("alert", "", {})])]
    gone = {f"t{i}" for i in r.sample(range(60), 8)}
    s.insert("turns_redacted", [t for t in turns if t["turn_id"] not in gone])
    s.insert("scores", [{"turn_id": t["turn_id"], "satisfaction": r.random()} for t in turns if r.random() < .8])
    s.insert("signals", [{"turn_id": t["turn_id"], "thumb": r.choice(["up", "down", None]), "impact_tier": r.choice([None, 0, 1, 2, 3])} for t in turns if r.random() < .8])
    for table, rows in (("cases", cases), ("verdicts", verdicts), ("fixes", fixes), ("activity_log", log)):
        s.insert(table, rows)
    return s


def small_by_hand(s, roles) -> set[str]:
    """The rule of core/privacy.py, asked about every case one by one."""
    gate = privacy.Gate(s, {"roles": roles})
    return {c["case_id"] for c in s.select("cases") if gate.small(c["case_id"])}


def counted(rows, by):
    return Counter(tuple(r[b] for b in by) for r in rows)


def test_figures_from_the_database_are_the_figures_of_the_rows():
    """Each board is another organisation; every board is asked 5 questions in 3 views."""
    hidden = boards = 0
    for seed in range(400 if DEEP else 40):
        s = board(seed)
        for roles in ([], ["reviewer"], ["approver"]):
            gate = privacy.Gate(s, {"roles": roles})
            closed = set(gate.closed_cases())
            assert closed == small_by_hand(s, roles), (seed, roles)
            assert set(privacy.Gate(s, {"roles": roles}).closed_cases({"domain": "claims"})) == {c["case_id"] for c in s.select("cases", {"domain": "claims"})} & closed
            hidden, boards = hidden + bool(closed), boards + 1
            view = gate.view()
            for table, by, where in (("cases", ["state", "trigger", "planted", "domain"], None), ("cases", ["state"], {"state": "learn"}), ("verdicts", ["verdict", "superseded"], None),
                                     ("activity_log", ["action"], {"time": (">=", util.ago(days=30))}), ("fixes", ["state"], None)):
                rows = view.select(table, where)
                assert {tuple(g[b] for b in by): g["n"] for g in view.group(table, by, where=where)} == counted(rows, by), (seed, roles, table)
                assert view.count(table, where) == len(rows)
            log = view.select("activity_log")
            assert view.total("activity_log", "cost") == pytest.approx(sum(r["cost"] for r in log))
            assert not {c for c in closed for r in log if r["action"] != "case.opened" and c.removeprefix("case_") in (r["subject"].split("_")[-1], str(r["detail"].get("case_id") or "").removeprefix("case_"))}, "nothing in the log says that a withheld case was settled"
    assert hidden > boards / 4, "the boards must hold cases that are withheld, or this proves nothing"


def test_the_figures_about_questions_are_those_of_the_rows():
    for seed in range(200 if DEEP else 25):
        s, since = board(seed), util.ago(days=30)
        turns = s.select("turns_redacted", {"time": (">=", since)})
        scores, signals = ({r["turn_id"]: r for r in s.select(t)} for t in ("scores", "signals"))
        got = {(r["day"], r["domain"]): r for r in s.turn_figures(since)}
        assert set(got) == {(t["time"][:10], t["domain"]) for t in turns}
        for key, r in got.items():
            mine = [t for t in turns if (t["time"][:10], t["domain"]) == key]
            sat = [scores[t["turn_id"]]["satisfaction"] for t in mine if t["turn_id"] in scores]
            sig = [signals[t["turn_id"]] for t in mine if t["turn_id"] in signals]
            assert (r["n"], r["scored"], r["trusted"]) == (len(mine), len(sat), sum(x >= 0.7 for x in sat)) and r["satisfaction"] == pytest.approx(sum(sat))
            assert (r["up"], r["down"]) == tuple(sum(g["thumb"] == k for g in sig) for k in ("up", "down")) and r["valued"] == sum(g["thumb"] == "up" and (g["impact_tier"] or 0) >= 2 for g in sig)
            assert r["unanswered"] == sum(t["status"] != "ok" or not t["cited_assets"] for t in mine)
        people = {r["domain"]: r for r in s.group("turns_redacted", ["domain"], {"people": ("distinct", "person_hash"), "first": ("min", "time")})}
        for d, r in people.items():
            mine = s.select("turns_redacted", {"domain": d})
            assert r["people"] == len({t["person_hash"] for t in mine} - {None}) and r["first"] == min(t["time"] for t in mine)


def test_a_view_counts_by_day_as_the_store_does():
    s = board(3)
    closed = privacy.Gate(s, {"roles": []}).closed_cases()
    view = privacy.View(privacy.Gate(s, {"roles": []}), {"case_none": {}})          # nothing withheld: the two ways must agree
    assert closed and sorted(map(str, view.group("cases", ["day"], {"last": ("max", "opened_at")}))) == sorted(map(str, s.group("cases", ["day"], {"last": ("max", "opened_at")})))


def test_only_columns_and_figures_that_exist_can_be_asked_for():
    s = board(1)
    for by, figures in ((["state; DROP TABLE cases"], None), (["state"], {"x": ("min", "nothing")}), (["state"], {"x": ("median", "priority")})):
        with pytest.raises(StoreError):
            s.group("cases", by, figures)


def test_a_long_list_never_goes_out_in_one_statement(store):
    """On a warehouse a statement carries about 250 values. Closing the text of 300 old cases failed there."""
    store.insert("cases", [{"case_id": f"c{i}", "state": "learn", "priority": 1.0, "search": "q"} for i in range(45)])
    store.max_in, sent, real = 10, [], store._run
    store._run = lambda sql, params: sent.append(len(params)) or real(sql, params)
    ids = ("in", [f"c{i}" for i in range(45)] * 2)
    assert store.update("cases", {"case_id": ids}, {"search": None}) == 45 and store.count("cases", {"case_id": ids}) == 45 and store.total("cases", "priority", {"case_id": ids}) == 45
    assert not store.count("cases", {"search": "q"}) and max(sent) <= 11


def test_figures_over_a_long_list_are_those_of_one_statement():
    """Twenty boards, four ways to group, every kind of figure at once: read in pieces of seven and in one go."""
    asked = {"first": ("min", "opened_at"), "last": ("max", "opened_at"), "subjects": ("distinct", "domain"), "weight": ("sum", "priority"), "states": ("distinct", "state")}
    for seed in range(200 if DEEP else 20):
        s, r = board(seed), random.Random(seed)
        ids = [c["case_id"] for c in s.select("cases")]
        for i in r.sample(ids, 12):
            s.update("cases", {"case_id": i}, {"priority": float(r.randint(1, 9))})         # the others have none: a sum over nothing is nothing, not zero
        for by in ([], ["state"], ["domain", "planted"], ["day"]):
            for where in ({"case_id": ("in", ids + ids[:3])}, {"case_id": ("in", ids[3:]), "domain": ("in", SUBJECTS[:3] * 4)}, {"case_id": ("in", [f"none{i}" for i in range(9)])}):
                s.max_in, sent, real = 500, [], s._run
                whole = s.group("cases", by, asked, where)
                s.max_in, s._run = 7, lambda sql, params: sent.append(len(params)) or real(sql, params)
                pieces = s.group("cases", by, asked, where)
                s._run = real
                key = lambda row: str([row[b] for b in by])  # noqa: E731
                assert sorted(pieces, key=key) == sorted(whole, key=key), (seed, by)
                assert max(sent) <= 14, "two lists, each of seven at most"


def test_a_list_that_can_be_read_only_once_is_read_once(store):
    store.insert("cases", [{"case_id": f"c{i}", "state": "learn", "priority": 1.0} for i in range(5)])
    once = lambda: {"case_id": ("in", (f"c{i}" for i in range(5)))}  # noqa: E731
    assert store.count("cases", once()) == store.total("cases", "priority", once()) == len(store.select("cases", once())) == store.group("cases", [], None, once())[0]["n"] == 5
    assert store.claim("cases", {**once(), "state": "learn"}, {"state": "close"}, "note") and store.update("cases", once(), {"priority": 2.0}) == 5
    store.delete("cases", once())
    assert not store.count("cases")
    with pytest.raises(StoreError, match="may not be split"):
        store.claim("cases", {"case_id": ("in", [str(i) for i in range(store.max_in + 1)]), "state": "learn"}, {"state": "close"}, "note")


def test_the_statements_a_warehouse_gets_are_ones_it_can_read():
    """Nothing here has run on a real workspace (docs/untested.md): the text is parsed as that dialect, no more."""
    import sqlglot

    from core.store import DatabricksStore
    s, sent = DatabricksStore.__new__(DatabricksStore), []
    s.catalog, s.schemas = "main", {"restricted": "arbiter_restricted", "analytics": "arbiter"}
    s._ask = lambda sql, params: sent.append(sql) or []
    s.turn_figures(util.ago(days=30))
    s.group("cases", ["day", "state"], {"last": ("max", "opened_at"), "areas": ("distinct", "domain")}, {"planted": False})
    for sql in sent:
        tree = sqlglot.parse_one(sql, dialect="databricks")
        assert tree.args["group"] and "CONVERT_TIMEZONE('UTC'" in sql and sql.count(":p0") == 1
