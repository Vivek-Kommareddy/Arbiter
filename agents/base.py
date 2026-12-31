"""What every agent shares: a narrow context, typed findings, a logged run."""
from __future__ import annotations

import re
from collections import Counter

from board.findings import Finding
from core import privacy, controls, util
from core.log import activity
from core.platform import Asked
from core.platform import asked as resolve_asked


class Ctx:
    """Everything one agent may touch while it works one case."""

    def __init__(self, store, cfg, platform, case: dict):
        self.store, self.cfg, self.platform, self.case = store, cfg, platform, case
        self.turn = store.get("turns", case["turn_id"]) or {}
        self.signals = store.get("signals", case["turn_id"]) or {}
        self._context = None
        self._asked = None

    def findings(self, claim: str | None = None, agent: str | None = None) -> list[dict]:
        where = {"case_id": self.case["case_id"]}
        if claim:
            where["claim"] = claim
        if agent:
            where["agent"] = agent
        return self.store.select("findings", where, order="created_at asc")

    def all(self, claim: str) -> list[dict]:
        """Every value posted for one claim, oldest first: there may be several unhealthy tables or several causes."""
        return [f["value"] | {"_confidence": f["confidence"]} for f in self.findings(claim)]

    def first(self, claim: str) -> dict | None:
        rows = self.findings(claim)
        return rows[-1]["value"] | {"_confidence": rows[-1]["confidence"]} if rows else None

    def context(self):
        """Ontology context for the question, looked up once per Ctx."""
        if self._context is None:
            self._context = self.platform.describe(self.asked().question)
        return self._context

    def asked(self) -> Asked:
        """What the person was asking for, with the conversation before it. Every check and rerun asks this, not the
        bare text: a follow-up such as "and last month?" cannot be checked alone. Resolved once per Ctx, and each step
        of a case makes its own: a `resolve` that costs something must keep its result."""
        if self._asked is None:
            self._asked = resolve_asked(self.store, self.platform, self.turn)
        return self._asked

    def answer_value(self) -> float | None:
        return util.extract_number(self.turn.get("answer"))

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
            findings = self.run(ctx) or []
        rows = self.rows(ctx, findings)
        ctx.store.delete("findings", {"case_id": ctx.case["case_id"], "agent": self.name})
        ctx.store.insert("findings", rows)
        cost = sum(r["cost"] for r in rows)
        activity(ctx.store, self.name, "agent.run", ctx.case["case_id"],
                 {"claims": [r["claim"] for r in rows], "version": self.version}, cost)
        return rows


class Stub(Agent):
    """An agent whose work is not built yet. It says so, reads nothing, spends nothing and settles nothing."""
    version = "0"
    built = False

    def run(self, ctx: Ctx) -> list[Finding]:
        return [Finding(self.name, "skipped", {"reason": "not_built"})]


_ID_SAFE = re.compile(r"[^A-Za-z0-9_.:\-/ ]")


def trial(name: str, outcome: str, points_to: str, subject, ev: list, runs=None, passed=None, value=None, compared_with=None) -> Finding:
    """One experiment, written down whatever it showed. A reviewer reads the trail; the rules read only the cause."""
    return Finding("", "experiment", {"name": name, "outcome": outcome, "points_to": points_to or "", "subject": _ID_SAFE.sub("", str(subject or ""))[:160],
                                      "runs": runs, "passed": passed, "value": value, "compared_with": compared_with}, ev, 0.9)


def judge(answer, expected: float | None, tolerance: float, accept_clarification: bool = False) -> str:
    """pass | fail | unknown — code, not a model."""
    if answer.status != "ok":
        return "fail"
    if answer.clarifying:
        return "pass" if accept_clarification else "fail"
    same = util.same_number(answer.value if answer.value is not None else util.extract_number(answer.text), expected, tolerance)
    return "unknown" if same is None else "pass" if same else "fail"


def rerun(ctx: Ctx, question: str, expected: float | None, purpose: str, kind: str = "original", identity: dict | None = None,
          candidate_fix: dict | None = None, phase: str = "", fix_id: str | None = None, accept_clarification: bool = False) -> dict:
    """Ask Genie One again, several times, and take the majority. Every run is recorded."""
    n = int(ctx.cfg.threshold("reruns_per_variant", 3))
    identity = identity or {"name": ctx.cfg.get("identities.hunter", "test")}
    tol = ctx.cfg.threshold("judge_tolerance", 0.02)
    votes, rows, cost, assets, last = [], [], 0.0, set(), None
    for _ in range(n):
        a = ctx.platform.ask(question, identity, candidate_fix)
        j = judge(a, expected, tol, accept_clarification)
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
