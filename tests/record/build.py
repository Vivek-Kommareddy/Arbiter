"""One played fortnight, written down whole: every row it leaves, every page the app shows of it, every call it made outside.
Beside it: what every button answers (clicks.py), what is read from the labelled statements and sentences of tests/reading, and
what the fixed rules make of boards drawn by chance (boards.py).

    python -m tests.record.build           show what differs from the record
    python -m tests.record.build --write   the differences are right: keep the new record

Ids count up and the clock moves a millisecond each time it is read, so the same code writes the same record to the letter.
The record does not say what is right. It says that something changed, which line, and from what to what: whoever changes the
code reads the lines and keeps them, or finds that the change did more than it was meant to."""
from __future__ import annotations

import gzip
import itertools
import json
import logging
import os
import random
import sys
import types
import zlib
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

RECORD = Path(__file__).with_name("record.json.gz")
START = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
UNTIMED = ("duration_ms", "usual_ms", "error_ref", "statements", "latency")       # what depends on the machine, or on how long ago something was last read
MACHINE = ("latency.", "cost.statements", "queue.age")                # measures of the same
GIVEN = ("turns", "turns_redacted", "scores", "signals")              # what came in, and is the same for every change: a checksum for each row
PEOPLE = {"admin": "admin.one@example.invalid", "reviewer": "rev.one@example.invalid", "approver": "app.one@example.invalid"}
WHY = "Checked by hand against the source."
PAIRS = (("net_revenue", "usd"), ("margin", "percent"), (None, None))         # a metric as it may be asked for, and its unit
CALLS = ("ask", "verify", "recompute", "value_as_of", "join_max_rows", "investigate", "complete", "send", "undo")

ASKED = ["/api/cases?state=review", "/api/cases?cause=ai_wrong&page_size=5", "/api/cases?q=revenue&page=2&page_size=3", "/api/cases?state=nothing", "/api/search?q=revenue", "/api/search?q=", "/api/known-issues/lookup?q=net%20revenue%20last%20month", "/api/audit?page_size=20",
         "/api/audit?actor=intake&page_size=5", "/api/audit?action=verdict.issued&page_size=5", "/api/audit/export?format=csv", "/api/incidents?status=open", "/api/incidents?status=resolved", "/api/recalls?page_size=3", "/api/ledger?by=region", "/api/desk/items?queue=held", "/api/desk/items?queue=waiting", "/api/governance/metrics"]


@contextmanager
def still():
    """Ids and time that depend on nothing but the code."""
    from core import util
    ids, ticks, ahead = itertools.count(1), itertools.count(), [timedelta()]
    before = util.new_id, util.now
    util.new_id = lambda prefix: f"{prefix}_{next(ids):08x}".replace("_", "_r", 1)
    util.now = lambda: START + ahead[0] + timedelta(milliseconds=next(ticks))
    try:
        yield lambda **kw: ahead.__setitem__(0, ahead[0] + timedelta(**kw))
    finally:
        util.new_id, util.now = before


def lines(value, at="") -> dict[str, str]:
    """A value as one line for each thing it holds, named by its place."""
    if isinstance(value, dict) and value:
        return {k: v for key in sorted(value, key=str) if not str(key).startswith(UNTIMED) for k, v in lines(value[key], f"{at}.{key}").items()}
    if isinstance(value, (list, tuple)) and value:
        return {k: v for n, x in enumerate(value) for k, v in lines(x, f"{at}[{n}]").items()}
    return {at: json.dumps(value, default=str, ensure_ascii=False)}


def _pages(api, out: dict, when: str, cases: int = 1) -> None:
    """Every page as three people see it, and the pages of every `cases`-th case."""
    store = api.store
    ids = {"case_id": [c["case_id"] for c in store.select("cases", order="case_id asc")][::cases], "fix_id": [f["fix_id"] for f in store.select("fixes", {"state": "awaiting_approval"}, order="fix_id asc", limit=8)] + [f["fix_id"] for f in store.select("fixes", {"state": ("!=", "awaiting_approval")}, order="fix_id asc")][::12],
           "incident_id": [i["id"] for i in api("GET", "/incidents").json().get("incidents", [])], "activity_id": [a["activity_id"] for a in store.select("activity_log", order="activity_id asc", limit=3)]}
    for route in sorted([p for p, by in api.main.app.openapi()["paths"].items() if "get" in by and p.startswith("/api/")] + ASKED):
        name = next((n for n in ids if "{" + n + "}" in route), None)
        for some in ids[name] if name else [""]:
            path = route.replace("{" + name + "}", some) if name else route
            whole = None
            for role, email in PEOPLE.items() if not name else [("admin", PEOPLE["admin"])]:
                said = api("GET", path[4:], role, email)
                page = lines([said.status_code, said.json() if "json" in said.headers.get("content-type", "") else said.text])
                whole = whole or page
                out[f"{when} GET {path} as {role}"] = page if page is whole else {k: page.get(k, "(nothing)") for k in sorted({*whole, *page}) if page.get(k) != whole.get(k)}       # the others: only what they see differently


