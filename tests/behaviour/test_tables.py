"""core/store.py against a plain list of rows: what a condition finds, in which order, in pieces or whole, and what is sent again."""
import random
from datetime import datetime, timedelta, timezone

import pytest

from core import store as S, util
from core.store import SqliteStore, StoreError, StoreUnavailable, WriteConflict
from tests.behaviour.desk import START, Board

T = "work"


def fresh(rng=None, n=40):
    util.set_now(START)
    s = SqliteStore(":memory:")
    s.ensure_schema()
    rows = []
    for k in range(n if rng else 0):
        rows.append({**dict.fromkeys(S.TABLES[T]["columns"]), "work_id": f"w{k:02d}", "kind": rng.choice(["advance", "bench", None]), "state": rng.choice(["queued", "dead", "done"]), "priority": rng.choice([None, 0.5, 1.0, 2.5]), "attempts": rng.choice([None, 0, 1, 2]), "not_before": rng.choice([None, util.ago(minutes=5), util.iso(), util.iso(START + timedelta(minutes=5))])})
    s.insert(T, rows)
    return s, rows


TEST = {"=": lambda a, b: a == b, "!=": lambda a, b: a != b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "in": lambda a, b: a in b}


def meets(row, where):
    for c, cond in where.items():
        op, want = cond if isinstance(cond, tuple) else ("=", cond)
        have = row[c]
        if want is None:
            ok = (have is None) is (op != "!=")
        elif op == "due":
            ok = have is None or have <= want
        elif op == "like":
            ok = have is not None and have.startswith(want[:-1])
        else:
            ok = have is not None and TEST[op](have, want)
        if not ok:
            return False
    return True


CONDITIONS = [{}, {"state": "queued"}, {"state": ("!=", "done")}, {"kind": None}, {"kind": ("!=", None)}, {"kind": ("=", None)}, {"priority": (">", 0.5), "state": "dead"}, {"priority": (">=", 1.0)}, {"priority": ("<", 1)}, {"attempts": ("<=", 1)}, {"not_before": ("due", START)}, {"kind": ("like", "adv%")}, {"state": ("in", ["dead", "done"])}, {"state": ("in", [])}, {"work_id": ("in", [f"w{k:02d}" for k in range(3, 30)]), "state": "queued"}]


@pytest.mark.parametrize("pieces", [500, 4])
def test_reading_is_filtering_ordering_and_cutting_a_list(pieces):
    rng = random.Random(pieces)
    s, rows = fresh(rng)
    s.max_in = pieces
    first = lambda v: (v is not None, v if v is not None else 0)  # noqa: E731
    for where in CONDITIONS:
        plain = {c: (x[0], util.iso(x[1])) if isinstance(x, tuple) and x[0] == "due" else x for c, x in where.items()}
        want = [r for r in rows if meets(r, plain)]
        by_id = lambda xs: sorted(xs, key=lambda r: r["work_id"])  # noqa: E731
        assert by_id(s.select(T, where)) == want and s.count(T, where) == len(want), where
        order = sorted(sorted(want, key=lambda r: r["work_id"], reverse=True), key=lambda r: first(r["priority"]))
        assert s.select(T, where, order="priority, work_id desc") == order and s.select(T, where, order="priority asc,work_id DESC", limit=3, offset=2, columns=["work_id"]) == [{"work_id": r["work_id"]} for r in order[2:5]] and s.select(T, where, order="priority, work_id desc", limit=4) == order[:4]
        assert s.total(T, "priority", where) == pytest.approx(sum(r["priority"] or 0 for r in want))
        figures = {"low": ("min", "priority"), "high": ("max", "priority"), "sum": ("sum", "attempts"), "kinds": ("distinct", "kind")}
        got = {(g["state"],): g for g in s.group(T, ["state"], figures, where)}
        for state in {r["state"] for r in want} | {k[0] for k in got}:
            mine, known = [r for r in want if r["state"] == state], lambda c: [r[c] for r in want if r["state"] == state and r[c] is not None]  # noqa: B023
            assert got[(state,)] == {"state": state, "n": len(mine), "low": min(known("priority"), default=None), "high": max(known("priority"), default=None), "sum": sum(known("attempts")) if known("attempts") else None, "kinds": len(set(known("kind")))}, (where, state)
    assert s.group(T, ["day"]) == [{"day": None, "n": 40}]


