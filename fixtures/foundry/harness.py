"""One scenario through the real product: intake, the queue, the agents, the rules. Then the oracle's judgement.

The harness feeds the product what a workspace would (trace rows, thumbs, a directory) and reads back what a person
would see (the verdict, its other causes, whether somebody is asked). It never tells the product what was planted.
"""
from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass, field, replace
from datetime import timedelta
from pathlib import Path

from board.schema import PROPOSED_SUB_CAUSES
from core import approvals, learning, pipeline, queue, util
from core.config import Config
from core.log import set_setting
from core.store import SqliteStore, StoreUnavailable
from fixtures.foundry import calendar as cal
from fixtures.foundry import oracle, render
from fixtures.foundry.plan import neighbours
from fixtures.foundry.platform import ScenarioPlatform
from fixtures.foundry.spec import DATA, FAILED, Scenario, problem
from intake import pipeline as intake
from rules import engine

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {"traces": "src_traces", "annotations": "src_annotations", "audit": "src_audit", "directory": "src_directory"}
TOLERANCE, CLEAR = 0.02, 0.06        # a planted fault must move the figure at least three times as far as the judge allows
RULES = {"current": None, "v2": ROOT / "rules" / "challenger.yaml", "approved": ROOT / "rules" / "challenger.yaml"}      # approved: the new rule set with every sub-cause that waits for an admin
MINE, THEIRS, SMALL = "alpha_desk", "beta_desk", "tiny_desk"
_ready: dict = {}


class NotPlanted(ValueError):
    """The scenario does not hold what it says: a fault that moves nothing, or two that cancel out."""


@dataclass
class Result:
    scenario: Scenario
    outcome: str                      # right | asked | wrong | partial | unasked | stuck
    correct: bool
    said: oracle.Said
    truth: oracle.Truth
    rule: str | None = None
    confidence: float | None = None
    reasons: tuple = ()
    state: str | None = None
    claims: tuple = ()
    statements: int = 0
    cost: float = 0.0
    ms: float = 0.0                   # processor time, so that a busy machine does not change it
    struck: bool | None = None        # a planned outage: did it happen? None when none was planned
    named_origin: bool | None = None  # data faults: was the unsound table that was named the one at fault?
    detail: dict = field(default_factory=dict)

    @property
    def escaped(self) -> bool:
        return self.outcome in oracle.ESCAPES

    def behaviour(self) -> tuple:
        """What the system did, for counting distinct behaviours: the kinds of finding, the rule, the verdict, the review reasons, the end state."""
        return (self.claims, self.rule, self.said.primary, self.said.contributing, self.reasons, self.state)


def _same(a, b, tol=TOLERANCE) -> bool:
    return a is not None and b is not None and abs(a - b) <= tol * max(abs(a), abs(b), 1e-9)


def planted(s: Scenario, cfg=None) -> dict:
    """Check the scenario against its own tables, and return its figures. Raises `NotPlanted` or `render.NotWritable`."""
    bad = problem(s)
    if bad:
        raise NotPlanted(bad)
    p = ScenarioPlatform(cfg or base(), None, s)
    i, when = p.intent, p.at
    if s.decoy == "stale_after_period" and (p.at - cal.asked_at(s.clock).replace(hour=0, minute=0)).total_seconds() >= 0:
        period = cal.period(s.window, when.date(), s.fiscal)
        if (when.date() - period.end).days < 3:
            raise NotPlanted("the period was still open when the load stopped")
    if s.how("source") == "raw" and s.has("upstream_stale"):
        raise NotPlanted("the answer was read from the upstream table itself")
    p.broken = False
    true = p.figure(p.plan(i, when), when)
    p.broken = True
    given = p.genie(i, when, standalone=False, person=True)
    if true is None or abs(true) < 1e-9:
        raise NotPlanted("no rows")
    if s.has(*FAILED):
        return {"true": true, "given": None, "turn": given, "platform": p}
    if given["value"] is None:
        raise NotPlanted("no rows")
    render.question(i, s.question, p.c, when, s.fiscal)
    shown = given["value"] / render.SIZE.get(s.how("unit"), 1.0)
    if not s.faults and s.access != "row_filter":
        if not _same(shown, true):
            raise NotPlanted("the answer is not right")
        return {"true": true, "given": shown, "turn": given, "platform": p}
    if _same(shown, true, CLEAR):
        raise NotPlanted("the faults cancel out")
    if len(s.faults) > 1:                                 # each fault, taken away on its own, must change the answer
        for f in s.faults:
            q = ScenarioPlatform(cfg or base(), None, s)
            q.s = s.without(f.kind)
            if f.kind in DATA:
                q.bad = None
            less = q.genie(i, when, standalone=False, person=True)
            v = None if less["value"] is None else less["value"] / render.SIZE.get(q.s.how("unit"), 1.0)
            if v is not None and _same(v, shown, CLEAR):
                raise NotPlanted(f"{f.kind} changes nothing here")
    return {"true": true, "given": shown, "turn": given, "platform": p}


