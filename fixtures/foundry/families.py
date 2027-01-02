"""The kinds of scenario. A family fixes what it is about and leaves every other choice free, so one family is many inputs.

More families can be loaded from a path outside the repository, given by the environment variable `ARBITER_FAMILIES`:
a Python file, or a folder of them, each with `FAMILIES = {name: Family(...)}`. The hidden families come in that way.
Such a file can also bring what no visible family has, and its families then draw it by name:

    FAULTS = {kind: NewFault(...)}                a fault in the answer or in the rows
    WORDING = {name: (big, name, when, where, v) -> sentence}
    QUESTION = {name: "What was {m} {w}{g}?"}     SQL = {name: (plain statement) -> statement}
    REMARK = {name: (figure given, true figure) -> remark}
"""
from __future__ import annotations

import collections
import importlib.util
import os
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from fixtures.foundry import calendar as cal
from fixtures.foundry import oracle, plan, render, spec, world
from fixtures.foundry.spec import AI, CORRECTED, DATA, FAILED, FAULTS, LAYERS, METRICS, SEGMENTS, Fault, Scenario, problem

ENV = "ARBITER_FAMILIES"
CORE = ("source", "agent", "measure", "window", "knowledge", "ask") + FAILED                 # causes in use today
PROPOSED = ("aggregate", "filter", "join", "unit", "context")                                # causes an admin has still to approve
DAMAGE = tuple(DATA)
HARD_WORDING = ("as_of", "count_first", "year_first", "before_after", "breakdown", "range_note")
HARD_SQL = ("bare_table", "cte", "subquery", "two_ctes", "renamed", "case_when", "filter_clause", "cast", "backticks", "round_coalesce", "group_by_all")


@dataclass(frozen=True)
class Family:
    """`draw(r)` returns the choices the family fixes. `criterion` is the line of the enterprise bar it measures. `reruns` are the
    modes it says anything about: Genie cannot be away during a rerun where reruns are off."""
    about: str
    draw: Callable[[random.Random], dict]
    criterion: str = "1"
    seen_as: str = ""                 # which review finding it stands for, where there is one
    reruns: tuple = (False, True)


@dataclass(frozen=True)
class NewFault:
    """A fault the visible list does not have. `change(plan, how)` puts it into the query plan (`Plan.wrap` is SQL around the
    total), or `rows(hit, conditions, amount, gross)` puts it into the table, for the rows where `hit` holds. `cause` is its name
    in the taxonomy; without one the fault has no name, and only a person can settle the case."""
    hows: tuple
    change: Callable | None = None
    rows: Callable | None = None
    cause: str | None = None


def pick(r: random.Random, *kinds: str) -> tuple:
    """One fault of each kind given, each with a random way of showing."""
    return tuple(sorted(Fault(k, r.choice(FAULTS[k])) for k in kinds))


def one(r, kinds) -> tuple:
    return pick(r, r.choice(kinds))


def surface(r: random.Random) -> dict:
    """Everything a family may leave open: what is asked, when, and how it is all written."""
    window = r.choice(tuple(cal.WINDOWS))
    return {"metric": r.choice(tuple(METRICS)), "window": window, "segment": r.choice(SEGMENTS), "clock": r.choice(LAYERS["clock"]), "fiscal": r.choice((2, 4, 7, 10)) if window in cal.FISCAL else 1,
            "question": r.choice(LAYERS["question"]), "wording": r.choice(LAYERS["wording"]), "number": r.choice(LAYERS["number"]), "sql": r.choice(LAYERS["sql"]), "dates": r.choice(LAYERS["dates"]),
            "remark": r.choice(LAYERS["remark"]), "cited": r.choice(("read", "read", "with_dimension", "with_unrelated")), "told": r.choice(LAYERS["told"]), "raters": r.choice(("alone", "alone", "agree"))}


def fit(d: dict) -> Scenario:
    """Choices that follow from the faults: a missing page, a second definition, the conversation a lost filter needs, a failed turn's plain text."""
    kinds = {f.kind: f.how for f in d.get("faults", ())}
    if "knowledge" in kinds:
        d["page"] = "absent"
    if "definition" in kinds:
        d["definitions"] = 2
    if "context" in kinds:
        d["conversation"] = "switch" if kinds["context"] == "over" else "follow_up"
        d["segment"] = None if kinds["context"] == "over" else d.get("segment") or "region"
    if "context" in kinds or d.get("access") == "row_filter":
        d["raters"] = "alone"                             # nobody else saw what this person saw
    if set(kinds) & set(FAILED):
        d |= {"wording": "plain", "number": "commas", "sql": "alias", "dates": "range"}
    return Scenario(company=d.pop("company", 0), scale=d.pop("scale", 0), **d)


def _faults(kinds, **more):
    return lambda r: {"faults": one(r, kinds), **{k: (r.choice(v) if isinstance(v, tuple) else v) for k, v in more.items()}}