def played() -> dict:
    """The fortnight, as {section: value}."""
    from board.schema import TABLES
    from conftest import World
    from core import approvals, controls, review
    from jobs.run import job
    from tests.control.people import Api
    out: dict = {}
    with still() as later:
        w = World(reruns=True, outbound=True)
        store, asked = w.store, []

        def watched(name, real):
            return lambda *a, **k: asked.append([name, *map(str, a), *(f"{x}={v}" for x, v in sorted(k.items()))]) or real(*a, **k)
        from fixtures.sim import SimPlatform
        kept = {n: getattr(SimPlatform, n) for n in CALLS}
        for n, real in kept.items():
            setattr(SimPlatform, n, (lambda name, real: lambda self, *a, **k: watched(name, lambda *a, **k: real(self, *a, **k))(*a, **k))(n, real))
        api = Api(store)
        try:
            out["worked"] = job("investigate", store, w.base)
            _pages(api, out, "worked", 6)
            rng = random.Random(1)
            for c in store.select("cases", {"state": "review"}, order="case_id asc"):
                cause = store.select("verdicts", {"case_id": c["case_id"], "superseded": False})[0]
                overturn = rng.random() < 0.3
                said = {"outcome": "overturned", "verdict": "belief_wrong" if cause["verdict"] != "belief_wrong" else "data_wrong"} if overturn else {"outcome": "confirmed"}
                out[f"review {c['case_id']}"] = [(r := api("POST", f"/cases/{c['case_id']}/review", "reviewer", body={**said, "reason": WHY})).status_code, r.json()]
            for n, f in enumerate(store.select("fixes", {"state": "awaiting_approval"}, order="fix_id asc")):
                body = {"decision": "rejected" if n % 7 == 3 else "approved", "reason": WHY, "digest": approvals.digest(f)}
                out[f"decide {f['fix_id']}"] = [(r := api("POST", f"/fixes/{f['fix_id']}/decide", "approver", body=body)).status_code, r.json()]
            for name in ("health", "ledger", "librarian", "auditor", "learning"):
                later(hours=1)
                out[f"day 1 {name}"] = job(name, store, w.base)
            SimPlatform.send = lambda self, fix, case: (_ for _ in ()).throw(ConnectionError("the target is away"))
            controls.set_stop(store, True, PEOPLE["admin"], "A look at what goes out")
            later(hours=2)
            job("worker", store, w.base)
            controls.set_stop(store, False, PEOPLE["admin"], "Nothing was wrong")
            for _ in range(3):
                later(hours=1)
                job("worker", store, w.base)
            SimPlatform.send = lambda self, *a, **k: watched("send", lambda *a, **k: kept["send"](self, *a, **k))(*a, **k)
            _pages(api, out, "day 2", 20)
            later(days=15)
            for name in ("intake", "worker", "watch", "sentinel", "worker", "reconcile", "health", "evals", "seal", "verify_audit", "pulse", "benchmark", "redaction_audit"):
                later(minutes=20)
                out[f"day 16 {name} {len(out)}"] = job(name, store, w.base)
            sent = [f for f in store.select("fixes", order="fix_id asc") if f["state"] in approvals.DONE and f["undo"]][:2]
            for f in sent:
                out[f"undo {f['fix_id']}"] = [(r := api("POST", f"/fixes/{f['fix_id']}/rollback", "admin", body={"reason": WHY})).status_code, r.json()]
            _pages(api, out, "day 16", 5)
        finally:
            api.close()
            for n, real in kept.items():
                setattr(SimPlatform, n, real)
        out["asked outside"] = asked
        for t in TABLES:
            rows = sorted(json.dumps({k: v for k, v in row.items() if k not in UNTIMED and (t, k) != ("memory", "updated_at")}, sort_keys=True, default=str) for row in store.select(t) if t != "metrics" or not row["name"].startswith(MACHINE))
            out[f"table {t}"] = [f"{zlib.crc32(row.encode()):08x}" for row in rows] if t in GIVEN else rows
    assert review and out
    return out


