"""What every agent shares: a narrow context, typed findings, a logged run."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace
from datetime import date

from agents.verifier import reading
from board.findings import Finding
from core import answer as answers
from core import certified, controls, periods, privacy, util
from core.log import activity
from core.platform import Asked, CertifiedRoute, Definition, Interval, RecomputeSpec, Verified
from core.platform import asked as resolve_asked


class Ctx:
    """Everything one agent may touch while it works one case."""

    def __init__(self, store, cfg, platform, case: dict):
        self.store, self.cfg, self.platform, self.case = store, cfg, platform, case
        self.turn = store.get("turns", case["turn_id"]) or {}
        self.signals = store.get("signals", case["turn_id"]) or {}
        self._kept: dict = {}           # what a platform call answered, with the gaps it left, for every agent of this step
        self.gaps: list[dict] = []      # what the agent at work could not read: {"what", "reason"}
        self._board: list | None = None            # the findings of the case, read once while one agent is at work. None: read them again
        self.checked: Verified | None = None       # the checker's whole reply, for the Reconciler: a finding holds only part of it

    def _once(self, key, call):
        """One platform call per step, however many agents ask. What it could not read counts for each agent that relies on it."""
        if key not in self._kept:
            self.gaps += self.platform.gaps()
            value = call()
            self._kept[key] = (value, self.platform.gaps())
        value, missed = self._kept[key]
        self.gaps += missed
        return value

    def findings(self, claim: str | None = None, agent: str | None = None) -> list[dict]:
        """The findings of the case, oldest first. One agent posts nothing until it is done, so while it works they are read once."""
        where = {k: v for k, v in (("claim", claim), ("agent", agent)) if v}
        if self._board is None:
            return self.store.select("findings", {"case_id": self.case["case_id"], **where}, order="created_at asc")
        if not self._board:
            self._board.append(self.store.select("findings", {"case_id": self.case["case_id"]}, order="created_at asc"))
        return [{**f, "value": dict(f["value"] or {})} for f in self._board[0] if all(f[k] == v for k, v in where.items())]

    def all(self, claim: str) -> list[dict]:
        """Every value posted for one claim, oldest first: there may be several unhealthy tables or several causes."""
        return [f["value"] | {"_confidence": f["confidence"]} for f in self.findings(claim)]

    def first(self, claim: str) -> dict | None:
        rows = self.findings(claim)
        return rows[-1]["value"] | {"_confidence": rows[-1]["confidence"]} if rows else None

    def context(self):
        """Ontology context for the question, looked up once per Ctx."""
        question = self.asked().question
        return self._once("context", lambda: self.platform.describe(question))

    def asked(self) -> Asked:
        """What the person was asking for, with the conversation before it. Every check and rerun asks this, not the
        bare text: a follow-up such as "and last month?" cannot be checked alone. Resolved once per Ctx, and each step
        of a case makes its own: a `resolve` that costs something must keep its result."""
        return self._once("asked", lambda: resolve_asked(self.store, self.platform, self.turn))

    def earlier(self) -> list[dict]:
        """The turns of the same person in this conversation before this one, oldest first."""
        t = self.turn
        if not (t.get("conversation_id") and t.get("person_hash") and t.get("time")):
            return []
        if "earlier" not in self._kept:
            self._kept["earlier"] = (self.store.select("turns", {"conversation_id": t["conversation_id"], "person_hash": t["person_hash"], "time": ("<", t["time"])}, order="time asc"), [])
        return self._kept["earlier"][0]

    def dangling(self) -> bool:
        """A follow-up that says too little to be checked by itself, and that could not be completed from the earlier turns."""
        a = self.asked()
        return not a.metric and not a.changed and bool(_ELLIPSIS.match(a.question.strip())) and len(a.question.split()) <= 8 and bool(self.earlier())

    # -- the certified side ------------------------------------------------------------
    def route(self) -> CertifiedRoute | None:
        """The certified route of the question as of the turn, or None where the platform cannot say."""
        question = self.asked().question
        return self._once("route", lambda: self.platform.certified_route(question, self.turn.get("time")))

    def definitions(self) -> list[Definition]:
        question = self.asked().question
        return self._once("definitions", lambda: self.platform.definitions(question))

    def spec(self) -> RecomputeSpec | None:
        """The certified route as a query Arbiter can run itself, when nothing that moves the figure is unknown."""
        r = self.route()
        if r is None or not (r.source and r.measure and r.aggregate and r.window) or set(r.unknown) - {"joins", "agent"}:
            return None
        return RecomputeSpec(r.source, r.measure, r.aggregate, r.window, dict(r.filters))

    def recompute(self, spec: RecomputeSpec) -> Verified:
        """One figure by Arbiter's own query, as of the turn. Asked for again in the same step it is not run again, and costs nothing."""
        key = ("recompute", spec.source, spec.measure, spec.aggregate, repr(spec.window), repr(sorted(spec.filters.items(), key=str)), repr(spec.join))
        paid = key in self._kept
        v = self._once(key, lambda: self.platform.recompute(spec, self.turn.get("time")))
        return replace(v, cost=0.0) if paid else v

    # -- the period asked for --------------------------------------------------------------
    def dates(self, window: str | None) -> Interval | None:
        """The days behind the name of a period, in the configured calendar, as of the turn."""
        return certified.dates(self.cfg, window, self.turn.get("time")) if window and self.turn.get("time") else None

    def asked_period(self) -> tuple[str, str] | None:
        """The first day asked for and the day after the last, from whatever says it: the resolved question, the ontology, the route."""
        asked = self.asked()
        if _is_day(asked.window_start) and _is_day(asked.window_end):
            return asked.window_start, asked.window_end
        w = self.dates(asked.window or self.context().window) or (r.window if (r := self.route()) else None)
        return (w.start.isoformat(), w.end.isoformat()) if isinstance(w, Interval) and w.start and w.end else None

    def names_its_period(self) -> bool | None:
        """Did this very turn name the period asked about? False: the turns before did. None: nobody here can tell."""
        want, asked = self.asked_period(), self.asked()
        return reading.names_its_period(self.turn.get("question"), (self.metric(), asked.segment, self.context().segment), asked.window, self.dates, Interval(*map(date.fromisoformat, want)) if want else None)

    def one_period(self, a: tuple[str, str], b: tuple[str, str]) -> bool:
        """Do two periods, each a first day and the day after the last, cover the same rows? Beyond the day the question was
        asked there are none yet, so "this month" to its end and "this month" up to today are one period."""
        now = periods.clock(self.turn.get("time"), str(self.cfg.get("calendar.timezone") or "UTC")).now
        return a[0] == b[0] and (a[1] == b[1] or now is not None and min(a[1], b[1]) >= now.date().isoformat())

    # -- the figure in the answer --------------------------------------------------------
    def metric(self) -> str | None:
        return self.asked().metric or self.context().metric

    def unit(self) -> str | None:
        """The unit the metric is configured in, where it is."""
        known = certified.metrics(self.cfg).get(self.metric() or "")
        return known.unit if known else None

    def figure(self, unit: str | None = None) -> reading.Figure:
        """The figure the answer states, read with the question, the metric and its unit. `unit`: what the checker says it measured."""
        unit = self.unit() or unit
        want = self.asked_period()
        return self._once(("figure", unit), lambda: reading.read(self.turn.get("answer"), self.asked().question, self.metric(), unit, self.asked().segment, self.dates, Interval(*map(date.fromisoformat, want)) if want else None))

    def answer_value(self) -> float | None:
        return self.figure().value

    def failed_turn(self) -> bool:
        return (self.turn.get("status") or "ok") not in ("ok", "success", "succeeded", "completed")