def _none(**more):
    return lambda r: {"faults": (), **{k: (r.choice(v) if isinstance(v, tuple) else v) for k, v in more.items()}}


def _pair(first, second):
    def draw(r):
        a = r.choice(first)
        return {"faults": pick(r, a, r.choice([k for k in second if k != a]))}
    return draw


def _outage(*places):
    return lambda r: {"faults": one(r, CORE + DAMAGE), "outage": r.choice(places), "outage_at": r.choice(LAYERS["outage_at"][1:])}


ANSWERED = tuple(k for k in AI if k not in FAILED)
STEADY = tuple(k for k in ANSWERED if k not in ("context",))
ERRORS = tuple(k for k in LAYERS["checker"] if k not in ("right", "none", "noise"))
FAMILIES: dict[str, Family] = {
    "control": Family("one plain fault, every piece of evidence there", _faults(CORE + DAMAGE[:5], told="full"), "2", "00 control"),
    "right_answer": Family("the answer was right and the person was not", _none(), "1"),
    "proposed_causes": Family("one fault whose cause no admin has approved yet", _faults(PROPOSED), "1"),
    "two_faults": Family("two faults in the answer", _pair(STEADY, STEADY), "6", "03 wrong source and wrong period"),
    "fault_and_bad_table": Family("a fault in the answer, read from an unsound table", _pair(STEADY, DAMAGE), "6", "01 and 02"),
    "three_faults": Family("three faults at once", lambda r: {"faults": pick(r, *r.sample(STEADY, 2), r.choice(DAMAGE + STEADY))}, "6"),
    "two_definitions": Family("two certified definitions, and the answer used the other one", _faults(("definition",), raters=("alone", "agree", "split"), metric=("net_amount", "avg_amount")), "1", "04 two definitions"),
    "checker_wrong": Family("the answer was right and the checker was not", _none(checker=ERRORS), "9", "05 checker off by a constant factor"),
    "checker_wrong_too": Family("the answer was wrong, and so was the checker", _faults(CORE[:6], checker=ERRORS), "9"),
    "checker_silent": Family("nothing to check the answer against", _faults(STEADY + DAMAGE, checker="none"), "1"),
    "harmless_change": Family("a right answer, and a harmless operation on the table that morning", _none(change=LAYERS["change"][1:]), "8", "06 benign rebuild"),
    "figure_corrected": Family("a right answer, and that morning the owner of the table corrected its amounts", _none(change=CORRECTED, metric=("net_amount", "avg_amount")), "8"),
    "other_table_stale": Family("a right answer, and a stale table that does not feed it", _none(decoy=LAYERS["decoy"][1:]), "8", "07 second cited table"),
    "fault_beside_decoys": Family("a fault in the answer, beside a harmless change or an unrelated stale table", _faults(STEADY, change=LAYERS["change"], decoy=LAYERS["decoy"][1:]), "8"),
    "upstream": Family("the table behind the table stopped loading", lambda r: {"faults": pick(r, "upstream_stale"), "decoy": r.choice(LAYERS["decoy"][:2] + LAYERS["decoy"][3:])}, "8"),
    "bad_table_beside_decoys": Family("an unsound table, and another that only looks it", _faults(DAMAGE[:5], decoy=("stale_unrelated", "stale_side_column")), "8"),
    "figure_not_first": Family("a right answer that states another number before the figure", _none(wording=HARD_WORDING), "4", "08 another number first"),
    "sql_dress": Family("a wrong or missing definition, and SQL written another way", _faults(("knowledge", "measure"), sql=HARD_SQL), "5", "09, 10 and 11"),
    "page_missed": Family("the definition page is there and the search did not find it", _faults(("measure", "source", "window", "aggregate"), page="missed"), "1", "12 ontology search misses the page"),
    "intermittent": Family("the fault shows only some of the time", _faults(STEADY, repeat=("flaky_10", "flaky_50")), "1", "13 right half the time"),
    "dropped_segment": Family("the answer left the segment out", lambda r: {"faults": (Fault("filter", "no_segment"),), "segment": r.choice(SEGMENTS[1:]), "page": r.choice(LAYERS["page"])}, "1", "14 and 15"),
    "unmodelled": Family("a fault that has no name in the taxonomy", lambda r: {"faults": pick(r, "unmodelled"), "metric": r.choice(("net_amount", "net_amount", "avg_amount", "row_count"))}, "7", "unknown faults"),
    "row_filter": Family("this person is allowed to see part of the table", _none(access="row_filter"), "1", "row filter"),
    "follow_up": Family("a fault in the answer to a follow-up question", _faults(tuple(k for k in STEADY if k != "ask"), conversation="follow_up", segment=SEGMENTS[1:]), "1", "follow-up question"),
    "lost_context": Family("the answer forgot what the conversation had set", _faults(("context",)), "1"),
    "units": Family("the right figure in the wrong unit", _faults(("unit",)), "4", "answer in millions or as a fraction"),
    "raters_split": Family("teams rate the same answer differently", lambda r: {"faults": one(r, STEADY) if r.random() < 0.5 else (), "raters": r.choice(("split", "small_split"))}, "1"),
    "outage": Family("the checker, the ontology, the table history or the store fails once while the case is worked", _outage("verify", "verify", "describe", "asset_health", "asset_health", "resolve", "store"), "16"),
    "rerun_outage": Family("Genie fails once while a question is run again", _outage("ask"), "16", reruns=(True,)),
    "delayed": Family("the case is worked hours or weeks later, and the table has been repaired", _faults(DAMAGE + ("window", "measure"), delay=LAYERS["delay"][1:]), "8"),
    "sparse_context": Family("the ontology gives a name and an owner and nothing else, as the adapter does today", _faults(STEADY + DAMAGE, context="sparse"), "1"),
    "policy_unknown": Family("a policy sits on the table, or cannot be read", _faults(STEADY + DAMAGE, access=("policy_only", "unknown")), "1"),
}