@pytest.mark.parametrize("pieces", [500, 4])
def test_changing_rows_changes_those_rows(pieces):
    rng = random.Random(pieces + 1)
    for where in CONDITIONS:
        s, rows = fresh(rng)
        s.max_in = pieces
        plain = {c: (x[0], util.iso(x[1])) if isinstance(x, tuple) and x[0] == "due" else x for c, x in where.items()}
        hit = [r["work_id"] for r in rows if meets(r, plain)]
        assert s.update(T, where, {"error": "E", "attempts": 7}) == len(hit)
        assert {r["work_id"]: (r["error"], r["attempts"]) for r in s.select(T)} == {r["work_id"]: ("E", 7) if r["work_id"] in hit else (None, r["attempts"]) for r in rows}
        other, rows = fresh(rng)
        other.max_in, hit = pieces, {r["work_id"] for r in rows if meets(r, plain)}
        if where:
            other.delete(T, where)
            assert {r["work_id"] for r in other.select(T)} == {r["work_id"] for r in rows} - hit, where
        else:
            with pytest.raises(StoreError):
                other.delete(T, where)


def test_a_day_is_cut_from_the_time():
    b = Board()
    for day in (1, 1, 2):
        b.add("alerts", kind="k", time=f"2026-11-0{day}T23:59:00.000Z")
    assert sorted((g["day"], g["n"]) for g in b.store.group("alerts", ["day"])) == [("2026-11-01", 2), ("2026-11-02", 1)] and b.store.group("alerts", [], {"first": ("min", "time")}) == [{"n": 3, "first": "2026-11-01T23:59:00.000Z"}]


@pytest.mark.parametrize("call", [lambda s: s.select(T, {"zz": 1}), lambda s: s.select(T, {"state": ("~", 1)}), lambda s: s.select(T, order="zz"), lambda s: s.select(T, order="state up"), lambda s: s.insert(T, {"work_id": "a", "zz": 1}), lambda s: s.update(T, {}, {"zz": 1}), lambda s: s.total(T, "state"), lambda s: s.total(T, "zz"), lambda s: s.group(T, ["zz"]), lambda s: s.group(T, ["state"], {"a": ("avg", "priority")}), lambda s: s.group(T, ["state"], {"a": ("sum", "zz")}),
                                  lambda s: s.update("activity_log", {}, {"actor": "x"}), lambda s: s.claim("activity_log", {"actor": "x"}, {"actor": "y"}, "subject"), lambda s: s.claim(T, {"work_id": "a"}, {"state": "b"}, "lease_owner"), lambda s: s.claim(T, {"state": "a"}, {"state": "b", "zz": 1}, "lease_owner"), lambda s: s.claim(T, {"state": ("in", [str(k) for k in range(501)])}, {"state": "b"}, "lease_owner"), lambda s: s.copy_out("No!", [T])])
def test_what_is_refused(call):
    s, _ = fresh(random.Random(1), 3)
    with pytest.raises(StoreError):
        call(s)
    assert s.count(T) == 3


def test_every_kind_of_value_comes_back():
    b = Board()
    b.add("fixes", fix_id="f", undo={"a": [1, None, float("nan")], "b": "é"}, created_at=datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)), b.add("alerts", alert_id="a", seen=1), b.add("alerts", alert_id="b", seen=0), b.add(T, work_id="w", attempts=True, priority="2.5", error=7), b.add(T, work_id="v", priority=float("inf"))
    f, w = b.store.get("fixes", "f"), b.store.get(T, "w")
    assert f["undo"] == {"a": [1, None, None], "b": "é"} and f["created_at"] == "2026-01-02T03:04:00.000Z" and b.store.get("alerts", "a")["seen"] is True and b.store.get("alerts", "b")["seen"] is False and (w["attempts"], w["priority"], w["error"]) == (1, 2.5, "7") and b.store.get(T, "v")["priority"] is None and b.store.get(T, "nobody") is None


def test_many_rows_go_in_batches_and_absent_ones_only_once():
    s, _ = fresh()
    n = s.statements
    assert s.insert(T, [{"work_id": f"a{k}"} for k in range(450)]) == 450 and s.statements - n == 3 and s.count(T) == 450 and s.insert(T, []) == 0
    s.max_params = 2 * len(S.TABLES[T]["columns"])
    n = s.statements
    s.insert_absent(T, [{"work_id": f"a{k}", "state": "new"} for k in range(448, 453)])
    assert s.statements - n == 3 and s.count(T) == 453 and s.count(T, {"state": "new"}) == 3
    s.max_params = 1
    assert s.insert(T, [{"work_id": "b1"}, {"work_id": "b2"}]) == 2, "never fewer than one row at a time"


