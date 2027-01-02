"""The fix pipeline: prove by rerun before and after, then watch.

No fix ships without a measured before and after. Both measurements can end without an answer: a proof that is not
clear is `inconclusive` and passes no gate, and a fix nobody reacted to is neither confirmed as useful nor blamed.
"""
from __future__ import annotations

import json
import logging

from agents.base import Ctx, rerun
from core.platform import LostLease
from core.store import StoreUnavailable
from board import cases
from core import approvals, controls, effect, intents, privacy, truth, util
from core.log import activity

WATCH_LOOKS = 2         # an unclear watch runs once more for the same time; each look may be wrong 2.5% of the time
CONTROL_MIN = 30        # answers people reacted to, before and after, that a comparison group needs
BENCH_ITEMS, FIRST_SETS, MOST_SETS = 12, 2, 72       # questions of the benchmark, sets of runs each gets with the fix, and what all of them may cost together
ROUNDS = 10             # how often a question in doubt is asked again, without the fix and with it
SURE, MOST_RUNS = 20, 60        # a question is settled when its runs are this many times likelier without harm than with half of its right answers lost
BROKEN_AFTER = 12       # so many runs without the fix, and fewer than a third of them right: that question has little to lose, and no more runs go to it
CHANGES = (*approvals.PROVABLE, "access_request", "data_incident")      # what is sent to change answers; the other types only tell somebody something

IN_DOUBT = {"disputed": "Two checks gave different figures for this question. The reruns are held against one of them, so a wrong answer can have passed here. ",
            "unsound": "A table the checked figure is worked out from may not have been right when this was asked. If it still is not, a wrong answer can have passed here. "}


def prove(ctx: Ctx, fix: dict, verdict: dict) -> dict:
    """Rerun the failing questions and the living benchmark without and with the fix."""
    store, cfg = ctx.store, ctx.cfg
    blocked = controls.reruns_allowed(store, cfg)
    if blocked:
        proof = {"status": "skipped", "reason": blocked}
        store.update("fixes", {"fix_id": fix["fix_id"]}, {"proof": proof})
        return proof
    store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "proving"})
    try:
        return _prove(ctx, fix, verdict)
    except (LostLease, StoreUnavailable):
        raise           # another worker's now, or the store may hold the finished proof as a step to complete (core/intents.py): touch nothing
    except BaseException:
        # A proof that could not finish leaves the fix as it was, so the retry proves it again.
        store.update("fixes", {"fix_id": fix["fix_id"], "state": "proving"}, {"state": "drafted"})
        raise