def base() -> Config:
    if "cfg" not in _ready:
        os.environ.setdefault("ARBITER_MODE", "sim")
        _ready["cfg"] = Config.load()
    return _ready["cfg"]


def accepted(rules: str) -> tuple[dict | None, list[str]]:
    """(the rule set, the sub-causes beyond the first eight) that an admin has approved in this mode. `approved:wrong_filter` is the
    new rule set with that one sub-cause."""
    name, _, only = rules.partition(":")
    unknown = {*filter(None, only.split("+"))} - set(PROPOSED_SUB_CAUSES)
    if name not in RULES or unknown or only and name != "approved":
        raise ValueError(f"no such mode: {rules}")
    path = RULES[name]
    return path and engine.load_rules(path), only.split("+") if only else list(PROPOSED_SUB_CAUSES) if name == "approved" else []


def _store(reruns: bool, rules: str = "current") -> SqliteStore:
    """A fresh store with the schema and the settings an admin would have made. Copied from one prepared store: far cheaper than building it."""
    key = reruns, rules
    if key not in _ready:
        cfg, st = base(), SqliteStore(":memory:")
        util.set_clock(cal.asked_at("leap_day") - timedelta(days=30))
        try:
            st.ensure_schema()
            set_setting(st, "sources", {k: {"location": v, "mapping": cfg.get(f"sources.{k}.mapping")} for k, v in SOURCES.items()}, "admin@example.invalid")
            if reruns:
                set_setting(st, "features", {"reruns": True}, "admin@example.invalid")
                set_setting(st, "budget", {"rerun_spend_cap_per_day": 5000}, "admin@example.invalid")
            new, subs = accepted(rules)
            if new:                                       # what an admin's approval of the proposal writes, and nothing else
                learning._activate(st, {"to": new["version"], "rules": new, "sub_causes": subs}, "admin@example.invalid")
        finally:
            util.set_clock(None)
        _ready[key] = st
    fresh = SqliteStore(":memory:")
    _ready[key]._db.backup(fresh._db)
    return fresh


