"""Metamorphic relations: change something that does not matter, and the verdict and its cause may not become different ones.
They may become "a person decides". And two that point one way: more doubt never makes a claim surer, and without a fault nobody is blamed.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Callable

from core import util
from fixtures.foundry import families, harness, render
from fixtures.foundry.spec import LAYERS, Scenario
from fixtures.foundry.world import WORLDS

BASE = ("control", "right_answer", "two_faults", "fault_and_bad_table", "proposed_causes", "raters_split", "unmodelled")


@dataclass(frozen=True)
class Relation:
    about: str
    change: Callable                    # (scenario, random) -> another scenario, or the hooks of harness.run
    judge: Callable                     # (result before, result after) -> None, or what is wrong
    criterion: str = "5"
    base: tuple = BASE


def _said(r) -> tuple:
    return r.said.verdict, r.said.sub_cause, tuple(sorted(c for c, _ in r.said.contributing))


def unchanged(a, b) -> str | None:
    if _said(a) == _said(b) or b.said.reviewed or a.said.reviewed:
        return None
    return f"{_said(a)} became {_said(b)}"


def exactly(a, b) -> str | None:
    """For a change of names, order or traffic: nothing at all may move, not even who is asked."""
    return None if (_said(a), a.said.reviewed) == (_said(b), b.said.reviewed) else f"{_said(a)}, reviewed {a.said.reviewed}, became {_said(b)}, reviewed {b.said.reviewed}"


def _no_surer(a, b) -> str | None:
    sure = lambda r: r.confidence or 0 if r.said.verdict == "ai_wrong" else 0  # noqa: E731
    return None if sure(b) <= sure(a) + 1e-9 else f"ai_wrong went from {sure(a)} to {sure(b)} when a stale table was added"


def _nobody_blamed(a, b) -> str | None:
    return None if b.said.verdict != "ai_wrong" or b.said.reviewed else f"still {_said(b)} with the fault taken out"


def _shuffled(s, r):
    def change(data):
        return {k: r.sample(rows, len(rows)) if k != "directory" else rows for k, rows in data.items()}
    return {"change": change}


def _in_two(s, r):
    """The same rows, landing in two runs of intake: what had happened by some moment first, and the rest later."""
    late, when = {}, {"traces": "request_time", "annotations": "created_at"}

    def change(data):
        moments = sorted({x["request_time"] for x in data["traces"]} | {x["created_at"] for x in data["annotations"]})
        cut = r.choice([m for m in moments if m >= data["annotations"][0]["created_at"]])
        for k, at in when.items():
            late[k] = [x for x in data[k] if x[at] > cut]
        return data | {k: [x for x in data[k] if x[at] <= cut] for k, at in when.items()}

    def prepare(store, platform):
        from intake import pipeline as intake
        for k, rows in late.items():
            if rows:
                store.append_source(harness.SOURCES[k], rows)
        intake.run(store, harness.base())
    return {"change": change, "prepare": prepare}


def _traffic(s, r):
    """Other people asking other things. Nothing is rated, so nothing about this complaint has changed."""
    def change(data):
        first = data["traces"][0]
        plain = {"status": "ok", "error": None, "tool_calls": [], "sql": None, "agent": first["agent"], "duration_ms": 900, "channel": "web", "cited_assets": []}
        when = util.parse_ts(first["request_time"])
        extra = [{"trace_id": f"x{k}", "request_time": util.iso(when - timedelta(minutes=11 * k + 5)), "conversation_id": f"x-{k}", "user": f"visitor-{k % 9}@example.invalid",
                  "request": {"question": f"How many meeting rooms does floor {k + 2} have?"}, "response": {"answer": f"Floor {k + 2} has {k + 3} meeting rooms."}, **plain} for k in range(r.randint(3, 15))]
        return data | {"traces": data["traces"] + extra}
    return {"change": change}


def _other(name):
    def change(s, r):
        return replace(s, **{name: r.choice([v for v in LAYERS[name] if v != getattr(s, name)])})
    return change


RELATIONS: dict[str, Relation] = {
    "renamed_company": Relation("another company's names over the same rows", lambda s, r: replace(s, company=(s.company + WORLDS * r.randint(1, 11)) % (WORLDS * 12)), exactly),
    "another_company": Relation("another company: other names for its columns too, and other rows", lambda s, r: replace(s, company=(s.company + r.randint(1, WORLDS - 1)) % (WORLDS * 12)), unchanged),
    "other_amounts": Relation("the same rows, with larger or smaller amounts", lambda s, r: replace(s, scale=(s.scale + r.randint(1, 4)) % 5), exactly),
    "rows_in_another_order": Relation("intake reads the same rows in another order", _shuffled, exactly),
    "two_batches": Relation("the same rows land in two runs of intake", _in_two, exactly),
    "unrelated_traffic": Relation("other people ask about other things", _traffic, exactly),
    "sql_rewritten": Relation("the same query, written another way", _other("sql"), unchanged),
    "dates_rewritten": Relation("the same period, written another way", _other("dates"), unchanged),
    "answer_reworded": Relation("the same figure in another sentence", _other("wording"), unchanged),
    "figure_reformatted": Relation("the same figure in another number style", _other("number"), unchanged),
    "question_reworded": Relation("the same question in other words", _other("question"), unchanged),
    "investigated_later": Relation("the case is worked three days later, when the tables have been put right", lambda s, r: replace(s, delay=0 if s.delay else 72), unchanged, "8",
                                    base=("control", "right_answer", "fault_and_bad_table", "upstream", "harmless_change")),
    "stale_table_added": Relation("an unrelated stale table is cited too", lambda s, r: replace(s, decoy="stale_unrelated"), _no_surer, base=("control", "proposed_causes", "two_faults")),
    "fault_removed": Relation("the same question without its fault", lambda s, r: replace(s, faults=(), page="found", definitions=1, conversation="single"), _nobody_blamed, base=("control", "proposed_causes", "two_faults", "unmodelled")),
}


def pairs(name: str, n: int, seed: int = 0):
    """`n` pairs: (before, after or hooks). Both are scenarios that hold what they say."""
    rel, r, out = RELATIONS[name], random.Random(f"{name}/{seed}"), []
    pools = [families.drawn(f, -(-2 * n // len(rel.base)) + 4, seed) for f in rel.base]
    for s in (s for group in zip(*pools) for s in group):
        if len(out) == n:
            break
        after = rel.change(s, r)
        if isinstance(after, Scenario):
            try:
                harness.planted(after)
            except (harness.NotPlanted, render.NotWritable):
                continue
            if after == s:
                continue
        out.append((s, after))
    return out


def broken(name: str, n: int, seed: int = 0, reruns: bool = False, rules: str = "current", part: int = 0, of: int = 1) -> tuple[int, list[dict]]:
    """How many pairs were tried, and those that break the relation. `part` of `of` takes a share of the same pairs."""
    rel, found, tried = RELATIONS[name], [], pairs(name, n, seed)[part::of]
    for k, (s, after) in enumerate(tried):
        a = harness.run(s, reruns, rules)
        b = harness.run(after, reruns, rules) if isinstance(after, Scenario) else harness.run(s, reruns, rules, **after)
        wrong = rel.judge(a, b)
        if wrong:
            found.append({"pair": k * of + part, "scenario": s.to_json(), "after": after.to_json() if isinstance(after, Scenario) else name, "wrong": wrong})
    return len(tried), found