def _prove(ctx: Ctx, fix: dict, verdict: dict) -> dict:
    store, cfg = ctx.store, ctx.cfg
    candidate = {"type": fix["type"], "sub_cause": verdict.get("sub_cause"), "question": ctx.asked().question, "draft": fix["draft"], "patch": fix.get("patch")}
    asks = verdict.get("sub_cause") == "should_have_asked"
    least = float(cfg.setting("stats.min_effect"))

    hunted = {}
    for r in store.select("reruns", {"case_id": ctx.case["case_id"], "purpose": "hunt", "judge": "fail"}):
        hunted.setdefault(r["pattern_key"], r["question"])
    own = ctx.asked().question
    questions = [own] + [q for k, q in hunted.items() if k != ctx.case["pattern_key"]][:7]
    cost, expected = 0.0, {}

    def ask(question, value, purpose, seen=None, clarify=False, sides=(0, 1)) -> list[dict]:
        """One more set of runs without the fix (side 0) and one with it (side 1), added to what is already known."""
        nonlocal cost
        seen = seen or [_no_runs(), _no_runs()]
        for side in sides:
            extra = {"phase": "after", "candidate_fix": candidate} if side else {"phase": "before"}
            r = rerun(ctx, question, value, purpose, fix_id=fix["fix_id"], accept_clarification=clarify, **extra)
            cost += r["cost"]
            for k, n in (r.get("votes") or {r["judge"]: 1}).items():
                seen[side][k] = seen[side].get(k, 0) + n
        return seen

    for q in questions:
        expected[q] = None
        if not ctx.failed_turn():
            v = ctx.platform.verify(q, None, ctx.asked() if q == own else None)
            expected[q], cost = v.value, cost + v.cost

    # Every look adds one set of runs to every question. It stops as soon as the answer is clear.
    seen, reason, blocked = {}, None, None
    for look in range(len(effect.LOOKS)):
        if look and (blocked := controls.reruns_allowed(store, cfg)):
            break
        seen = {q: ask(q, expected[q], "prove", seen.get(q), asks) for q in questions}
        read = [(_score(b), _score(a)) for b, a in seen.values() if b["unknown"] < _runs(b) or a["unknown"] < _runs(a)]
        measured = effect.proof_verdict(read, look, least)
        if not read:
            reason = "no answer could be compared with a checked figure"
        elif all(b[0] == b[1] for b, _ in read):
            reason = "the questions did not fail when they were asked again, so there is nothing to show"
        if reason or measured["verdict"] != "unclear":
            break
    status = {"passed": "passed", "failed": "failed"}.get(measured["verdict"], "inconclusive") if not reason else "inconclusive"
    if status == "inconclusive" and not reason:
        more = effect.more_runs(read, least)
        reason = f"stopped before the answer was clear: {blocked}" if blocked else "the runs with and without the fix differ too little, or vary too much, to tell"
        reason += f". About {more} more runs would settle it if the answers go on like this" if more else "" if blocked else ". More runs of these questions would not change that"
    elif status == "failed" and not reason:
        reason = "the fix cannot be removing even half of the failures"
    failing = {"total": len(questions), "before_pass": sum(_majority(b) == "pass" for b, _ in seen.values()), "after_pass": sum(_majority(a) == "pass" for _, a in seen.values()),
               "looks": look + (not blocked), "unread": len(questions) - len(read), "runs": {"before": _total(read, 0), "after": _total(read, 1)}, **{k: measured[k] for k in ("gain", "low", "high", "p_value")}}
    rows = [{"key": ctx.case["pattern_key"] if q == own else ("zq" + privacy._tag(q, "REMOVED")) if cfg.flag("redaction_model") else privacy.key(q),
             "set": "failing", "before": _majority(b), "after": _majority(a)} for q, (b, a) in seen.items()]

    doubt = None if ctx.failed_turn() else truth.doubt({"findings": ctx.findings()})
    bench = None            # a fix that does not work is not worth asking the benchmark about
    if status == "passed":
        bench, more, trouble = _benchmark(ctx, ask)
        rows += more
        if bench["regressions"] or bench["worse_overall"]:
            status, reason = "failed", "questions that were right got worse with the fix"
        elif trouble or not bench["total"]:
            status, reason = "inconclusive", trouble or "no benchmark question could be asked, so harm is not ruled out"
    proof = {"status": status, "reason": reason, "failing": failing, "benchmark": bench,
             "improved": measured["verdict"] == "passed", "cost": round(cost, 3), "questions": rows, "identity": cfg.get("identities.hunter"),
             "figure_in_doubt": doubt, "caution": IN_DOUBT.get(doubt, "") + "Reruns use a service identity, so answers can differ from the original person's. " + _limits(bench)
                        + (" No question in it uses a source this case is about, so harm close to the fix was not looked for." if bench and bench["total"] and not bench["near"] else "")}
    intents.run(store, "fix.proved", ctx.case["case_id"], None, [           # never over a fix that moved on
        {"do": "move", "table": "fixes", "where": {"fix_id": fix["fix_id"], "state": "proving"}, "values": {"proof": proof, "state": "drafted"}},
        intents.log("prover", "fix.proved", fix["fix_id"], {"status": status, "reason": reason, "failing": failing, "benchmark": bench}, cost)])
    return proof