def rows(s: Scenario, facts: dict) -> dict:
    """The trace table, the thumbs and the directory of this scenario."""
    p, turn, at = facts["platform"], facts["turn"], cal.asked_at(s.clock)
    traces, thumbs, n = [], [], 0

    def trace(tid, person, when, question, t, conv):
        calls = [{"name": "execute_sql", "type": "tool", "arguments": {"statement": t["sql"]}}] if t["sql"] else []
        traces.append({"trace_id": tid, "request_time": util.iso(when), "conversation_id": conv, "user": person, "channel": "web", "request": {"question": question}, "response": {"answer": t["text"]},
                       "cited_assets": t["cited"], "status": t["status"], "error": t["error"], "duration_ms": 4000, "tool_calls": calls, "agent": t["agent"], "sql": t["sql"]})

    def thumb(tid, person, when, up):
        thumbs.append({"annotation_id": f"a-{tid}", "trace_id": tid, "user": person, "value": "thumbs_up" if up else "thumbs_down", "created_at": util.iso(when)})

    me = f"{SMALL if s.raters == 'small_split' else MINE}-1@example.invalid"
    if p.earlier:
        text, before = p.earlier
        clean = p.genie(before, at)
        trace("t0", me, at - timedelta(minutes=4), text, clean, "c1")
    trace("t1", me, at, p.spoken, turn, "c1")
    thumb("t1", me, at + timedelta(minutes=1), False)
    kind = render.measure_kind(turn["plan"]) if turn["plan"] else "money"
    said = render.remark(s, bool(s.faults) or s.access == "row_filter", facts["given"], facts["true"], kind)
    if said:
        trace("t2", me, at + timedelta(minutes=2), said, {"text": "I used the source named above for the period you asked about.", "sql": None, "cited": [], "agent": turn["agent"], "status": "ok", "error": None}, "c1")
    others = {"alone": [], "agree": [(MINE, 2, False), (MINE, 3, False), (THEIRS, 1, False)], "split": [(MINE, 2, False), (MINE, 3, False), (THEIRS, 1, True), (THEIRS, 2, True), (THEIRS, 3, True)],
              "small_split": [(SMALL, 2, False), (THEIRS, 1, True), (THEIRS, 2, True)]}[s.raters]
    for team, k, up in others:
        n += 1
        who, when = f"{team}-{k}@example.invalid", at - timedelta(hours=1) + timedelta(minutes=7 * n)
        trace(f"r{n}", who, when, p.text, p.genie(p.intent, at, person=True), f"r-{n}")
        thumb(f"r{n}", who, when + timedelta(minutes=1), up)
    if s.raters in ("split", "small_split"):              # a team is named only once enough of its people have been seen
        i = replace(p.intent, metric=neighbours(s)[0], segment=None, value=None)
        text, plain = p.issue(i), p.genie(i, at)
        for k, who in enumerate([f"{MINE}-{j}@example.invalid" for j in range(4, 8)] + [f"{THEIRS}-{j}@example.invalid" for j in range(4, 7)]):
            trace(f"b{k}", who, at - timedelta(hours=5, minutes=9 * k), text, plain, f"b-{k}")
    directory = [{"user": f"{t}-{k}@example.invalid", "team": t} for t, size in ((MINE, 7), (THEIRS, 6), (SMALL, 3)) for k in range(1, size + 1)]
    return {"traces": traces, "annotations": thumbs, "audit": [{"event_time": util.iso(at), "action_name": "open", "user": me, "request_params": {"conversation_id": "none"}}], "directory": directory}


def _cause(name: str | None) -> str | None:
    """A cause as this harness writes it: `ai_wrong/wrong_source`, or the verdict alone."""
    if not name:
        return None
    name = str(name).replace(":", "/")
    return name if "/" in name or name in oracle.VERDICTS else f"ai_wrong/{name}"


def _cut_store(st, p, k: int) -> None:
    """One statement fails as it does when the warehouse drops a connection, then everything works again."""
    real, left = st._run, [k]

    def run(sql, params):
        left[0] -= 1
        if left[0] == 0:
            st.__dict__.pop("_run", None)                 # once only
            p.struck = True
            raise StoreUnavailable("connection lost")
        return real(sql, params)
    st._run = run