_loaded: dict = {}
KNOWN_CAUSES = frozenset(oracle.CAUSE.values())
BUILT_IN = {"fault": tuple(FAULTS), **{k: tuple(v) for k, v in LAYERS.items()}}


def _admit(module) -> None:
    """Make known what a file brings with its families. Nothing visible may be replaced."""
    for kind, f in getattr(module, "FAULTS", {}).items():
        if kind in BUILT_IN["fault"] or not f.hows or bool(f.change) == bool(f.rows) or f.cause and f.cause not in KNOWN_CAUSES:
            raise ValueError(f"fault {kind}: a new name, its ways of showing, one of `change` and `rows`, and a known cause or none")
        FAULTS[kind] = tuple(f.hows)
        if f.rows:
            DATA[kind], world.ROWS[kind] = tuple(f.hows), f.rows
        else:
            plan.CHANGES[kind] = f.change
        if f.cause or f.rows:
            oracle.CAUSE[kind] = f.cause or "data_wrong"
    for attribute, place in (("WORDING", render.SENTENCES), ("QUESTION", render.QUESTIONS), ("SQL", render.STYLES), ("REMARK", render.REMARKS)):
        for name, make in getattr(module, attribute, {}).items():
            layer = attribute.lower()
            if name in BUILT_IN[layer]:
                raise ValueError(f"{layer} {name} exists already")
            place[name], spec.MORE[layer] = make, tuple(dict.fromkeys(spec.MORE.get(layer, ()) + (name,)))


def extra() -> dict[str, Family]:
    """Families from outside the repository. A name that is already taken is refused: nothing may replace a visible family."""
    where = os.environ.get(ENV)
    if not where:
        return {}
    root, out = Path(where), {}
    files = sorted(root.glob("*.py")) if root.is_dir() else [root]
    if not files or not all(f.is_file() for f in files):
        raise FileNotFoundError(f"{ENV} points at no family file")
    seen = tuple((str(f), f.stat().st_mtime_ns) for f in files)
    if seen in _loaded:
        return _loaded[seen]
    for f in files:
        found = importlib.util.spec_from_file_location(f"extra_families_{f.stem}", f)
        module = importlib.util.module_from_spec(found)
        found.loader.exec_module(module)
        _admit(module)
        for name, family in module.FAMILIES.items():
            if name in FAMILIES or name in out:
                raise ValueError(f"family {name} exists already")
            out[name] = family
    _loaded[seen] = out
    return out


def everything() -> dict[str, Family]:
    return {**FAMILIES, **extra()}


def drawn(name: str, n: int, seed: int = 0, tries: int = 400, refused: collections.Counter | None = None) -> list[Scenario]:
    """`n` scenarios of one family, each a new signature and each checked to hold the fault it says: an outage has to happen, too.
    The same seed gives the same list. `refused` counts why others were not taken."""
    from fixtures.foundry import harness
    family, r = everything()[name], random.Random(f"{name}/{seed}")
    seen, out, refused = set(), [], collections.Counter() if refused is None else refused
    for k in range(n * tries):
        if len(out) >= n or not out and k > 20_000:
            break
        s = fit({**surface(r), "company": r.randrange(72), "scale": r.randrange(5), **family.draw(r)})
        if s.signature() in seen or problem(s):
            refused[problem(s) or "the same input again"] += 1
            continue
        try:
            facts = harness.planted(s)
        except (harness.NotPlanted, render.NotWritable) as e:
            refused[f"{type(e).__name__}: {e}"] += 1
            continue
        if s.outage != "none" and not harness.strikes(s, family.reruns, facts):
            refused["the outage never came"] += 1
            continue
        seen.add(s.signature())
        out.append(s)
    return out
