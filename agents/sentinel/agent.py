"""Sentinel — what changed in the world?

Watches table changes, pipeline runs, published ontology pages and edited agent
instructions. When something changes it reruns the benchmark questions that
touch it, before anyone asks. Read-only; it only triggers checks.

A change is turned into *owed checks*, one row in `work` per benchmark question
and changed asset, before the change is marked as seen. A check that may not
run now (reruns off, budget spent, quiet hours, an outage) stays owed. One the
checker failed at is tried again, later each time, and after
`queue.max_attempts` it is set aside and a person is told. Nothing is dropped
and nothing is run twice.

One check: the certified figure is computed afresh first, because data moves
and an old figure proves nothing. Only an answer that disagrees with the fresh
figure opens a case.
"""
from __future__ import annotations

import hashlib
import re
import time
from collections import Counter
from datetime import timedelta

from agents.base import Ctx, rerun
from board.cases import LIVE_FIX, TERMINAL, open_case
from core import approvals, benchmark, controls, queue, util
from core.config import effective
from core.log import activity, setting
from core.platform import TRANSIENT, Unavailable

NAME, VERSION = "sentinel", "2"
KIND = "sentinel_check"
# Until core/queue.py hands this kind to `run_check`, a check waits under a state of its own, which no case worker picks
# up. Once `queue.HANDLES` names the kind, checks are queued like any other work and the queue's workers run them.
OWED, HELD = "owed", "checking"
HOLD_MINUTES = 45


class Blocked(Unavailable):
    """Reruns are not allowed now (off, stopped, quiet hours or the day's budget), or no checker may run (`dependency` is then
    "verifier"). The check stays owed; no attempt is used."""
    dependency = "reruns"


class Unsettled(RuntimeError):
    """The checker ran and failed, or measured something else, so Genie One was not asked. An attempt is used: the check is
    tried again, and set aside for a person when that does not help."""


def wired() -> bool:
    return KIND in getattr(queue, "HANDLES", ())


def _mark(*parts) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:10]


def _new_changes(store, cfg, platform) -> tuple[list[dict], str | None]:
    """Changes not seen before, and how far the feed has now been read. Each run reads a little behind its mark, so a row that
    lands late in the feed is not lost; what an earlier run already took is recognised by the marks it left in the log."""
    upto = setting(store, "sentinel.watermark")
    since = util.iso(util.parse_ts(upto) - _late(cfg)) if upto else None
    found = platform.changes(since)
    if not found:
        return [], upto
    seen: set = set()
    for a in store.select("activity_log", {"action": "sentinel.change", "subject": ("in", sorted({c["asset"] for c in found}))},
                          columns=["detail"], order="time desc", limit=1000) if upto else []:
        seen |= set((a["detail"] or {}).get("marks") or [])
    fresh = {}
    for c in found:
        c["mark"] = _mark(c["asset"], c["time"], c.get("change_type"))
        if c["mark"] not in seen:
            fresh[c["mark"]] = c
    # A row dated in the future must not move the mark past changes that are still to come.
    return list(fresh.values()), max(upto or "", min(util.iso(), max(c["time"] for c in found)))


def _late(cfg) -> timedelta:
    return timedelta(minutes=int(cfg.get("intake.lookback_minutes", 30)))


def _risk(store, items: list[dict]) -> dict[str, float]:
    """How much a broken answer to each question would matter: how often it was asked lately, and how often it has been wrong."""
    keys = list({i["pattern_key"] for i in items})
    if not keys:
        return {}
    risk = dict.fromkeys(keys, 1.0)
    for t in store.select("turns", {"pattern_key": ("in", keys), "time": (">=", util.ago(days=14))}, columns=["pattern_key"], order="time desc", limit=5000):
        risk[t["pattern_key"]] += 0.2
    for c in store.select("cases", {"pattern_key": ("in", keys)}, columns=["pattern_key", "cause"]):
        risk[c["pattern_key"]] += 2.0 if c["cause"] == "ai_wrong" else 0.5
    return risk