def run(s: Scenario, reruns: bool = False, rules: str = "current", keep: bool = False, facts: dict | None = None, prepare=None, change=None) -> Result:
    """Work one scenario to its end and judge it. `keep` leaves the store open in `detail["store"]`. `change(rows)` edits the
    source rows and `prepare(store, platform)` runs before the first case is worked: both are for tests of the harness itself."""
    facts = facts or planted(s)
    st, at, started = _store(reruns, rules), cal.asked_at(s.clock), time.process_time()
    p = ScenarioPlatform(base(), st, s)
    data = rows(s, facts)
    if change:
        data = change(data) or data
    util.set_clock(at + timedelta(minutes=30, hours=s.delay))
    try:
        for k, name in SOURCES.items():
            st.create_source(name, data[k])
        intake.run(st, base())
        if prepare:
            prepare(st, p)
        if s.outage == "store":
            _cut_store(st, p, 40 * s.outage_at)
        for _ in range(6):                                # an outage puts the work back in the queue with a wait: let the wait pass
            try:
                pipeline.run(st, base(), p)
            except Exception:                             # the job run itself was cut off; the next scheduled run goes on
                if s.outage == "none":
                    raise
                continue
            if not st.select("work", {"state": ("in", list(queue.OPEN))}):
                break
            util.advance(4 * 3600.0 * 4)
        st.__dict__.pop("_run", None)                     # a cut that never came stays away from the reading below
        if p.mistakes:
            raise AssertionError(f"the harness failed inside a call, or was asked a question it never issued: {p.mistakes[:3]} in {s.to_json()}")
        out = read(s, st, p)
        out.struck = p.struck if s.outage != "none" else None
        out.ms = (time.process_time() - started) * 1000
        out.detail |= {"true": facts["true"], "given": facts["given"], "sql": facts["turn"]["sql"], "answer": facts["turn"]["text"], "asked": p.spoken}
        if keep:
            out.detail |= {"store": st, "platform": p}
        return out
    finally:
        util.set_clock(None)
        if not keep:
            st._db.close()


def strikes(s: Scenario, reruns=(False, True), facts: dict | None = None) -> bool:
    """Does the planned outage happen while the case is worked, in each of these modes and under both sets of rules? One that waits for a call nobody makes tests nothing."""
    return all(run(s, r, k, facts=facts).struck is not False for r in reruns for k in ("current", "v2"))


def read(s: Scenario, st, p) -> Result:
    """What a person would now see about the complaint."""
    t = oracle.truth(s)
    case = next((c for c in st.select("cases") if c["turn_id"] == "t1" or "t1" in (c["turn_ids"] or [])), None)
    v = approvals.current_verdict(st, case["case_id"]) if case else None
    findings = st.select("findings", {"case_id": case["case_id"]}, order="created_at asc") if case else []
    work = st.select("work_runs", {"subject": case["case_id"]}) if case else []
    if v is None:
        said = oracle.Said(None, waiting=True)
        reviewed = bool(case) and case["state"] == "review"
        if reviewed:                                       # no verdict, but a person holds the case
            said = oracle.Said("unresolved", reviewed=True)
    else:
        contributing = tuple(sorted({(_cause(c.get("cause") if isinstance(c, dict) else c), (c.get("asset") if isinstance(c, dict) else None) or "") for c in v["contributing"] or []}))
        said = oracle.Said(v["verdict"], v["sub_cause"], contributing, not v["skipped_review"] or case["state"] == "review")
    sick = tuple(sorted({f["value"].get("asset") for f in findings if f["claim"] == "source_unhealthy" and f["value"].get("material") != "no"} - {None}))
    origin = p.c.table[t.origin] if t.origin else None
    told = replace(said, assets=sick)
    outcome, correct = oracle.judge(t, told, origin)
    named = None if not origin or not sick else any(a == origin or a == origin.split(".")[-1] for a in sick) and len(sick) == 1
    return Result(s, outcome, correct, told, t, v and v["rule"], v and v["confidence"], tuple(sorted(v["review_reasons"] or [])) if v else (), case and case["state"],
                  tuple(sorted({f["claim"] for f in findings})),
                  sum(w["statements"] or 0 for w in work), round(sum(f["cost"] or 0 for f in findings), 3), named_origin=named)


def source_digest(st) -> tuple:
    """The source tables, whole: they must be the same before and after everything."""
    return tuple(tuple(map(tuple, (r.values() for r in st._run(f"SELECT * FROM {name}", [])))) for name in SOURCES.values())


if __name__ == "__main__":          # python -m fixtures.foundry.harness '{"faults": [["window", "previous"]]}'
    print(run(Scenario.from_json(sys.argv[1] if len(sys.argv) > 1 else "{}"), "--reruns" in sys.argv))