def investigated(each: int = 8) -> dict:
    """What is found, decided and drafted about eight complaints of every family of planted faults, half of them with reruns."""
    from core import util
    from fixtures.foundry import families, harness
    out, clock, real = {}, [START], {n: getattr(util, n) for n in ("new_id", "now", "set_clock", "advance")}

    def now():
        clock[0] += timedelta(milliseconds=1)
        return clock[0]
    util.now, util.set_clock, util.advance = now, lambda at: clock.__setitem__(0, at or START), lambda seconds: clock.__setitem__(0, clock[0] + timedelta(seconds=seconds / 4))
    try:
        for name in families.everything():
            for n, s in enumerate(families.drawn(name, each, 11)):
                util.new_id = lambda prefix, ids=itertools.count((1 + len(out)) << 16): f"{prefix}_r{next(ids):08x}"
                r = harness.run(s, reruns=bool(n % 2), keep=True)
                store = r.detail["store"]
                out[f"{name} {n}"] = {"ended": [r.outcome, r.rule, r.confidence, r.reasons, r.state]} | {t: [{k: v for k, v in row.items() if k not in UNTIMED and not k.endswith("_at")}
                                      for row in store.select(t)] for t in ("verdicts", "findings", "beliefs", "fixes", "reruns")}
                store._db.close()
    finally:
        for name, kept in real.items():
            setattr(util, name, kept)
    return out


def told(months: int = 40) -> dict:
    """The incidents of invented months, before and after people took note of them, and what the operations page says of each month."""
    from app.backend import views
    from core import incidents
    from core.config import Config
    from core.store import SqliteStore
    from tests.record import troubles
    out = {}
    for n in range(months):
        with still():
            store = SqliteStore()
            store.ensure_schema()
            cfg = Config.load(overrides={"features": {"outbound": n % 3 > 0}, "deployment": {"mode": "sim" if n % 2 else "databricks"}})
            troubles.month(store, n)
            found = incidents.derive(store, cfg, 30 if n % 4 else 90)
            troubles.noted(store, found, n)
            out[f"month {n}"] = {"found": found, "then": [{k: i[k] for k in ("id", "status", "owner", "acknowledged_by")} | {"said": i["timeline"][-3:]} for i in incidents.derive(store, cfg, 30)], "list": incidents.listing(store, cfg, severity="critical", page_size=3),
                                 "costs": views.ops(store, cfg, types.SimpleNamespace(pulse=dict))["cost"]}
            store._db.close()
    return out


def _heard(reply):
    try:
        return reply.json()
    except ValueError:
        return reply.text.splitlines()[:40]


def clicked() -> dict:
    """What every button answers and leaves (clicks.py), on a board that was worked once."""
    from app.backend import guard
    from conftest import World
    from tests.control.people import Api
    from tests.record import clicks
    out: dict = {}
    with still() as later:
        w = World(reruns=True, outbound=True, investigate=True)
        api = Api(w.store)
        try:
            for n, (who, role, method, path, body) in enumerate(clicks.clicks(w.store, w.base)):
                later(seconds=20)
                guard.RATES.buckets.clear()
                said = api(method, path, role, who, body)
                out[f"click {n} {role} {method} {path}"] = [body, said.status_code, _heard(said)]
            for path in clicks.QUERIES:
                guard.RATES.buckets.clear()
                said = api("GET", path)
                out[f"query {path}"] = [said.status_code, _heard(said)]
        finally:
            api.close()
        for t in ("activity_log", "change_requests", "settings", "approvals", "delegations", "assignments", "agent_health", "precedents", "verdicts", "audit_samples", "alerts"):
            out[f"left {t}"] = sorted(json.dumps({k: v for k, v in row.items() if k not in UNTIMED}, sort_keys=True, default=str) for row in w.store.select(t))
    return out