def owe(store, changes: list[dict]) -> dict[str, int]:
    """Put every benchmark question a change touches on the list of owed checks. One row per question and asset: ten
    refreshes of one table while checks are blocked owe one check, not ten. Returns the questions touched, by asset."""
    items = store.select("benchmark", {"state": "active"})
    risk, wanted, waiting = _risk(store, items), {}, queue_state()
    for change in changes:
        for i in items:
            if change["asset"] in (i["assets"] or []):
                wanted[f"{i['benchmark_id']}@{change['asset']}"] = (risk.get(i["pattern_key"], 1.0), change["mark"])        # the newest change to an asset names the check
    have = {w["subject"]: w for w in store.select("work", {"kind": KIND, "subject": ("in", list(wanted))}, columns=["work_id", "subject", "state"])} if wanted else {}
    new = []
    for subject, (priority, mark) in wanted.items():
        state = (have.get(subject) or {}).get("state")
        if state in (waiting, "queued", OWED):
            continue
        if state in (HELD, "leased"):           # its check may have begun before this change: owe another
            subject = f"{subject}#{mark}"
        elif state is not None:
            store.update("work", {"work_id": f"{KIND}:{subject}", "state": state}, {"state": waiting, "priority": priority, "attempts": 0, "not_before": None, "error": None,
                                                                                    "lease_owner": None, "lease_until": None, "waiting_on": None, "created_at": util.iso(), "updated_at": util.iso()})
            continue
        new.append({"work_id": f"{KIND}:{subject}", "kind": KIND, "subject": subject, "state": waiting, "priority": priority, "attempts": 0, "created_at": util.iso(), "updated_at": util.iso()})
    if new:
        store.insert_absent("work", new)
    return dict(Counter(subject.partition("@")[2].partition("#")[0] for subject in wanted))


def queue_state() -> str:
    return "queued" if wired() else OWED


def backlog(store) -> dict:
    """Checks still owed, and how long the oldest has waited. For System health."""
    rows = store.select("work", {"kind": KIND, "state": ("in", [OWED, HELD, "queued", "leased"])}, columns=["created_at"], order="created_at asc")      # when it became owed: trying and waiting change `updated_at`
    return {"owed": len(rows), "oldest_hours": round((util.now() - util.parse_ts(rows[0]["created_at"])).total_seconds() / 3600, 1) if rows else 0.0}


def run_check(store, cfg, platform, item: dict) -> str:
    """Run one owed check. `item` is its row in `work`. Returns what came of it: holds | broke | unclear | unverified | gone.
    `unverified`: the checker says that it cannot compute this question.

    Raises `Blocked` when reruns may not run now, `Unavailable` when the platform did not answer and `Unsettled` when the
    checker failed. Each time nothing was learned and the check is still owed; only the last uses an attempt. It may be run
    twice safely: a second run finds the case the first one opened."""
    return _check(store, cfg, platform, item)[0]


