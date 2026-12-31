"""Bar criterion 16. Outages of 5 minutes to 12 hours, of one dependency, of all, or of the store, steady and flapping,
while the whole board (46 cases) is worked. No case is set aside, one outage is one alert, the work goes on by itself
and ends as it does without the outage.

Each parameter set below is one input: a different length, set of calls or pattern of failure. ARBITER_DEEP=1 adds the
full grid of 6 lengths x 6 sets of calls and all 81 flapping patterns of 3 services x 3 pauses x 3 failures x 3 lengths.
"""
import itertools

import pytest

from core import approvals, breaker, health, queue, util
from core.platform import Unavailable
from tests.reliability import harness as H

CALLS = {"genie_one": ("ask",), "verifier": ("verify", "recompute", "value_as_of"), "ontology": ("describe", "definitions", "resolve", "certified_route"),
         "table_health": ("asset_health", "history", "lineage", "visibility", "join_max_rows"), "models": ("complete",)}
CALLS["everything"] = tuple(c for calls in list(CALLS.values()) for c in calls)
MINUTES = (5, 45, 90, 240, 480, 720)


def _board(board, when, calls=(), store_down=0, rounds=None, minutes=10):
    """Work the whole board. `when(minutes since the start)` says whether the outage is on. The store's own outage
    begins after `store_down` statements."""
    path, _ = board
    with H.clock():
        store, start = H.copy_of(path), None
        start = util.now()
        out_now = lambda: when((util.now() - start).total_seconds() / 60)  # noqa: E731
        platform = H.platform_for(store, lambda name: name in calls and out_now())
        if store_down:
            real = store._run

            def run(sql, params):
                store.reads += 1
                if store.armed and store.reads > store_down and out_now():
                    from core.store import StoreUnavailable
                    raise StoreUnavailable("injected")
                return real(sql, params)
            store._run = run
            store.armed = True
        out = _drive(store, platform, out_now, rounds or 90, minutes)
        return store, platform, out


def _drive(store, platform, out_now, rounds, minutes):
    from core import pipeline, reconcile
    import collections
    seen = {"sent": collections.Counter(), "dead": set(), "breached": set(), "rounds": 0, "runs": []}
    send = platform._platform.send
    platform.__dict__["delivered"] = seen["sent"]

    def counted(fix, case):
        ref = send(fix, case)
        seen["sent"][fix["fix_id"]] += 1
        return ref
    platform._platform.send = counted
    quiet = 0
    for n in range(rounds):
        try:
            seen["runs"].append(pipeline.run(store, H.BASE, platform, seconds=600))
            if n % 6 == 5:
                reconcile.run(store, H.BASE, platform)
                seen["breached"] |= set(health.check(store, H.BASE)["breached"])
        except Exception as exc:
            seen["runs"].append(type(exc).__name__)
        armed, store.armed = store.armed, False
        seen["dead"] |= {w["subject"] for w in store.select("work", {"state": "dead"})}
        left = store.count("cases", {"state": ("!=", "learn")}) + store.count("fixes", {"state": ("in", ["awaiting_approval", "approved", "sending", "failed", "drafted"])}) \
            + store.count("work", {"state": ("in", ["queued", "leased"])})
        store.armed = armed
        seen["rounds"] = n + 1
        quiet = quiet + 1 if not left and not out_now() else 0
        if quiet > 1:
            break
        if not (store.armed and out_now()):         # nobody can decide anything while the app shows an error page
            H.people(store, platform, [])
        H.later(minutes)
    store.armed = False
    platform._platform.send = send
    return seen


def _answers(store) -> dict:
    return {c["turn_id"]: (c["state"], c["cause"], c["sub_cause"]) for c in store.select("cases")}


@pytest.fixture(scope="module")
def clean(board):
    store, _, out = _board(board, lambda m: False)
    seen = H.state(store, out["sent"])
    seen["answers"] = _answers(store)
    assert store.count("cases") == sum(n for c, n in seen["cases"].items() if c.startswith("learn|")) and seen["alerts"] == {}
    return seen


def _same_end(clean, store, out, alerts, where):
    seen = {**H.state(store, out["sent"]), "answers": _answers(store)}
    want = {**clean, "alerts": alerts}
    diff = H.differences(want, seen)
    assert not diff, f"{where}: {diff}"
    assert not out["dead"], f"{where}: {len(out['dead'])} cases were set aside"
    assert not store.count("activity_log", {"action": "work.dead"}) and all(n == 1 for n in out["sent"].values())


GRID = [(m, w) for m in MINUTES for w in CALLS] if H.DEEP else [(5, "everything"), (45, "genie_one"), (45, "verifier"), (90, "genie_one"), (240, "ontology"), (720, "everything"), (720, "genie_one")]


@pytest.mark.parametrize("minutes,what", GRID)
def test_an_outage_only_delays(board, clean, minutes, what):
    # it begins at once, or in the middle of the second round of work
    began = 0 if what in ("everything", "genie_one") else 5
    store, platform, out = _board(board, lambda m: began <= m < began + minutes, CALLS[what])
    down = {a["subject"] for a in store.select("alerts", {"kind": "dependency_down"})}
    n = store.count("alerts", {"kind": "dependency_down"})
    assert n == len(down), "one outage, one alert"
    if platform.failed and sum(platform.failed.values()) >= 5 * len([c for c in CALLS if c != "everything"]):
        assert n, "an outage that many calls ran into was not reported"
    _same_end(clean, store, out, {"dependency_down": n} if n else {}, f"{what} away for {minutes} minutes")
    assert breaker.status(store) == {} and store.count("work", {"waiting_on": ("!=", None)}) == 0