class Agent:
    name = "agent"
    version = "1"
    question = ""
    built = True        # False: a seat with a charter and no work yet. FRIDAY records that and shows nothing on the board

    def run(self, ctx: Ctx) -> list[Finding]:
        raise NotImplementedError

    def rows(self, ctx: Ctx, findings: list[Finding]) -> list[dict]:
        """Checked findings as table rows. A finding that does not fit its closed shape raises here."""
        rows = []
        for f in findings:
            f.agent, f.agent_version = self.name, self.version
            f.validate()
            rows.append({"finding_id": util.new_id("fnd"), "case_id": ctx.case["case_id"], "agent": f.agent,
                         "claim": f.claim, "value": f.value, "evidence": f.evidence, "confidence": f.confidence,
                         "cost": f.cost, "agent_version": f.agent_version, "created_at": util.iso()})
        return rows

    def execute(self, ctx: Ctx) -> list[dict]:
        """Run once for a case. Earlier findings by this agent for the case are replaced."""
        if controls.stopped(ctx.store):
            findings = [Finding(self.name, "skipped", {"reason": "stopped"})]
        else:
            ctx.platform.gaps()             # what others could not read is on record with them
            ctx.gaps, ctx._board = [], []
            try:
                findings = self.run(ctx) or []
            finally:
                ctx._board = None
            findings += self._gaps(ctx, findings)
        rows = self.rows(ctx, findings)
        ctx.store.delete("findings", {"case_id": ctx.case["case_id"], "agent": self.name})
        ctx.store.insert("findings", rows)
        cost = sum(r["cost"] for r in rows)
        activity(ctx.store, self.name, "agent.run", ctx.case["case_id"],
                 {"claims": [r["claim"] for r in rows], "version": self.version}, cost)
        return rows

    def limit(self) -> float:
        """What the charter lets one run of this agent cost. Findings that cost more are taken off the board."""
        from agents.friday import agent as friday
        return float(friday.charter(self.name)["max_cost"])

    def _gaps(self, ctx: Ctx, findings: list[Finding]) -> list[Finding]:
        """What this agent tried to read and could not, each once. "Nothing found" and "not looked" must never look the same."""
        said = {(f.value.get("what"), f.value.get("reason")) for f in findings if f.claim == "could_not_check"}
        missed = dict.fromkeys((g["what"], g["reason"]) for g in ctx.gaps + ctx.platform.gaps())
        return [Finding(self.name, "could_not_check", {"what": w, "reason": r}, [{"table": "turns", "id": ctx.case.get("turn_id") or ""}], 1.0) for w, r in missed if (w, r) not in said]