# ---- a connection that breaks ----------------------------------------------------------------------------------------
class Breaks:
    """Every statement meets the next of these: None goes through, an error is raised instead, `("after", error)` once it was done."""
    def __init__(self, s, monkeypatch, *plan):
        self.plan, self.sent, self.slept, run = list(plan), [], [], s._run
        monkeypatch.setattr(S.time, "sleep", self.slept.append)

        def send(sql, params):
            self.sent.append(sql.split()[0])
            e = self.plan.pop(0) if self.plan else None
            if isinstance(e, tuple):
                run(sql, params)
                e = e[1]
            if e:
                raise e
            return run(sql, params)
        monkeypatch.setattr(s, "_run", send)


AWAY, GONE = StoreUnavailable("away"), StoreUnavailable("lost", maybe_applied=True)


def test_a_short_break_is_waited_out(monkeypatch):
    s, _ = fresh(random.Random(2), 5)
    x = Breaks(s, monkeypatch, AWAY, ConnectionError("reset"))
    assert s.count(T) == 5 and len(x.slept) == 2 and 0.1 <= x.slept[0] <= 0.2 and 0.6 <= x.slept[1] <= 1.2
    x.plan = [AWAY] * 3
    with pytest.raises(StoreUnavailable) as e:
        s.count(T)
    assert str(e.value) == "away" and e.value.maybe_applied is False and len(x.sent) == 6
    x.plan = [GONE, AWAY, TimeoutError("private text")]
    with pytest.raises(StoreUnavailable) as e:
        s.update(T, {}, {"state": "x"})
    assert str(e.value) == "TimeoutError" and e.value.maybe_applied is True
    x.plan = [WriteConflict("c")] * 2
    assert s.update(T, {}, {"state": "y"}) == 5
    x.plan, n = [WriteConflict("c")] * 3, len(x.sent)
    with pytest.raises(WriteConflict):
        s.update(T, {}, {"state": "z"})
    assert len(x.sent) == n + 3
    x.plan, n = [ValueError("no")], len(x.sent)
    with pytest.raises(ValueError):
        s.count(T)
    assert len(x.sent) == n + 1


def test_rows_whose_reply_was_lost_are_not_there_twice(monkeypatch):
    s, _ = fresh()
    Breaks(s, monkeypatch, ("after", GONE))
    assert s.insert(T, [{"work_id": "a"}, {"work_id": "b"}]) == 2 and s.count(T) == 2


def claim(s, **kw):
    return s.claim(T, {"work_id": "w00", "state": "queued"}, {"state": "leased", **kw}, "lease_owner")


@pytest.fixture
def one(monkeypatch):
    s, _ = fresh()
    s.insert(T, {"work_id": "w00", "state": "queued"}), s.insert(T, {"work_id": "w01", "state": "queued"})
    return s, lambda *plan: Breaks(s, monkeypatch, *plan)


def test_of_two_callers_one_moves_the_row(one):
    s, _ = one
    assert claim(s, lease_owner="me") and not claim(s, lease_owner="you") and s.get(T, "w00")["lease_owner"] == "me" and s.get(T, "w01")["state"] == "queued"
    s.update(T, {}, {"state": "queued"})
    assert claim(s) and s.get(T, "w00")["lease_owner"].startswith("tok")


@pytest.mark.parametrize("plan, won, sent", [((("after", GONE),), True, 2), ((GONE,), True, 4), ((AWAY,), True, 2), ((AWAY,) * 3, True, 4), ((WriteConflict("c"),), True, 3), ((ConnectionError("connection reset"),), True, 4)])
def test_a_claim_over_a_bad_line(one, plan, won, sent):
    s, breaks = one
    x = breaks(*plan)
    assert claim(s, lease_owner="me") is won and len(x.sent) == sent and s.get(T, "w00")["lease_owner"] == "me"