def _limits(bench: dict | None) -> str:
    """What this benchmark could miss, in the approver's words. docs/statistics.md has the numbers behind them."""
    if not bench or not bench["total"]:
        return "No benchmark question was asked, so harm to other questions was not looked for."
    if n := bench["unsettled"]:
        return (f"{n} of the {bench['total']} benchmark questions {'does' if n == 1 else 'do'} not always give the same answer, and the runs ran out before "
                f"{'it was' if n == 1 else 'they were'} settled: {'it' if n == 1 else 'one of them'} can have lost half of its right answers.")
    return ("A benchmark question that is mostly right today and lost half of its right answers is found about 19 times in 20. "
            "One that lost less can pass unnoticed.")


def _benchmark(ctx: Ctx, ask) -> tuple[dict, list[dict], str | None]:
    """Does the fix break questions that are right today?

    Each is asked six times with the fix, and one that is right every time is done: without the fix it could be no better.
    One that fails is in doubt, and from there on it is asked in pairs, without and with the fix, until the pairs say that it
    got worse, or that it did not, or the runs are used up. So the runs go where something can be wrong, those a question near the
    fix needs first. What is left of them goes to the questions whose answers vary anyway: a few runs of such a question look
    alike whether or not it lost half of its right answers. Those that stay open are counted (`unsettled`), and the approver is told."""
    store, cfg = ctx.store, ctx.cfg
    items = store.select("benchmark", {"state": "active"})
    mine, own = set(ctx.case["assets"] or []), ctx.asked().question
    near = lambda i: bool(set(i["assets"] or []) & mine)  # noqa: E731
    items.sort(key=lambda i: (not near(i), -round(util.similarity(i["question"], own), 2), i["benchmark_id"]))
    items, seen, doubt, sets, stop = items[:BENCH_ITEMS], {}, {}, 0, None
    for item in items:
        for _ in range(FIRST_SETS):
            if stop := controls.reruns_allowed(store, cfg):
                break
            seen[item["benchmark_id"]] = ask(item["question"], item["verified_value"], "benchmark", seen.get(item["benchmark_id"]), sides=(1,))
            sets += 1
            passes, runs = _score(seen[item["benchmark_id"]][1])
            if passes < runs:
                doubt[item["benchmark_id"]] = "unclear"
                break
        if stop:
            break
    items, asked = [i for i in items if i["benchmark_id"] in seen], len(items)
    pairs, together = {}, False
    for _ in range(ROUNDS):
        for item in [i for i in items if doubt.get(i["benchmark_id"]) == "unclear"]:
            if stop or "worse" in doubt.values() or sets + 2 > MOST_SETS or (stop := controls.reruns_allowed(store, cfg)):
                break
            k = item["benchmark_id"]
            pairs[k] = ask(item["question"], item["verified_value"], "benchmark", pairs.get(k))
            sets += 2
            doubt[k] = effect.harm(_score(seen[k][1]), _score(pairs[k][0]), _score(pairs[k][1]))
        together = bool(pairs) and effect.harm_together([(_score(b), _score(a)) for b, a in pairs.values()])
        if stop or together or "worse" in doubt.values() or sets + 2 > MOST_SETS or "unclear" not in doubt.values():
            break
    sure = lambda k: effect.halved(_score(seen[k][1]), *map(_score, pairs[k]))  # noqa: E731

    def unsettled(k, below=SURE) -> bool:
        right, runs = _score(pairs[k][0])
        return doubt[k] == "same" and sure(k) < below and (3 * right >= runs or runs < BROKEN_AFTER)
    while not (stop or together) and set(doubt.values()) == {"same"} and sets + 2 <= MOST_SETS and not controls.reruns_allowed(store, cfg):
        open_ = [i for i in items if i["benchmark_id"] in pairs and unsettled(i["benchmark_id"]) and _runs(pairs[i["benchmark_id"]][0]) < MOST_RUNS]
        if not open_:
            break
        item = min(open_, key=lambda i: sure(i["benchmark_id"]))
        k = item["benchmark_id"]
        pairs[k] = ask(item["question"], item["verified_value"], "benchmark", pairs[k])
        sets += 2
        if effect.harm(_score(seen[k][1]), *map(_score, pairs[k])) == "worse":
            doubt[k] = "worse"
        together = effect.harm_together([(_score(b), _score(a)) for b, a in pairs.values()])
    for k in [k for k in pairs if unsettled(k, 1)]:          # what came after the first look speaks for harm rather than against it
        doubt[k] = "unclear"
    results = list(doubt.values())
    rows = [{"key": i["pattern_key"], "set": "benchmark", "before": _majority(pairs[k][0]) if k in pairs else None, "after": _majority(pairs[k][1] if k in pairs else seen[k][1]),
             "near": near(i), "checked": doubt.get(k, "same")} for i in items for k in [i["benchmark_id"]]]
    out = {"total": len(items), "near": sum(r["near"] for r in rows), "before_pass": sum(r["before"] == "pass" for r in rows) if all(r["before"] for r in rows) and rows else None,
           "after_pass": sum(r["after"] == "pass" for r in rows), "regressions": results.count("worse"), "unclear": results.count("unclear"), "asked_again": len(pairs),
           "worse_overall": together, "sets": sets, "unsettled": sum(map(unsettled, pairs))}
    trouble = None
    if stop:
        left = asked - len(items) + results.count("unclear")
        trouble = f"the benchmark was cut short: {stop}. {left} of {asked} questions still have to be asked"
    elif out["unclear"]:
        trouble = f"{out['unclear']} benchmark question(s) may have got worse and more runs did not settle it: their answers vary with the fix and without it"
    return out, rows, trouble