def test_twelve_hours_of_silence_cost_few_calls(board):
    """While Genie One is away one case tries, and the pauses between tries grow to 15 minutes."""
    store, platform, _ = _board(board, lambda m: m < 720, CALLS["genie_one"])
    assert platform.failed["ask"] <= 5 + 12 * 60 / 10 + 5, platform.failed
    assert store.count("work_runs", {"result": "postponed"}) < 46 * 2 + 80


@pytest.mark.parametrize("minutes", [45, 720] if not H.DEEP else [5, 45, 90, 240, 720])
def test_the_store_itself_goes_away(board, clean, minutes):
    """It goes in the middle of a worker's run, with a case in hand, after 1,500 statements."""
    store, _, out = _board(board, lambda m: m < minutes, store_down=1500)
    assert _answers(store) == clean["answers"] and not out["dead"] and all(n == 1 for n in out["sent"].values())
    # The order of the cases moves, so a case can find that its cause has been fixed meanwhile and need no fix of its own.
    # The only alert is about the time lost: nothing could be written, so nothing else can say that the store was away.
    assert set(H.state(store, out["sent"])["alerts"]) <= {"service_target"}
    assert out["runs"][0].get("store_away") == 1
    assert max(w["attempt"] for w in store.select("work_runs")) <= 2, "an outage of the store costs a case one attempt at most, and only when it outlasts the lease"


FLAPS = list(itertools.product(("genie_one", "verifier", "ontology"), (4, 7, 11), (9, 14, 23), (120, 300, 720)))


@pytest.mark.parametrize("what,up,down,until", FLAPS if H.DEEP else [("verifier", 7, 23, 120), ("genie_one", 11, 9, 720), ("ontology", 4, 14, 300)])
def test_a_flapping_dependency_is_one_outage(board, clean, what, up, down, until):
    store, _, out = _board(board, lambda m: m < until and m % (up + down) < down, CALLS[what], rounds=140)
    n = store.count("alerts", {"kind": "dependency_down"})
    assert n <= 1, f"{n} alerts for one flapping service"
    _same_end(clean, store, out, {"dependency_down": n} if n else {}, f"{what} flapping {down} down, {up} up for {until} minutes")


def test_one_call_probes_a_service_that_was_away(store_with_breaker):
    store, now = store_with_breaker
    for _ in range(5):
        breaker.record("genie_one", False)
    assert not breaker.allow("genie_one") and breaker.status(store)["genie_one"]["state"] == "open"
    H.later(1.1)
    assert breaker.allow("genie_one") and breaker.allow("genie_one"), "the caller that got the test call may finish it"
    got = []
    H_together([lambda: got.append((breaker.use(store), breaker.allow("genie_one"))[1])] * 4)
    assert got == [False] * 4, "nobody else calls while the test call is out"
    breaker.record("genie_one", False)
    assert not breaker.allow("genie_one")
    H.later(1.1)
    assert not breaker.allow("genie_one"), "the pause doubles"
    H.later(1.1)
    assert breaker.allow("genie_one")
    breaker.record("genie_one", True)
    assert breaker.status(store) == {} and breaker.allow("genie_one")
    assert [a["kind"] for a in approvals.alerts(store)] == ["dependency_down"]


def test_a_probe_that_never_reports_is_given_up(store_with_breaker):
    store, _ = store_with_breaker
    for _ in range(5):
        breaker.record("genie_one", False)
    H.later(2)
    H_together([lambda: (breaker.use(store), breaker.allow("genie_one"))])      # a worker that then dies
    assert not breaker.allow("genie_one")
    H.later(breaker.PROBE_MINUTES + 1)
    assert breaker.allow("genie_one")


def H_together(calls):
    import threading
    ts = [threading.Thread(target=c) for c in calls]
    [t.start() for t in ts]
    [t.join() for t in ts]


@pytest.fixture()
def store_with_breaker(store):
    with H.clock():
        breaker.use(store, H.BASE)
        yield store, util.now()


def test_a_case_that_alone_gets_no_answer_waits_longer_each_time_and_is_reported(board):
    """The service answers everybody else, so nothing is wrong with it. The case is never set aside for it."""
    path, expected = board
    with H.clock():
        store = H.copy_of(path)
        case = H.one_case(store, expected, "D1")
        waits = []
        queue.enqueue(store, "advance", case)
        for _ in range(9):
            row = store.get("work", queue.work_id("advance", case))
            store.update("work", {"work_id": row["work_id"]}, {"not_before": None})
            item = queue.claim(store, H.BASE, "w")[0]
            assert item["attempts"] == 1
            assert queue.postpone(store, H.BASE, item, Unavailable("HTTP 504"), 0.0) == "postponed"
            row = store.get("work", item["work_id"])
            waits.append(round((util.parse_ts(row["not_before"]) - util.now()).total_seconds()))
        assert waits == [30, 60, 120, 240, 480, 900, 900, 900, 900] and row["attempts"] == 0 and row["state"] == "queued"
        H.later(60)
        assert "Oldest case waiting to be worked" in health.check(store, H.BASE)["breached"]


def test_health_names_the_service_and_misses_a_target_after_twelve_hours(board):
    path, _ = board
    with H.clock():
        store = H.copy_of(path)
        from core import pipeline
        platform = H.platform_for(store, lambda name: name == "ask")
        for _ in range(30):
            pipeline.run(store, H.BASE, platform)
            H.later(10)
        snap = health.snapshot(store, H.BASE)
        assert [d["name"] for d in snap["dependencies"]] == ["genie_one"] and snap["dependencies"][0]["cases_waiting"] == snap["queue"]["waiting_on_a_dependency"] > 10
        assert not [t for t in snap["targets"] if t["ok"] is False]
        H.later(12 * 60)
        assert "Longest a case has waited for something outside Arbiter" in health.check(store, H.BASE)["breached"]