def test_a_claim_that_is_lost_or_cannot_be_made(one):
    s, breaks = one
    x = breaks(*[AWAY] * 4)
    with pytest.raises(StoreUnavailable):
        claim(s)
    assert len(x.sent) == 4
    x.plan = [WriteConflict("c"), None] * 4
    with pytest.raises(WriteConflict):
        claim(s)
    assert len(x.sent) == 4 + 7 and s.get(T, "w00")["state"] == "queued"
    x.plan, n = [ValueError("no")], len(x.sent)
    with pytest.raises(ValueError):
        claim(s)
    assert len(x.sent) == n + 1
    x.plan = [GONE, None, None] * 4
    assert claim(s) is False, "four tries whose replies were all lost and none landed"
    s.update(T, {"work_id": "w00"}, {"state": "done"})
    for error, statements in ((WriteConflict("c"), 2), (GONE, 3)):
        x.plan, n = [error], len(x.sent)
        assert claim(s) is False and len(x.sent) - n == statements


@pytest.mark.parametrize("exc, is_conflict, is_lost, maybe", [(WriteConflict("x"), True, False, False), (RuntimeError("[DELTA_CONCURRENT_APPEND] try again"), True, False, False), (RuntimeError("ConcurrentDeleteRead"), True, False, False), (RuntimeError("no such table"), False, False, False), (ConnectionError("x"), False, True, True), (TimeoutError(), False, True, True), (RuntimeError("Session expired"), False, True, True), (RuntimeError("Broken pipe"), False, True, True),
                                                          (AWAY, False, True, False), (GONE, False, True, True), (type("OperationalError", (Exception,), {})("x"), False, True, True), (type("Sub", (type("OperationalError", (Exception,), {}),), {})("database is locked"), True, True, False)])
def test_what_an_error_means(exc, is_conflict, is_lost, maybe):
    assert (S.conflict(exc), S._lost_connection(exc), S._reply_lost(exc)) == (is_conflict, is_lost, maybe)


# ---- rows that wait, and settings that are remembered --------------------------------------------------------------------------
def test_calls_wait_until_something_else_is_written_or_they_are_read():
    s, _ = fresh()
    spend = lambda k, **kw: s.insert("spend", {"spend_id": f"s{k}", "day": "d", "amount": 1.5, **kw})  # noqa: E731
    with s.gathering():
        n = s.statements
        assert spend(1) == 1 and spend(2) == 1 and s.statements == n
        with s.gathering():
            spend(3)
        assert s.statements == n, "the outer one goes on"
        s.insert(T, {"work_id": "a"})
        assert s.statements == n + 2
        spend(4), s.insert("reruns", {"rerun_id": "r1"})
        assert s.count("spend") == 4 and s.count("reruns") == 1
        n = s.statements
        for k in range(10, 69):
            spend(k)
        assert s.statements == n
        spend(69)
        assert s.statements == n + 1, "sixty go out together"
        spend(70)
    assert s.count("spend") == 65
    with pytest.raises(KeyError):
        with s.gathering():
            spend(80)
            raise KeyError
    assert s.count("spend") == 66
    n = s.statements
    spend(81)
    assert s.statements == n + 1


def test_a_total_is_kept_up_by_its_own_thread(monkeypatch):
    s, _ = fresh()
    now = [1000.0]
    monkeypatch.setattr(S.time, "time", lambda: now[0])
    add = lambda k, day, amount: s.insert("spend", {"spend_id": k, "day": day, "amount": amount})  # noqa: E731
    add("a", "d1", 2.0)
    with s.gathering():
        assert s.total("spend", "amount", {"day": "d1"}) == 2
        add("b", "d1", 3.0), add("c", "d2", 50.0), add("d", "d1", None)
        n = s.statements
        assert s.total("spend", "amount", {"day": "d1"}) == 5 and s.statements == n
        s._run("INSERT INTO spend (spend_id, day, amount) VALUES ('x', 'd1', 100)", [])
        now[0] += 19.9
        assert s.total("spend", "amount", {"day": "d1"}) == 5
        now[0] += 0.1
        assert s.total("spend", "amount", {"day": "d1"}) == 105 and s.total("spend", "amount") == 155
    assert s.total("spend", "amount", {"day": ("in", ["d1", "d2"])}) == 155


def test_rows_that_could_not_be_sent_go_with_the_next(monkeypatch):
    s, _ = fresh()
    with s.gathering():
        s.insert("spend", {"spend_id": "a", "amount": 1.0}), s.insert("reruns", {"rerun_id": "r"}), s.insert("spend", {"spend_id": "b", "amount": 1.0})
        x = Breaks(s, monkeypatch, *[("after", GONE)] * 3)
        with pytest.raises(StoreUnavailable):
            s.insert(T, {"work_id": "w"})
        x.plan = []
        s.insert(T, {"work_id": "w"})
    assert (s.count("spend"), s.count("reruns"), s.count(T)) == (2, 1, 1)


