"""One turn, one platform whose every answer a test sets, and the context an agent works in. Invented data only."""
from __future__ import annotations

from datetime import date

from agents.base import Ctx
from core.config import Config
from core.platform import Asked, CertifiedRoute, Interval, Platform, QuestionContext, RecomputeSpec, Unavailable, Verified, Visibility
from core.store import SqliteStore

AT = "2026-04-15T10:00:00Z"
MARCH = Interval(date(2026, 3, 1), date(2026, 4, 1))
TABLE = "main.sales.orders_certified"
SQL = f"SELECT SUM(o.net_amount) AS v FROM {TABLE} o WHERE o.order_date >= '2026-03-01' AND o.order_date < '2026-04-01'"


def route(**over) -> CertifiedRoute:
    return CertifiedRoute(**{"source": TABLE, "measure": "net_amount", "aggregate": "sum", "window": MARCH, "filters": {}, "agent": "agent:sales", "time_column": "order_date", "provenance": "test", **over})


class Desk(Platform):
    """Says what the test set, counts what it is asked, and fails where the test says so."""
    name = "sim"

    def __init__(self, cfg, store, **set_):
        super().__init__(cfg, store)
        self.calls, self.missed, self.gone = [], [], set_.pop("gone", ())
        self.check = Verified(1000.0, "sim", None, 0.1)
        self.said = Asked("What was net revenue last month?", "net_revenue", "last_month", "2026-03-01", "2026-04-01")
        self.known = QuestionContext("net_revenue", "sales", "sales_team", has_definition_page=True, window="last_month")
        self.path, self.defs, self.figures, self.policies, self.gap, self.price = None, [], {}, {}, {}, 0.02
        for k, v in set_.items():
            assert hasattr(self, k), k
            setattr(self, k, v)

    def _call(self, name, subject=None):
        self.calls.append((name, subject))
        self.missed += self.gap.get(name, [])
        if name in self.gone:
            raise Unavailable(name)

    def gaps(self):
        out, self.missed = self.missed, []
        return out

    def resolve(self, turns):
        self._call("resolve")
        return self.said

    def describe(self, question):
        self._call("describe", question)
        return self.known

    def verify(self, question, at=None, asked=None):
        self._call("verify", (question, at))
        return self.check

    def certified_route(self, question, at=None):
        """`path`: one route, or a route for each question."""
        self._call("certified_route", (question, at))
        return self.path.get(question) if isinstance(self.path, dict) else self.path

    def definitions(self, question):
        self._call("definitions", question)
        return self.defs

    def recompute(self, spec: RecomputeSpec, at=None):
        """`figures`: a value, or a function of the query."""
        self._call("recompute", spec)
        v = self.figures(spec) if callable(self.figures) else self.figures.get(spec.measure)
        return Verified(v, "metric_view", None if v is not None else "route_failed", self.price)

    def visibility(self, assets):
        self._call("visibility", list(assets))
        return [self.policies.get(a, Visibility(a)) for a in assets]


def desk(answer="Net revenue last month was $1,000.", question="What was net revenue last month?", sql=SQL, earlier=(), findings=(), config=None, cited=(TABLE,), status="ok", case=None, **platform) -> Ctx:
    """`earlier`: (question, sql) of the turns before. `findings`: (agent, claim, value) already on the board."""
    cfg = Config.load()
    cfg = cfg.with_overrides(config) if config else cfg
    st = SqliteStore(":memory:")
    st.ensure_schema()
    row = {"conversation_id": "c1", "person_hash": "p1", "team": "alpha", "agent": "agent:sales", "status": "ok"}
    for k, (q, s) in enumerate(earlier):
        st.insert("turns", {**row, "turn_id": f"t_{k}", "time": f"2026-04-15T09:{k:02d}:00Z", "question": q, "answer": "Fine.", "sql": s, "cited_assets": [TABLE]})
    st.insert("turns", {**row, "turn_id": "t1", "time": AT, "question": question, "answer": answer, "sql": sql, "cited_assets": list(cited), "status": status})
    st.insert("findings", [{"finding_id": f"f{k}", "case_id": "case1", "agent": a, "claim": c, "value": v, "evidence": [], "confidence": 0.9, "cost": 0.0, "agent_version": "1", "created_at": f"2026-04-15T11:00:{k:02d}Z"}
                            for k, (a, c, v) in enumerate(findings)])
    return Ctx(st, cfg, Desk(cfg, st, **platform), {"case_id": "case1", "turn_id": "t1", "turn_ids": ["t1"], "pattern_key": "k", **(case or {})})


def run(agent, ctx) -> dict[str, list[dict]]:
    """What the agent posts through `execute`, by claim: checked shapes, charter and all."""
    from agents.friday.agent import charter
    rows = agent.execute(ctx)
    allowed = charter(agent.name)
    assert {r["claim"] for r in rows} <= set(allowed["claims"]) and sum(r["cost"] for r in rows) <= allowed["max_cost"] + 1e-9, rows
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["claim"], []).append(r["value"])
    out["_cost"] = round(sum(r["cost"] for r in rows), 4)
    return out


def recomputes(ctx) -> int:
    return sum(name == "recompute" for name, _ in ctx.platform.calls)