def _no_runs() -> dict:
    return {"pass": 0, "fail": 0, "unknown": 0}


def _runs(v: dict) -> int:
    return sum(v.values())


def _score(v: dict) -> tuple[int, int]:
    return v["pass"], _runs(v)          # an answer that could not be read has not shown the right figure


def _majority(v: dict) -> str:
    return max(v, key=v.get)


def _total(read: list, side: int) -> list[int]:
    return [sum(r[side][0] for r in read), sum(r[side][1] for r in read)]


# ---- after a fix has shipped ----------------------------------------------------------------------
def watch(store, cfg, platform) -> list[dict]:
    """After the watch period, compare how often the region failed before and after the fix with questions the fix does not
    touch. A fix that did harm, or that cannot have helped, reopens its case. Each fix is judged on its own: a problem
    with one never stops the others. Once all have had their turn it is raised, so that the job shows it."""
    out, due = [], [f for f in store.select("fixes", {"state": "watching"}, order="handed_off_at asc") if (f["watch_until"] or "") <= util.iso()]
    shipped = _shipped(store) if due else []
    for fix in due:
        try:
            out.append(_settle(store, cfg, fix, shipped))
        except LostLease:
            raise
        except Exception as exc:        # still `watching`, so the next run takes it up where this one stopped
            logging.getLogger("arbiter").warning("the watch of fix %s could not finish: %s", fix["fix_id"], type(exc).__name__)
            out.append({"fix_id": fix["fix_id"], "verdict": None, "helped": None, "error": type(exc).__name__})
            _report(store, fix["fix_id"], type(exc).__name__)
    if any(o.get("error") for o in out):
        raise WatchIncomplete(out)
    return out


class WatchIncomplete(RuntimeError):
    """Some shipped fixes could not be judged. `results` holds what was decided for the others, which stands."""

    def __init__(self, results: list[dict]):
        self.results = results
        stuck = [f"{r['fix_id']} ({r['error']})" for r in results if r.get("error")]
        super().__init__(f"{len(stuck)} of {len(results)} watched fixes could not be judged: " + ", ".join(stuck[:10]))


