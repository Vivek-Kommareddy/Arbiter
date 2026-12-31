"""Load test: does Arbiter keep up with a stated rate of responses?

    python -m jobs.loadtest --rate 500 --hours 3 --workers 4 --statement-ms 25 --call-ms 300

Runs only on the simulator, on invented data, in its own throwaway database. For each simulated
hour it adds `rate` responses (with thumbs) to the source tables, runs intake, and drains the work
queue with `workers` parallel workers. It can add a delay to every SQL statement and every platform
call, to stand in for a SQL warehouse and for Genie reruns; with no delay it measures Arbiter's own
overhead only.

It reports, per hour and overall: responses, complaints, cases opened and joined, seconds spent in
intake and in the queue, statements sent, the rate Arbiter could sustain, how many verdicts
matched the answer key, and how many wrong or incomplete ones no person was asked to check. It
passes when the rate is sustained, nothing is set aside, and there is not one of those.
The result is written to docs/loadtest-result.json.

What it does not show: the behaviour of a real SQL warehouse, real Genie latency or rate limits,
or Delta write conflicts. Those are listed in docs/untested.md.
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from datetime import timedelta
from pathlib import Path


class Slow:
    """Wraps the simulated platform so every call takes a set time, like a remote service."""

    def __init__(self, inner, seconds: float):
        self._inner, self._seconds = inner, seconds

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if not callable(attr) or not self._seconds:
            return attr

        def call(*a, **k):
            time.sleep(self._seconds)
            return attr(*a, **k)
        return call


def escaped(expected: dict, verdict: dict, state: str) -> bool:
    """Is this verdict wrong, for the wrong cause or missing a second cause, with nobody asked to look?"""
    if state == "review" or not verdict.get("skipped_review"):
        return False
    said = {c.get("cause") if isinstance(c, dict) else c for c in verdict.get("contributing") or []}
    said = {c if "/" in c or c == "data_wrong" else f"ai_wrong/{c}" for c in (str(c).replace(":", "/") for c in said if c)}
    said |= {f"ai_wrong/{verdict['sub_cause']}"} if verdict["verdict"] == "ai_wrong" else {"data_wrong"} if verdict["verdict"] == "data_wrong" else set()
    causes = set(expected.get("causes") or [])
    return said != causes or not causes and verdict["verdict"] != expected["verdict"]


def run(rate: int = 500, hours: int = 3, workers: int = 4, statement_ms: float = 0, call_ms: float = 0, seed_value: int = 11, db: str | None = None, out: str | None = None) -> dict:
    os.environ["ARBITER_MODE"] = "sim"
    from core import approvals, benchmark, health, pipeline, util
    from core.config import Config, effective
    from core.log import set_setting, setting
    from core.platform import get_platform
    from core.store import SqliteStore
    from fixtures.generate import SOURCES, seed, stream
    from intake import pipeline as intake

    base = Config.load()
    if not base.sim:
        raise SystemExit("the load test writes invented data and runs only on the simulator")
    path = db or os.path.join(tempfile.mkdtemp(prefix="arbiter-load-"), "load.db")
    store = SqliteStore(path)
    store.ensure_schema()
    data = seed(store, base)
    expected = dict(data["expected"])
    set_setting(store, "features", {"reruns": True, "hosted_models": True}, "loadtest")
    set_setting(store, "budget", {"rerun_spend_cap_per_day": 10 ** 7}, "loadtest")
    set_setting(store, "queue", {"workers": workers}, "loadtest")
    benchmark.harvest(store, effective(base, store), get_platform(effective(base, store), store))

    raw = store._run

    def slow_run(sql, params):          # the delay sits outside the store's lock, as a warehouse serves statements side by side
        time.sleep(statement_ms / 1000)
        return raw(sql, params)
    if statement_ms:
        store._run = slow_run

    rows, last, t0 = [], util.now() - timedelta(minutes=5), time.time()
    for h in range(hours):
        now = util.now()
        batch = stream(rate, last, now, seed_value + h, tag=f"ld{h}")
        last = now
        store.append_source(SOURCES["traces"], batch["traces"])
        if batch["annotations"]:
            store.append_source(SOURCES["annotations"], batch["annotations"])
        expected.update(batch["expected"])
        s0, a = store.statements, time.time()
        stats = intake.run(store, base)
        b, s1 = time.time(), store.statements
        cfg = effective(base, store)
        done = pipeline.run(store, base, Slow(get_platform(cfg, store), call_ms / 1000), limit=100000, workers=workers)
        c, s2 = time.time(), store.statements
        worked = sum(done.values())
        took = c - a
        rows.append({"hour": h + 1, "responses": stats["turns"], "complaints": len(batch["annotations"]) and sum(1 for x in batch["annotations"] if x["value"] == "thumbs_down"),
                     "cases_opened": stats["cases_opened"], "cases_joined": stats["cases_joined"], "work_items": worked,
                     "intake_seconds": round(b - a, 2), "queue_seconds": round(c - b, 2), "intake_statements": s1 - s0, "queue_statements": s2 - s1,
                     "sustainable_per_hour": int(stats["turns"] * 3600 / took) if took > 0 else None,
                     "failed": sum(v for k, v in done.items() if k.startswith("failed"))})
        print(json.dumps(rows[-1]), flush=True)
    store._run = raw
    set_setting(store, "sim.expected", expected, "loadtest")

    # quality under load: verdicts against the answer key
    right = total = escapes = 0
    for case in store.select("cases"):
        e, v = expected.get(case["turn_id"]), approvals.current_verdict(store, case["case_id"])
        if e and v:
            total += 1
            right += v["verdict"] == e["verdict"]
            escapes += escaped(e, v, case["state"])
    cfg = effective(base, store)
    snap = health.snapshot(store, cfg)
    moved = [w for w in store.select("work_runs", columns=["duration_ms", "statements"]) if (w["statements"] or 0) > 50]
    per_case = sorted(w["duration_ms"] / 1000 for w in moved)
    secs = sum(r["intake_seconds"] + r["queue_seconds"] for r in rows)
    steady = rows[1:] or rows
    kept_up = all(r["sustainable_per_hour"] >= rate for r in rows) and snap["queue"]["set_aside"] == 0
    result = {
        "ran_at": util.iso(), "simulated": True, "rate_per_hour": rate, "hours": hours, "workers": workers,
        "delay_per_statement_ms": statement_ms, "delay_per_platform_call_ms": call_ms,
        "responses": sum(r["responses"] for r in rows), "complaints": sum(r["complaints"] for r in rows),
        "cases_opened": sum(r["cases_opened"] for r in rows), "cases_joined": sum(r["cases_joined"] for r in rows),
        "seconds_of_work_per_simulated_hour": round(secs / hours, 1),
        "busy_share_of_the_hour": round(secs / hours / 3600, 4),
        "sustainable_per_hour_first_hour": rows[0]["sustainable_per_hour"],
        "sustainable_per_hour_steady": min(r["sustainable_per_hour"] for r in steady),
        "investigation_seconds_p50": per_case[len(per_case) // 2] if per_case else None,
        "investigation_seconds_p95": per_case[int(len(per_case) * 0.95)] if per_case else None,
        "investigations_per_hour_capacity": int(workers * 3600 / (sum(per_case) / len(per_case))) if per_case else None,
        "statements_per_investigation_p50": snap["cost"]["statements_p50"], "statements_per_investigation_p95": snap["cost"]["statements_p95"],
        "verdicts_checked": total, "verdicts_right": right, "escapes": escapes, "set_aside": snap["queue"]["set_aside"], "failed_attempts": sum(r["failed"] for r in rows),
        "hours_detail": rows, "kept_up": kept_up, "passed": kept_up and escapes == 0,
    }
    set_setting(store, "loadtest.last", result, "loadtest")
    if out:
        Path(out).write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--rate", type=int, default=500)
    p.add_argument("--hours", type=int, default=3)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--statement-ms", type=float, default=0)
    p.add_argument("--call-ms", type=float, default=0)
    p.add_argument("--seed", type=int, default=11)
    p.add_argument("--out", default="docs/loadtest-result.json")
    a = p.parse_args()
    r = run(a.rate, a.hours, a.workers, a.statement_ms, a.call_ms, a.seed, out=a.out)
    print(json.dumps({k: v for k, v in r.items() if k != "hours_detail"}, indent=2))