class Stub(Agent):
    """An agent whose work is not built yet. It says so, reads nothing, spends nothing and settles nothing."""
    version = "0"
    built = False

    def run(self, ctx: Ctx) -> list[Finding]:
        return [Finding(self.name, "skipped", {"reason": "not_built"})]


_ELLIPSIS = re.compile(r"(?:and|or|but|also|then|ok(?:ay)?|now|again|same|just|only|what about|how about|for|in|by|split|break)\b", re.I)
_is_day = lambda v: bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v or "")))  # noqa: E731
_ID_SAFE = re.compile(r"[^A-Za-z0-9_.:\-/ ]")


def trial(name: str, outcome: str, points_to: str, subject, ev: list, runs=None, passed=None, value=None, compared_with=None) -> Finding:
    """One experiment, written down whatever it showed. A reviewer reads the trail; the rules read only the cause."""
    return Finding("", "experiment", {"name": name, "outcome": outcome, "points_to": points_to or "", "subject": _ID_SAFE.sub("", str(subject or ""))[:160],
                                      "runs": runs, "passed": passed, "value": value, "compared_with": compared_with}, ev, 0.9)


def judge(answer, expected: float | None, tolerance: float, accept_clarification: bool = False, question: str = "", metric: str | None = None, unit: str | None = None) -> str:
    """pass | fail | unknown — code, not a model. Digits that agree only when they are grouped another way ("7.020 million" as
    7,020 million) prove nothing."""
    if answer.status != "ok":
        return "fail"
    if answer.clarifying:
        return "pass" if accept_clarification else "fail"
    said = reading.read(answer.text, question, metric, unit)
    if expected is None or said.value is None and (said.ambiguous or answer.value is None):
        return "unknown"
    first, *others = (said.beside(expected, answers.unit_name(unit)).readings() or [answer.value])
    if util.same_number(first, expected, tolerance):
        return "pass"
    return "unknown" if any(util.same_number(f, expected, tolerance) for f in others) else "fail"


def rerun(ctx: Ctx, question: str, expected: float | None, purpose: str, kind: str = "original", identity: dict | None = None,
          candidate_fix: dict | None = None, phase: str = "", fix_id: str | None = None, accept_clarification: bool = False) -> dict:
    """Ask Genie One again, several times, and take the majority. Every run is recorded."""
    n = int(ctx.cfg.threshold("reruns_per_variant", 3))
    identity = identity or {"name": ctx.cfg.get("identities.hunter", "test")}
    tol = ctx.cfg.threshold("judge_tolerance", 0.02)
    votes, rows, cost, assets, last = [], [], 0.0, set(), None
    metric, unit = (ctx.metric(), ctx.unit()) if ctx.turn and kind != "neighbor_metric" else (None, None)      # that one asks for another measure
    for _ in range(n):
        a = ctx.platform.ask(question, identity, candidate_fix)
        j = judge(a, expected, tol, accept_clarification, question, metric, unit)
        if j == "unknown" and expected is not None and a.text:
            from core import judge as model_judge          # only once it has earned its place (core/judge.py)
            j = model_judge.read(ctx.store, ctx.cfg, ctx.platform, ctx.case["case_id"], a.text, expected, tol)
        votes.append(j)
        cost += a.cost
        assets.update(a.cited_assets or [])
        if a.agent:
            assets.add(a.agent)
        last = a
        rows.append({"rerun_id": util.new_id("rr"), "case_id": ctx.case["case_id"], "fix_id": fix_id, "purpose": purpose,
                     "variant_kind": kind, "question": question, "pattern_key": privacy.key(question),
                     "identity": identity.get("name"), "phase": phase, "answer": a.text or a.error or "",
                     "answer_value": a.value, "expected_value": expected, "judge": j, "cost": a.cost, "created_at": util.iso()})
    ctx.store.insert("reruns", rows)
    controls.spend(ctx.store, cost)
    tally = Counter(votes)
    majority = tally.most_common(1)[0][0]
    return {"judge": majority, "votes": dict(tally), "cost": cost, "assets": sorted(assets), "answer": last,
            "pattern_key": privacy.key(question), "question": question, "kind": kind}