def _report(store, fix_id: str, error: str) -> None:
    """Say on the board that nobody knows yet whether this fix helped: one alert until somebody has read it."""
    try:
        activity(store, "watcher", "fix.watch_failed", fix_id, {"error": error})
        if not store.first("alerts", {"kind": "invariant_broken", "subject": fix_id, "seen": False}):
            approvals.alert(store, "invariant_broken", f"The watch of a shipped fix could not finish ({error}). It is tried again at every run, and until then nobody knows whether the fix helped.", fix_id)
    except Exception:       # the store may be what failed: the job still ends red
        logging.getLogger("arbiter").warning("the failed watch of fix %s could not be recorded", fix_id)


def _settle(store, cfg, fix: dict, shipped: list[dict]) -> dict:
    """Judge one fix. The result is written first and the fix is confirmed last, so a run that dies in between is
    finished by the next one from the same result, and the case is reopened exactly once."""
    fix_id, case = fix["fix_id"], store.get("cases", fix["case_id"])
    result = fix.get("watch_result") or {}
    if not result.get("final"):
        result = _measure(store, cfg, fix, case, shipped, look=int(result.get("look") or 0) + 1)
        length = util.parse_ts(fix["watch_until"]) - util.parse_ts(fix["handed_off_at"])
        if not result["final"]:
            store.update("fixes", {"fix_id": fix_id, "state": "watching"}, {"watch_result": result, "watch_until": util.iso(util.now() + length)})
            activity(store, "watcher", "fix.watch_extended", fix_id, result)
            return {"fix_id": fix_id, **result}
        store.update("fixes", {"fix_id": fix_id, "state": "watching"}, {"watch_result": result})
    if result["helped"] is False:
        _reopen(store, fix, case, result)
        if fix["mode"] == "auto":
            approvals.suspend(store, cfg, fix["type"], "a shipped fix did not help", fix_id)
    if not store.first("activity_log", {"action": "fix.watched", "subject": fix_id}):
        activity(store, "watcher", "fix.watched", fix_id, result)
    store.update("fixes", {"fix_id": fix_id, "state": "watching"}, {"state": "confirmed"})
    return {"fix_id": fix_id, **result}


def _reopen(store, fix: dict, case: dict, result: dict) -> None:
    """Send the case back to be investigated, once, by the one way there is to reopen a case (board/cases.py)."""
    if intents.replay(store, case["case_id"]):          # an earlier run was cut short in the middle of this
        case = store.get("cases", case["case_id"])
    since = [a for a in store.select("activity_log", {"action": "case.reopened", "subject": case["case_id"]}) if a["time"] > fix["handed_off_at"]]
    mine = any((a["detail"] or {}).get("fix_id") == fix["fix_id"] for a in since)
    if case.get("reopened_by_fix") == fix["fix_id"] or (since and not mine):
        return              # done already, or a new complaint reopened it first and it is being worked on
    cases.reopen(store, case, "the fix did not help", "watcher", {"fix_id": fix["fix_id"], **result}, by_fix=fix["fix_id"])
    if (store.get("cases", case["case_id"]) or {}).get("reopened_by_fix") != fix["fix_id"]:
        raise RuntimeError("the case moved on while it was being reopened")         # the fix stays `watching`: the next run looks again