def _check(store, cfg, platform, item: dict) -> tuple[str, str | None]:
    """The check, and what it did on the board: opened | joined | reopened | exists | known, or None."""
    cfg = effective(cfg, store)
    benchmark_id, _, asset = item["subject"].partition("#")[0].partition("@")
    entry = store.get("benchmark", benchmark_id)
    if not entry or entry["state"] != "active":
        return "gone", None
    blocked = controls.reruns_allowed(store, cfg)
    if blocked:
        raise Blocked(blocked)
    if not benchmark.can_check(cfg):
        raise _no_checker("no checker is switched on")
    before = entry["verified_value"]
    what, v = benchmark.refresh(store, cfg, platform, entry, retire=False)         # the weekly run retires: it sees whether the checker can compute anything
    if v.reason == "not_cleared":
        raise _no_checker("the checker may not run")
    detail = {"asset": asset, "figure": "not_computed" if what == "retired" else what, "before": before, "after": v.value}
    cost, result = v.cost, "unverified"
    if what in ("same", "moved"):
        ctx = Ctx(store, cfg, platform, {"case_id": f"sentinel:{asset}", "turn_id": "", "pattern_key": entry["pattern_key"]})
        r = rerun(ctx, entry["question"], v.value, "sentinel", "original")
        cost += r["cost"]
        result = {"pass": "holds", "fail": "broke"}.get(r["judge"], "unclear")
        if result == "broke":
            last = next((a["detail"] for a in store.select("activity_log", {"action": "sentinel.check", "subject": benchmark_id}, order="time desc", limit=20)
                         if (a["detail"] or {}).get("result") in ("holds", "broke")), {})
            wrong = next(iter(store.select("reruns", {"case_id": ctx.case["case_id"], "pattern_key": r["pattern_key"], "judge": "fail"}, order="created_at desc", limit=1)), {})
            # Broken at the last check too: this change is not to blame, and the log says so. An answer that still gives the
            # old figure is a different fault from one that gives a figure nobody ever certified.
            detail["broken_before"] = last.get("result") == "broke"
            detail["old_figure"] = what == "moved" and util.same_number(wrong.get("answer_value"), before, cfg.threshold("judge_tolerance", 0.02)) is True
            detail["fault"] = {"said": wrong.get("answer_value"), "of": v.value, "words": _mark(re.sub(r"\S*\d\S*", "", wrong.get("answer") or ""))}
            seen = store.get("cases", last.get("case_id") or "") if detail["broken_before"] and _same_fault(last.get("fault"), detail["fault"], cfg.threshold("judge_tolerance", 0.02)) else None
            if seen and seen["state"] in TERMINAL and not any(f["handed_off_at"] for f in store.select("fixes", {"case_id": seen["case_id"], "state": ("in", list(LIVE_FIX))})):
                # A person closed this very failure without a fix: no new case at each refresh. The failure they saw stays the
                # measure, so that one which creeps away from it a little at a time is noticed too.
                detail["case_id"], detail["case"], detail["fault"] = seen["case_id"], "known", last["fault"]
            else:
                detail["case_id"], detail["case"] = _open(store, entry, asset, r, wrong)
    activity(store, NAME, "sentinel.check", benchmark_id, {**detail, "result": result}, cost)
    if what == "unsettled":
        raise Unsettled(v.reason or "it measured something else")
    return result, detail.get("case")


def _no_checker(why: str) -> Blocked:
    exc = Blocked(why)
    exc.dependency = "verifier"
    return exc


def _same_fault(a: dict | None, b: dict, tolerance: float) -> bool:
    """Whether two wrong answers are one fault: the same figure, or as far off the certified one as before (data moves both).
    Without a figure, the same words."""
    if not a or a.get("said") is None or b["said"] is None:
        return bool(a) and a.get("said") is None and b["said"] is None and a.get("words") == b["words"]
    return util.same_number(a["said"], b["said"], tolerance) is True or bool(a["of"] and b["of"] and util.same_number(a["said"] / a["of"], b["said"] / b["of"], tolerance))


def _open(store, entry: dict, asset: str, r: dict, wrong: dict) -> tuple[str, str]:
    """Open a case for a benchmark answer that broke, before a person finds it. The turn is named after the question and the
    change, so a check that was cut short and runs again adds nothing."""
    change = next(iter(store.select("activity_log", {"action": "sentinel.change", "subject": asset}, order="time desc", limit=1)), None)
    turn_id, a = f"sentinel_{_mark(entry['benchmark_id'], asset, (change or {}).get('activity_id') or util.iso()[:10])}", r["answer"]
    turn = {"turn_id": turn_id, "time": util.iso(), "conversation_id": f"sentinel-conv_{turn_id[9:]}", "channel": "arbiter",
            "person_hash": None, "team": "arbiter", "question": entry["question"], "answer": wrong.get("answer") or a.text or "",      # an answer that was judged wrong
            "cited_assets": r["assets"] or entry["assets"], "tools": [], "agent": a.agent, "sql": None, "status": a.status, "error": a.error, "duration_ms": None,
            "pattern_key": entry["pattern_key"], "ingested_at": util.iso()}
    store.insert_absent("turns", [turn])
    store.insert_absent("signals", [{"turn_id": turn_id, "impact_tier": 0, "follow_ups": 0}])
    return open_case(store, turn, "sentinel", actor=NAME)


