"""The living benchmark: thumbs-up answers and expert-verified corrections.

Each item is re-verified on a schedule. One whose figure moved with the data is
updated; one the checker can no longer compute is retired.
"""
from __future__ import annotations

import re

from core import controls, util
from core.log import activity
from core.platform import Asked, Verified, asked, stated

RELATIVE = re.compile(r"\b(last|this|current|previous|past|year to date|ytd|today|yesterday|recent)\b", re.I)


def can_check(cfg) -> bool:
    """Whether any checker is switched on. Without one nothing can be verified, which is no reason to retire anything."""
    return cfg.sim or cfg.flag("genie_code_task") or cfg.flag("metric_view_verifier")


def same_request(want: Asked, got: Verified) -> bool:
    """False when the checker says it measured another period or segment than was asked for. What it does not say is not held against it."""
    pairs = ((want.window_start, got.period_start), (want.window_end, got.period_end), (want.segment, got.segment))
    return all(a is None or b is None or str(a).lower() == str(b).lower() for a, b in pairs)


def compared(cfg, want: Asked, text: str | None, v: Verified, scale_is_wrong: bool = False) -> tuple[bool | None, float | None, float | None]:
    """An answer beside a check of the same question: (does it state that figure, its own figure, the check's figure in the
    same terms). "12.5%" and a check of 0.125 held as a fraction are one figure. None, as with the Verifier: nothing can be read,
    the digits agree only when they are grouped another way, or the two differ by a bare change of scale that nobody confirmed (`scale_is_wrong`: somebody did, for this question)."""
    from agents.verifier import reading
    from agents.verifier.agent import SCALES
    from core import answer, certified
    tol, known = cfg.threshold("judge_tolerance", 0.02), certified.metrics(cfg).get(want.metric or "")
    said = reading.read(text, want.question, want.metric, (known.unit if known else None) or v.unit, want.segment)
    if said.value is None or v.value is None:
        return None, said.value, v.value
    held = answer.unit_name(v.unit) or answer.unit_name(known.unit if known else None)
    here = said.beside(v.value, held)
    same = lambda x: util.same_number(x, v.value, tol) is True  # noqa: E731
    unclear = held is None and here.unit == "percent" and 0 < abs(v.value) < 1          # "0.5%" and a check of 0.5: half a percent, or a half?
    agrees = same(here.value)
    if unclear if agrees else any(map(same, here.other)) or not scale_is_wrong and any(same(here.value * f) for f in SCALES if here.value):
        agrees = None
    return agrees, said.value, v.value if here.value == said.value or not here.value else v.value * said.value / here.value


def refresh(store, cfg, platform, item: dict, retire: bool = True) -> tuple[str, Verified]:
    """Check one item's figure again and store what it is now. Returns (same | moved | retired | unsettled, the check).

    `retired`: the checker says it cannot compute this one. With `retire=False` that is said and the item is left alone.
    `unsettled`: the checker ran and failed, or measured something else. The item is left as it was and stays due.
    An outage is raised, and changes nothing."""
    want = platform.resolve([{"question": item["question"], "time": util.iso()}])
    v = platform.verify(item["question"], None, want)
    if v.value is None and v.reason in ("no_route", "no_number"):
        if retire:
            store.update("benchmark", {"benchmark_id": item["benchmark_id"]}, {"state": "retired"})
        return "retired", v
    if v.value is None or not same_request(want, v):
        return "unsettled", v
    store.update("benchmark", {"benchmark_id": item["benchmark_id"]}, {"verified_value": v.value, "last_verified": util.iso()})
    return ("same" if util.same_number(v.value, item["verified_value"], cfg.threshold("judge_tolerance", 0.02)) else "moved"), v


def add(store, question: str, value: float, source: str, assets=None) -> str | None:
    from core import privacy
    key = privacy.key(question)
    if not key or value is None:
        return None
    existing = store.select("benchmark", {"pattern_key": key}, limit=1)
    if existing:
        store.update("benchmark", {"benchmark_id": existing[0]["benchmark_id"]}, {"verified_value": value, "last_verified": util.iso(), "state": "active", "source": source})
        return existing[0]["benchmark_id"]
    bid = util.new_id("bm")
    store.insert("benchmark", {"benchmark_id": bid, "question": question, "pattern_key": key, "verified_value": value,
                               "verified_answer": None, "source": source, "assets": assets or [], "last_verified": util.iso(),
                               "time_sensitive": bool(RELATIVE.search(question)), "state": "active", "created_at": util.iso()})
    return bid


def harvest(store, cfg, platform, limit: int = 150) -> dict:
    """Thumbs-up answers that an independent check agrees with become benchmark items."""
    stats = {"considered": 0, "added": 0, "disagreed": 0}
    if not can_check(cfg):
        stats["skipped"] = "no verifier route is switched on"
        return stats
    have = {b["pattern_key"] for b in store.select("benchmark", columns=["pattern_key"])}
    ups = [s["turn_id"] for s in store.select("signals", {"thumb": "up"})]
    cost = 0.0
    for turn in store.select("turns", {"turn_id": ("in", ups)}, order="time desc"):
        if stats["considered"] >= limit:
            break
        if turn["pattern_key"] in have or privacy_risk(turn["question"]):
            continue
        if not re.search(r"\d", turn["answer"] or ""):
            continue
        question = asked(store, platform, turn)         # a follow-up is stored as the full question it stood for
        if stated(cfg, question, turn["answer"]) is None:
            continue
        stats["considered"] += 1
        have.add(turn["pattern_key"])
        v = platform.verify(question.question, turn["time"], question)
        cost += v.cost
        agrees = compared(cfg, question, turn["answer"], v)[0]
        if v.value is None or agrees is None or not same_request(question, v):
            stats["not_compared"] = stats.get("not_compared", 0) + 1
        elif agrees and not privacy_risk(question.question):
            add(store, question.question, v.value, "thumbs_up", turn["cited_assets"])
            stats["added"] += 1
        else:
            stats["disagreed"] += 1
    activity(store, "benchmark", "benchmark.harvest", "", stats, cost)
    return stats


def privacy_risk(question: str) -> bool:
    from core import privacy
    return any(label != "NAME?" for _, _, label in privacy._spans(question or ""))


def reverify(store, cfg, platform, max_age_days: int = 7) -> dict:
    """Re-verify items on a schedule. An item whose figure moved is updated; one that cannot be verified is retired, but only by
    a run that could verify something else. A checker that can compute nothing at all has been switched, moved or broken:
    that says nothing about the questions, and they are kept."""
    gone: list[str] = []
    stats, cost = {"checked": 0, "moved": 0, "retired": 0}, 0.0
    if not can_check(cfg):
        return {**stats, "skipped": "no verifier route is switched on"}
    cutoff = util.ago(days=max_age_days)
    for item in store.select("benchmark", {"state": "active"}):
        if (item["last_verified"] or "") > cutoff and not item["time_sensitive"]:
            continue
        if controls.stopped(store):
            break
        what, v = refresh(store, cfg, platform, item, retire=False)
        cost += v.cost
        if what == "retired":
            gone.append(item["benchmark_id"])
        stats["checked"] += 1
        if what != "same":
            stats[what] = stats.get(what, 0) + 1
    if gone and stats["checked"] == len(gone) + stats.get("unsettled", 0):
        stats["retired"], stats["kept"] = 0, len(gone)
    elif gone:
        store.update("benchmark", {"benchmark_id": ("in", gone)}, {"state": "retired"})
    activity(store, "benchmark", "benchmark.reverify", "", stats, cost)
    return stats