def _measure(store, cfg, fix: dict, case: dict, shipped: list[dict], look: int, together: bool = True) -> dict:
    """What happened to the region and to the questions the fix does not touch.

    For the question that opened the case, `before` starts after that answer. It was picked because it was bad, and the ones
    earlier than it because nobody had complained yet. What came after it was picked by nobody. The other questions of
    the region are there because reruns failed, not because of what people said, so their whole history counts.

    The same change is often sent for several cases, or a second time. Taken one by one, each send would hide the effect of
    the others, and nobody would ever learn whether the change works. They are judged as one: the questions of all of them,
    before the first was sent and after this one was.

    Only this change may differ between the two sides. When another one to the same questions was sent, or one was rolled
    back in that time, the days before or after it are left out, on both sides and for the comparison group too."""
    sent, now = fix["handed_off_at"], util.iso()
    same = _same_change(fix, _region(store, case), shipped) if together else []
    region = _region(store, case).union(*(s["keys"] for s in same))
    began = min([sent, *(s["at"][0] for s in same)])
    opened = _opened(store, [case, *([c for c in store.select("cases", {"case_id": ("in", sorted({s["case_id"] for s in same}))}, columns=["case_id", "turn_id", "turn_ids", "pattern_key"]) if c["case_id"] != case["case_id"]] if same else [])])
    again = max([a["time"] for a in store.select("activity_log", {"action": "case.reopened", "subject": case["case_id"]}, columns=["activity_id", "time"]) if a["time"] < began] + [""])
    start = max(util.iso(util.parse_ts(began) - (util.parse_ts(now) - util.parse_ts(began))), again)
    ours = {fix.get("fix_id"), *(s["fix_id"] for s in same)}
    others = [at for s in shipped if s["fix_id"] not in ours and s["keys"] & region for at in s["at"] if start < at < now]
    others += [at for s in same for at in s["at"][1:] if start < at < now]          # one of them taken back changes the answers too
    start, end = max([start, *(at for at in others if at < began)]), min([now, *(at for at in others if at >= began)])
    if same and end <= sent:         # all there is to see is from before this send: judged alone, and the other sends are other changes
        return _measure(store, cfg, fix, case, shipped, look, together=False)
    where, columns = {"time": (">", start)}, ["turn_id", "time", "pattern_key", "person_hash", "conversation_id"]
    between = lambda t: began <= t["time"] < sent         # noqa: E731      # some of it was in place, and some not yet
    asked = lambda more: [t for t in store.select("turns_redacted", {**where, **more}, columns=columns, order="time asc") if t["time"] <= end and not between(t)]  # noqa: E731
    near = asked({"domain": case["domain"]}) if case.get("domain") else []
    turns = [t for t in asked({"pattern_key": ("in", sorted(region))}) if t["time"] >= sent or t["time"] > opened.get(t["pattern_key"], "")]
    touched = region.union(*(s["keys"] for s in shipped if s["undone"] or s["at"][0] > start))
    before, after, silent = _counts(store, [{**t, "pattern_key": None} for t in turns], sent)       # the region is one question, asked in several ways
    control = _counts(store, [t for t in near if t["pattern_key"] not in touched], sent)
    against = "subject area"
    if min(control[0][1], control[1][1]) < CONTROL_MIN:
        control, against = _counts(store, [t for t in asked({}) if t["pattern_key"] not in touched], sent), "workspace"
    # No comparison group gives the widest range, so nothing is claimed: the whole workspace may have moved.
    e = effect.fix_effect(before, after, control[0], control[1], float(cfg.setting("stats.min_effect")), float(cfg.setting("stats.alpha")))
    # Where nobody ever approves an answer, every reaction is a complaint before and after, whatever the fix did.
    only_complaints = before[0] == before[1] and after[0] == after[1]
    helped = True if e["verdict"] == "helped" else False if e["verdict"] == "harmed" or (e["no_use"] and not only_complaints) else None
    note = {True: "fewer failures than the untouched questions explain", False: "more failures than before" if e["verdict"] == "harmed" else "a useful improvement is ruled out",
            None: "another fix to the same questions came too close to tell the two apart" if others else "nobody reacted to an answer after the fix" if not after[1] else "people only complained, before and after" if only_complaints else "too few reactions to tell"}[helped]
    return {**e, "helped": helped, "note": note, "before": util.share(*before), "after": util.share(*after), "turns_before": before[1], "turns_after": after[1], "silent_after": silent,
            "control_before": util.share(*control[0]), "control_after": util.share(*control[1]), "compared_with": against if min(control[0][1], control[1][1]) else None,
            "other_fixes": len(others), "sent_together": len(same) + 1,
            "look": look, "final": helped is not None or look >= WATCH_LOOKS or end < now}        # waiting adds nothing once another fix has taken over