def test_a_setting_is_read_again_after_three_seconds_or_a_write(monkeypatch):
    s, _ = fresh()
    now = [1000.0]
    monkeypatch.setattr(S.time, "time", lambda: now[0])
    s.insert("settings", {"key": "k", "value": {"a": 1}})
    first = s.get("settings", "k")
    first["value"]["a"] = 9
    n = s.statements
    assert s.get("settings", "k")["value"] == {"a": 1} and s.get("settings", "k")["value"] == {"a": 1} and s.statements == n, "what one reader does to it is its own"
    s._run("UPDATE settings SET value = '{\"a\": 2}'", [])
    now[0] += s.SETTINGS_TTL - 0.1
    assert s.get("settings", "k")["value"] == {"a": 1}
    now[0] += 0.1
    assert s.get("settings", "k")["value"] == {"a": 2}
    s.update("settings", {"key": "k"}, {"value": {"a": 3}})
    assert s.get("settings", "k")["value"] == {"a": 3} and s.get("settings", "none") is None


def add_one(s, by="me", **kw):
    return s.update_setting("n", lambda v: (v or 0) + 1, by, **kw)


def test_a_setting_is_changed_from_its_present_value(monkeypatch):
    s, _ = fresh()
    assert [add_one(s), add_one(s, "you"), add_one(s)] == [1, 2, 3]
    row = s.get("settings", "n")
    assert (row["value"], row["updated_by"], row["version"], row["updated_at"]) == (3, "me", 3, util.iso())

    def raced(v, left=[2]):  # noqa: B006
        if left[0]:
            left[0] -= 1
            s._run("UPDATE settings SET value = value + 10, version = version + 1", [])
        return v + 1
    assert s.update_setting("n", raced, "me") == 24 and s.get("settings", "n")["version"] == 6
    x = Breaks(s, monkeypatch)
    for plan, sent in (([None, WriteConflict("c")], 4), ([None, ("after", GONE)], 3), ([None, GONE], 5), ([None, ConnectionError("connection reset")], 5), ([None, AWAY], 4), ([None, AWAY, None, AWAY], 6)):
        before, n, x.plan = s.get("settings", "n")["value"], len(x.sent), plan
        assert add_one(s) == before + 1 == s.get("settings", "n")["value"] and len(x.sent) - n - 1 == sent, sent
    x.plan = [None, AWAY] * 3
    with pytest.raises(StoreUnavailable):
        add_one(s)
    for tries in (1, 3):
        x.plan = [None, WriteConflict("c")] * tries
        with pytest.raises(WriteConflict):
            add_one(s, tries=tries)
        assert x.plan == []
    x.plan = [None, ValueError("no")]
    with pytest.raises(ValueError):
        add_one(s)

    def stop(v):
        raise KeyError
    with pytest.raises(KeyError):
        s.update_setting("n", stop, "me")
    value = s.update_setting("new", lambda v: {"was": v}, "me")
    assert value == {"was": None} and s.get("settings", "new")["version"] == 1


def test_whole_rows_are_replaced():
    s, _ = fresh()
    s.upsert(T, {"work_id": "a", "state": "x", "error": "e"}), s.upsert(T, {"work_id": "a", "state": "y"})
    assert (s.get(T, "a")["state"], s.get(T, "a")["error"]) == ("y", "e")
    n = s.statements
    assert s.upsert_many(T, [{"work_id": "a", "state": "1"}, {"work_id": "b"}, {"work_id": "a", "state": "z"}]) == 2 and s.statements == n + 1 and (s.get(T, "a")["state"], s.get(T, "a")["error"]) == ("z", None) and s.count(T) == 2
    s.max_params, n = 2 * len(S.TABLES[T]["columns"]), s.statements
    assert s.upsert_many(T, [{"work_id": str(k)} for k in range(5)]) == 5 and s.statements == n + 3
    for call in (lambda: s.upsert_many("activity_log", [{"activity_id": "x"}]), lambda: s.delete("activity_log", {"actor": "x"})):
        with pytest.raises(StoreError):
            call()