def read_out() -> dict:
    """What is read from the labelled statements, from generated ones, from date conditions, and from every sentence of the
    answer tests. Nothing is judged here."""
    import dataclasses

    from agents.verifier import reading
    from core import answer, periods, privacy, sqldiff, sqlshape, util
    from core.platform import CertifiedRoute, Interval
    from intake import signals
    from tests.record import routes, words
    from tests.reading import generator, golden, test_answer, test_golden, test_periods, test_rewrites
    out: dict = {"statements": {}, "sentences": {}, "spelt": {}, "generated": {}, "dates": {}, "texts": {}, "windows": {}}
    for text in words.TEXTS:
        out["texts"][text] = [privacy.redact(text), privacy.redact(text, tags=True), privacy.leftovers(text), util.pattern_key(text), privacy.key(text)]
    for name in words.WINDOWS:
        for at in ("2026-12-15T10:00:00Z", "2024-02-29T23:30:00Z", "2026-01-01T00:30:00Z"):
            out["windows"][f"{name} at {at}"] = [str(periods.window(name, at, fiscal, tz)) for fiscal in (None, 1, 2, 7) for tz in ("UTC", "America/New_York")]
    plain = lambda x: dataclasses.asdict(x) if dataclasses.is_dataclass(x) else x  # noqa: E731
    for _, segment, sql in golden.statements():
        shape = sqlshape.read(sql, test_golden.AT, "UTC", 1)
        out["statements"][sql] = [plain(shape), [plain(p) for p in sqldiff.compare(shape, test_golden.route(segment))]]
    other = CertifiedRoute(golden.O, window=Interval(date(2026, 11, 1), date(2026, 12, 1)), unique_keys={golden.O: ["order_id"], golden.U: ["member_id"], golden.L: ["order_id", "line_no"]})
    for facts, _, sql in golden.OTHER_ROUTES:
        route = dataclasses.replace(other, **facts)
        route.time_column = "order_date"
        shape = sqlshape.read(sql, test_golden.AT, "UTC", 1)
        out["statements"][f"{facts} {sql}"] = [plain(shape), [plain(p) for p in sqldiff.compare(shape, route)]]
    found = json.loads(RECORD.with_name("found.json").read_text())      # inputs out of some 17,000 drawn by chance that told a broken reader from a whole one, when nothing before them did
    for sql in words.STATEMENTS + words.BOUNDS + found["statements"]:
        shape = sqlshape.read(sql, test_golden.AT, "UTC", 1)
        out["spelt"][sql] = [plain(shape), *([plain(p) for p in sqldiff.compare(shape, test_golden.route(s))] for s in (None, "hmo")), *(zlib.crc32(repr(sqldiff.compare(shape, r)).encode()) for r in routes.of(sql)), str(sqlshape.moments([sql], periods.clock(test_golden.AT, "UTC", 2)))]
    joined = test_golden.route(joins=[{"table": "main.finance.orders", "keys": ["id"], "on": ["id"], "kind": "left", "optional": True}, {"table": "main.finance.order_lines", "keys": ["order_id", "line_no"], "on": ["order_id"], "kind": "inner"}])
    for sql in words.JOINED + [x for x in words.STATEMENTS if " JOIN " in x]:
        shape = sqlshape.read(sql, test_golden.AT, "UTC", 1)
        out["spelt"][f"joined {sql}"] = [plain(shape), *([plain(p) for p in sqldiff.compare(shape, r)] for r in (joined, test_golden.route()))]
    out["columns"] = {f"{name} beside {stated}": [periods.shown(name, stated), periods.timely(name), [periods.timely(name, [v]) for v in ("2026-11", 11, True, "north", None)], periods.personal(name), periods.role(name), periods.event(name)]
                      for name in routes.COLUMNS for stated in (None, "order_date", "ship_date", "period")}
    pairs = [(a, None) for a in words.SAID] + [(a, words.SAID[(7 * n + k * 13) % len(words.SAID)]) for n, a in enumerate(words.SAID) for k in range(4)]
    out["remarks"] = {f"{a} / {b} / {given} {unit}": [str(signals.follow(None, a if b is None else f"{a}, but {b}", given, unit)), str(signals.follow(signals.remark(a, given, unit), b, given, unit)), str(signals.remark(a if b is None else f"{a}. {b}", given, unit))]
                      for a, b in pairs for given, unit in ((15_200_000.0, "usd"), (12.0, "percent"), (None, None))}
    for name in routes.NAMES:
        shape = sqlshape.read(f"SELECT SUM(net_revenue) AS v FROM {routes.R} WHERE order_date >= '2026-11-01' AND order_date < '2026-12-01' AND plan = '{name}'", test_golden.AT, "UTC", 1)
        out["spelt"][f"plan is {name!r}"] = {f"{kept!r}{told}": " ".join(f"{p.outcome} {p.relation} {p.why}" for p in sqldiff.compare(shape, test_golden.route(kept and str(kept), told, **({"filters": {"plan": kept}} if told else {}))) if p.part == "filter") for kept in routes.VALUES + routes.NAMES[6:] for told in (True, False)}
    rng = random.Random(41)
    for n in range(160):
        plan = generator.base(rng)
        changed = generator.mutate(plan, rng.choice(list(generator.MUTATIONS)), rng) if n % 2 else None
        style = rng.choice(list(generator.STYLES))
        sql = generator.render(changed or plan, style, generator.Databricks, rng)
        if sql:
            shape = sqlshape.read(sql, test_golden.AT, "UTC", 1)
            out["generated"][sql] = [plain(shape), [plain(p) for p in sqldiff.compare(shape, test_rewrites.route(plan))], *(zlib.crc32(repr(sqldiff.compare(shape, r)).encode()) for r in routes.of(sql))]
    for n in range(400):
        today = test_periods.DAYS[rng.randrange(600, len(test_periods.DAYS) - 300)]
        sql, _ = test_periods.predicate(rng, today, "order_date" if n % 3 else "order_ts")
        out["dates"][f"{today} {sql}"] = str([[(lo, hi) for lo, hi in s] for s in sqlshape.moments([sql], periods.clock(f"{today}T10:00:00Z", "UTC", 1 + n % 4))])
    told = [row for rows in (test_answer.REVIEW, test_answer.HARD, test_answer.SECOND, test_answer.ORDINARY) for row in rows]
    for text, metric, unit, *_ in told + [(t, m, u) for t in words.FIGURES for m, u in PAIRS] + [(t, *PAIRS[zlib.crc32(t.encode()) % 3]) for t in found["sentences"]]:
        frame, figure = answer.read(text, metric, unit), reading.read(text, f"What was {str(metric or 'it').replace('_', ' ')} last month?", metric, unit)
        out["sentences"][f"{text} | {metric} | {unit}"] = [plain(frame), plain(figure), reading.read(text, "", metric, unit).value]
    return out