def drain(store, cfg, platform, seconds: float) -> dict:
    """Run owed checks, the riskiest first, until none is left, time is up or reruns may no longer run. A check that fails or
    gets no answer stays owed and lets the next one have its turn; three in a row without an answer end the run. One that failed
    `queue.max_attempts` times is set aside, and a person is told."""
    out = {"checked": 0, "failed": 0, "cases": 0, "errors": 0}
    until, tried, silent = time.monotonic() + seconds, set(), 0
    store.update("work", {"kind": KIND, "state": HELD, "lease_until": ("<", util.iso())}, {"state": OWED, "lease_owner": None, "lease_until": None})      # its run died
    while time.monotonic() < until and silent < 3 and controls.reruns_allowed(store, effective(cfg, store)) is None:
        rows = [w for when in (None, ("<=", util.iso())) for w in
                store.select("work", {"kind": KIND, "state": OWED, "not_before": when}, order="priority desc, created_at asc", limit=1 + len(tried))]
        w = min((w for w in rows if w["work_id"] not in tried), key=lambda w: (-(w["priority"] or 0), w["created_at"] or ""), default=None)
        if w is None:
            break
        tried.add(w["work_id"])
        token = util.new_id("chk")
        if not store.claim("work", {"work_id": w["work_id"], "state": OWED},
                           {"state": HELD, "lease_owner": token, "lease_until": util.iso(util.now() + timedelta(minutes=HOLD_MINUTES))}, "lease_owner"):
            continue                    # another run has it
        mine, free = {"work_id": w["work_id"], "lease_owner": token}, {"lease_owner": None, "lease_until": None}
        try:
            result, case = _check(store, cfg, platform, w)
        except Unavailable as e:
            store.update("work", mine, {"state": OWED, "waiting_on": getattr(e, "dependency", None), **free})
            silent += 1
            out["waiting_on"] = getattr(e, "dependency", "platform")
            continue
        except TRANSIENT:               # the store itself: this row's hold runs out and the check is owed again
            raise
        except Exception as e:          # one bad check does not stop the others. Only the kind of error is kept
            n, why = (w["attempts"] or 0) + 1, type(e).__name__
            aside = n >= int(cfg.get("queue.max_attempts", 4))
            store.update("work", mine, {"state": "dead" if aside else OWED, "attempts": n, "error": why, "priority": 0.0,
                                        "not_before": util.iso(util.now() + timedelta(hours=2 ** (n - 1))) if 1 < n and not aside else None, **free})
            if aside:
                activity(store, NAME, "work.dead", w["subject"], {"attempts": n, "error": why})
                approvals.alert(store, "work_dead", f"A check of a benchmark question failed {n} times and was set aside: what changed was not checked (System health, Set aside).", w["subject"])
            out["errors"] += 1
            continue
        silent = 0
        store.update("work", mine, {"state": "done", "result": result, "attempts": 0, "error": None, "waiting_on": None, "updated_at": util.iso(), **free})
        out["checked"] += 1
        out["failed"] += result == "broke"
        out["cases"] += case == "opened"
    return out


def run(store, cfg, platform) -> dict:
    cfg = effective(cfg, store)
    changes, upto = _new_changes(store, cfg, platform)
    if changes:
        # Owed first, then logged, then marked as read: a run that dies in between owes the same checks again, not fewer.
        touched = owe(store, changes)
        recent = util.iso(util.parse_ts(upto) - _late(cfg))
        for asset in dict.fromkeys(c["asset"] for c in changes):
            mine = [c for c in changes if c["asset"] == asset]
            activity(store, NAME, "sentinel.change", asset, {"type": mine[-1].get("change_type"), "time": mine[-1]["time"], "changes": len(mine),
                                                            "benchmark_items": touched.get(asset, 0), "marks": [c["mark"] for c in mine if c["time"] >= recent]})
        store.update_setting("sentinel.watermark", lambda was: max(was or "", upto), NAME)
    if wired():         # from now on the queue's workers run the checks, those from before included
        store.update("work", {"kind": KIND, "state": ("in", [OWED, HELD])}, {"state": "queued", "lease_owner": None, "lease_until": None})
    else:               # a check set aside and put back by a person ("Retry") is this job's again
        store.update("work", {"kind": KIND, "state": "queued"}, {"state": OWED})
    ran = {"checked": 0, "failed": 0, "cases": 0} if wired() else drain(store, cfg, platform, float(cfg.get("queue.run_seconds", 600)))
    left = backlog(store)
    stats = {"changes": len(changes), **ran, "pending": left["owed"], "oldest_hours": left["oldest_hours"]}
    blocked = controls.reruns_allowed(store, effective(cfg, store))
    if left["owed"] and blocked:
        stats["waiting_on"] = blocked
    activity(store, NAME, "sentinel.run", "", stats)
    return stats