def test_a_source_is_read_from_a_moment_on():
    b = Board()
    for m in (30, 10, 20):
        b.add("alerts", alert_id=f"a{m}", time=util.iso(START + timedelta(minutes=m)))
    ids = lambda **kw: [r["alert_id"] for r in b.store.read_source("alerts", **kw)]  # noqa: E731
    assert ids(time_column="time") == ["a10", "a20", "a30"] and ids(time_column="time", since=util.iso(START + timedelta(minutes=10))) == ["a20", "a30"] and ids(time_column="time", limit=2) == ["a10", "a20"] and sorted(ids()) == ["a10", "a20", "a30"] and len(ids(since=util.iso(START + timedelta(minutes=10)))) == 3 and b.store.count_source("alerts") == 3 and len(ids(time_column="detail.at")) == 3
    for call in (lambda: ids(time_column="detail.at", since=util.iso()), lambda: b.store.read_source("a b"), lambda: b.store.count_source("a b")):
        with pytest.raises(StoreError):
            call()


# ---- copies, and a schema that grew ------------------------------------------------------------------------------------------------
def test_a_copy_and_back():
    b = Board()
    case, entry = b.case("open"), b.add("activity_log", action="x", subject="1")
    b.store.copy_out("abc123", ["cases", "activity_log"])
    assert b.store.copies() == {"abc123": ["activity_log", "cases"]} and b.store.copy_count("abc123", "cases") == 1 and b.store.copy_rows("abc123", "cases") == [case]
    b.store.update("cases", {"case_id": case["case_id"]}, {"state": "close"}), b.case("open"), b.add("activity_log", action="y", subject="2"), b.store._run("DELETE FROM activity_log WHERE subject = '1'", [])
    b.store.copy_back("abc123", "cases"), b.store.copy_back("abc123", "activity_log")
    assert b.store.select("cases") == [case] and {a["subject"] for a in b.store.select("activity_log")} == {"1", "2"} and b.store.get("activity_log", entry["activity_id"]) == entry, "a log only gains what it lost"
    b.store.copy_add("abc123", "cases", {"case_id": "more", "state": "open"})
    assert b.store.copy_count("abc123", "cases") == 2
    b.store.copy_drop("abc123", ["cases"])
    assert b.store.copies() == {"abc123": ["activity_log"]}


def test_a_column_that_newer_code_expects_is_added():
    s, _ = fresh(random.Random(3), 4)
    assert s.ensure_schema() == []
    s._run(f"ALTER TABLE {T} DROP COLUMN waiting_on", [])
    assert s.ensure_schema() == [f"{T}.waiting_on"] and s.count(T, {"waiting_on": None}) == 4 and s.ensure_schema() == []


@pytest.mark.parametrize("name, fine", [("t", True), ("s.t", True), ("c.s.t", True), ("`my cat`.s.t", True), ("a.b.c.d", False), ("s.t; DROP", False), ("", False), (None, False), ("1t", False), ("s..t", False), ("`a``b`", False), ("s.t\n", False)])
def test_where_a_source_may_be(name, fine):
    if fine:
        assert S.check_location(name) == name
    else:
        with pytest.raises(StoreError):
            S.check_location(name)


def test_the_overview_counts_each_day():
    b = Board()
    for k, (domain, status, cited, sat, thumb, tier) in enumerate([("sales", "ok", ["t"], 0.7, "up", 2), ("sales", "ok", [], 0.69, "down", 3), ("sales", None, ["t"], None, "up", 1), ("hr", "error", ["t"], 0.1, None, None), ("sales", "ok", None, None, None, None)]):
        b.add("turns_redacted", turn_id=f"t{k}", domain=domain, status=status, cited_assets=cited, time=util.iso())
        if sat is not None:
            b.add("scores", turn_id=f"t{k}", satisfaction=sat)
        if thumb:
            b.add("signals", turn_id=f"t{k}", thumb=thumb, impact_tier=tier)
    b.add("turns_redacted", turn_id="old", domain="sales", status="ok", cited_assets=["t"], time=util.ago(days=3))
    hr, sales = sorted(b.store.turn_figures(util.ago(days=1)), key=lambda r: r["domain"])
    assert sales == {"day": "2026-11-02", "domain": "sales", "n": 4, "satisfaction": pytest.approx(1.39), "scored": 2, "trusted": 1, "up": 2, "down": 1, "valued": 1, "unanswered": 3} and (hr["n"], hr["unanswered"], hr["trusted"], hr["up"]) == (1, 1, 0, 0) and len(b.store.turn_figures(util.ago(days=4))) == 3