def _same_change(fix: dict, region: set[str], shipped: list[dict]) -> list[dict]:
    """The other sends of the very same change that reach the same questions, directly or through one another."""
    left, out = [s for s in shipped if s["fix_id"] != fix.get("fix_id") and s["change"] == _change(fix) and s["change"][1]], []
    while near := [s for s in left if s["keys"] & region]:
        out, left = out + near, [s for s in left if s not in near]
        region = region.union(*(s["keys"] for s in near))
    return out


def _change(fix: dict) -> tuple:
    """What makes two sends the same change. A title alone does not: the instruction for last month is not the one for last quarter."""
    return fix.get("type"), fix.get("title"), json.dumps(fix.get("patch"), sort_keys=True)


def _opened(store, members: list[dict]) -> dict[str, str]:
    """For the question of each case, when the answer was given that opened it. After the first send nothing is left out."""
    first = {(c["turn_ids"] or [c["turn_id"]])[0]: c["pattern_key"] for c in members}
    out: dict[str, str] = {}
    for t in store.select("turns_redacted", {"turn_id": ("in", sorted(k for k in first if k))}, columns=["turn_id", "time"]):
        out[first[t["turn_id"]]] = max(out.get(first[t["turn_id"]], ""), t["time"])
    return out


def _region(store, case: dict) -> set[str]:
    """The questions a fix is meant to change: the case's own and the failing ones the Hunter found around it."""
    keys = {case["pattern_key"]}
    for f in store.select("findings", {"case_id": case["case_id"], "claim": "failure_region"}):
        keys.update(f["value"].get("failing_keys") or [])
    return keys - {None}


def _shipped(store) -> list[dict]:
    """Every fix that was sent to change answers: when that happened and when it was undone (`at`), and its questions. No
    comparison group may contain them, and a watch over the same questions must not take its effect for its own."""
    fixes = [f for f in store.select("fixes", {"type": ("in", list(CHANGES))}, columns=["fix_id", "case_id", "state", "handed_off_at", "type", "title", "patch"]) if f["handed_off_at"]]
    back: dict[str, list[str]] = {}
    for a in store.select("activity_log", {"action": ("in", ["fix.rolled_back", "fix.undone_by_hand"])}, columns=["activity_id", "subject", "time"]) if any(f["state"] == "reverted" for f in fixes) else []:
        back.setdefault(a["subject"], []).append(a["time"])
    ids = sorted({f["case_id"] for f in fixes})
    keys = {c["case_id"]: {c["pattern_key"]} for c in store.select("cases", {"case_id": ("in", ids)}, columns=["case_id", "pattern_key"])} if ids else {}
    for f in store.select("findings", {"case_id": ("in", ids), "claim": "failure_region"}, columns=["case_id", "value"]) if ids else []:
        keys.setdefault(f["case_id"], set()).update(f["value"].get("failing_keys") or [])
    return [{"fix_id": f["fix_id"], "case_id": f["case_id"], "change": _change(f), "at": [f["handed_off_at"], *back.get(f["fix_id"], [])], "undone": f["state"] == "reverted", "keys": keys.get(f["case_id"], set()) - {None}} for f in fixes]


def _counts(store, turns: list[dict], sent: str) -> tuple[tuple[int, int], tuple[int, int], int]:
    """(failures, people heard) before and after the fix was sent, and how many later answers nobody reacted to. A person counts
    once for a question on each side, with the last thing they said. `turns` come in the order of time."""
    seen = {s["turn_id"]: effect.outcome(s["basis"]) for s in store.select("scores", {"turn_id": ("in", [t["turn_id"] for t in turns])}, columns=["turn_id", "basis"])} if turns else {}
    said = [(t["time"] >= sent, (t.get("person_hash") or t.get("conversation_id") or t["turn_id"], t["pattern_key"]), seen.get(t["turn_id"])) for t in turns]
    before, after = (effect.tally(effect.last_word((who, failed) for late, who, failed in said if late == side)) for side in (False, True))
    return before, after, sum(late and failed is None for late, _, failed in said)