def _plainly(x):
    """What JSON cannot hold. A set has no order of its own, and neither has one inside another."""
    return sorted(json.dumps(y, default=_plainly, ensure_ascii=False) for y in x) if isinstance(x, (set, frozenset)) else str(x)


def _named(x):
    """The same value with every key of a dictionary that JSON cannot hold, such as a pair, written out."""
    if isinstance(x, dict):
        return {k if k is None or isinstance(k, (str, int, float)) else str(k): _named(v) for k, v in x.items()}
    return [_named(v) for v in x] if isinstance(x, (list, tuple)) else x


def record() -> dict[str, dict[str, str]]:
    from tests.record import boards
    return {section: value if " GET " in section else lines(value) for section, value in json.loads(json.dumps(_named({**played(), **investigated(), **told(), **clicked(), **read_out(), **boards.decided(), **boards.reckoned(), **boards.worded()}), default=_plainly)).items()}


def differences(old: dict, new: dict) -> list[str]:
    out = []
    for section in sorted({*old, *new}):
        a, b = old.get(section, {}), new.get(section, {})
        out += [f"{section} {k}: {a.get(k, '(nothing)')[:160]} -> {b.get(k, '(nothing)')[:160]}" for k in sorted({*a, *b}) if a.get(k) != b.get(k)]
    return out


def load() -> dict:
    return json.loads(gzip.decompress(RECORD.read_bytes())) if RECORD.exists() else {}


if __name__ == "__main__":
    if os.environ.get("PYTHONHASHSEED") != "0":         # the order inside a set is the process's own, and a few readings list one
        os.execve(sys.executable, [sys.executable, "-m", "tests.record.build", *sys.argv[1:]], {**os.environ, "PYTHONHASHSEED": "0"})
    logging.disable(logging.CRITICAL)
    now = record()
    found = differences(load(), now)
    print("\n".join(found[:400]) + f"\n{len(found)} lines differ from the record, of {sum(map(len, now.values()))} in {len(now)} parts")
    if "--write" in sys.argv:
        RECORD.write_bytes(gzip.compress(json.dumps(now, separators=(",", ":"), sort_keys=True).encode(), mtime=0))
    sys.exit(1 if found and "--write" not in sys.argv else 0)
