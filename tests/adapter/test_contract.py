"""One contract, two platforms: the simulator and the Databricks adapter answer in the same types, and every field an agent
reads is one the adapter can set. That is what went unnoticed before: five fields of the certified route were read by three
agents and set by the simulator only, so in a workspace those checks could never fire."""
import dataclasses
import sys
from datetime import date
from pathlib import Path

import pytest

from core import platform as P
from core import review, util
from core.platform import Interval, RecomputeSpec
from fixtures import world as W
from tests.adapter.conftest import VIEW
from tests.adapter.fake_workspace import commit
from tests.adapter.test_outages import ORDERS, answering  # noqa: F401  (a fixture)

TYPES = (P.Answer, P.Verified, P.Asked, P.CertifiedRoute, P.Definition, P.HistoryEvent, P.Edge, P.Visibility, P.Variant, P.QuestionContext, P.Health)
# What the adapter never sets, and why. An agent that starts to read one of these fails the test below.
NEVER_SET = {("Health", "domain"): "no place in a workspace says which subject area a table belongs to; QuestionContext.domain comes from the ontology"}
ROOT = Path(__file__).resolve().parents[2]
READERS = tuple(str(ROOT / d) + "/" for d in ("agents", "core", "board", "rules", "app", "intake", "jobs"))
NOT_READERS = tuple(str(ROOT / "core" / f) for f in ("platform.py", "databricks_platform.py", "certified.py"))
QUESTION, AT = "What was net revenue last month for north?", "2026-12-10T08:00:00Z"


def is_set(cls, name, value) -> bool:
    f = next(f for f in dataclasses.fields(cls) if f.name == name)
    default = f.default if f.default is not dataclasses.MISSING else f.default_factory() if f.default_factory is not dataclasses.MISSING else None
    return value != default


def filled(*replies) -> set:
    out = set()
    for r in replies:
        for x in r if isinstance(r, list) else [r]:
            if dataclasses.is_dataclass(x):
                out |= {(type(x).__name__, f.name) for f in dataclasses.fields(x) if is_set(type(x), f.name, getattr(x, f.name))}
    return out


@pytest.fixture()
def full(answering, adapter, lake):  # noqa: F811
    """The adapter against a workspace that answers everything in full."""
    answering.sql.table("main.finance.customers", {"customer_id": "INTEGER"}, [(1,), (1,), (2,)])
    answering.sql.view(VIEW, ORDERS, {"net_revenue": "SUM(net_revenue)", "order_count": "COUNT(*)"},
                       f"version: 0.1\nsource: {ORDERS}\nfilter: status = 'booked'\njoins:\n  - name: c\n    source: main.finance.customers\n    using: [customer_id]\n    rely: {{at_most_one_match: true}}\n"
                       "measures:\n  - name: net_revenue\n    expr: SUM(net_revenue)\n")
    answering.checker = lambda p: '{"value": 40, "unit": "USD", "period_start": "2026-11-01", "period_end": "2026-12-01", "segment": "north", "source": "main.finance.orders", "definition": "net_revenue"}'
    answering.ontology = lambda q: {"structuredContent": {"owner": "finance", "domain": "revenue", "pages": [{"id": 1}], "certified_definitions": [
        {"id": "net_revenue", "source": VIEW, "measure": "net_revenue", "aggregate": "measure", "owner": "finance", "is_default": True, "agent": "agent:finance", "filters": {"status": "booked"}},
        {"id": "gross_revenue", "source": VIEW, "measure": "gross_revenue", "aggregate": "measure"}]}}
    answering.model = lambda prompt: '{"metric": "net revenue", "ambiguous": true, "variants": [{"kind": "rewording", "question": "Show net revenue"}]}'
    lake.errors["`revenue_view` LIMIT"] = RuntimeError("[EXPECT_TABLE_NOT_VIEW.NO_ALTERNATIVE] is a view")
    lake.commits[ORDERS] = [commit(1, "2026-12-01 04:00:00", "WRITE", 100, mode="Overwrite"), commit(2, "2026-12-09 20:00:00", "DROP COLUMNS", None)]
    lake.add("table_lineage", ("main.raw.orders", ORDERS, util.iso()))
    lake.add("column_lineage", ("main.raw.orders", ORDERS, "net_revenue", util.iso()))
    lake.add("tables", ("main", "finance", "orders", "MANAGED"), ("main", "finance", "customers", "MANAGED"))
    lake.add("column_masks", ("main", "finance", "customers", "email", "mask"))
    lake.create_source("quality", [{"tbl": ORDERS, "at": "2026-12-10T01:00:00Z", "result": "failed"}])
    return adapter({"sources": {"table_quality": {"location": "quality", "mapping": {"asset": "tbl", "time": "at", "status": "result"}}}})


def everything(p, w) -> list:
    """Every read of the interface, in a workspace that has an answer to each."""
    turns = [{"question": "What was net revenue last month?", "time": AT}, {"question": "and for north?", "time": AT}]
    said = [p.ask(QUESTION), p.verify(QUESTION, AT), p.resolve(turns), p.resolve([{"question": "net revenue last month by week", "time": AT}]),
            p.certified_route(QUESTION, AT), p.certified_route("What was turnover?", AT), p.definitions(QUESTION), p.history(ORDERS, AT), p.lineage(ORDERS), p.visibility([ORDERS, "main.finance.customers"]),
            p.describe(QUESTION), p.asset_health(ORDERS, AT), p.asset_health(VIEW, AT)]
    said += said[-3].variants
    w.genie = lambda q, who: {"isError": True, "content": [{"type": "text", "text": "PERMISSION_DENIED"}]}
    said.append(p.ask(QUESTION))
    w.genie = lambda q, who: {"content": [{"type": "text", "text": "Do you mean net or gross revenue?"}]}
    said.append(p.ask(QUESTION))
    w.checker = lambda _: "no figure"
    said.append(p.verify("What was turnover last month?", AT))
    return said


def test_the_adapter_can_set_every_field_of_every_reply(full, answering):  # noqa: F811
    missing = {(c.__name__, f.name) for c in TYPES for f in dataclasses.fields(c)} - filled(*everything(full, answering))
    assert missing == set(NEVER_SET)


@pytest.fixture(scope="module")
def reads():
    """Every (type, field) that agents and rules read while the labelled set is investigated on the simulator, and what the simulator set."""
    from conftest import World
    seen, given = set(), set()
    plain = {c: c.__getattribute__ for c in TYPES}

    def watched(cls):
        names = {f.name for f in dataclasses.fields(cls)}

        def get(self, name):
            value = object.__getattribute__(self, name)
            if name in names:
                where = sys._getframe(1).f_code.co_filename
                if where.startswith(READERS) and where not in NOT_READERS:
                    seen.add((cls.__name__, name))
                    if is_set(cls, name, value):
                        given.add((cls.__name__, name))
            return value
        return get
    for c in TYPES:
        c.__getattribute__ = watched(c)
    try:
        w = World(reruns=True, investigate=True)
        for c in w.store.select("cases", {"state": "review", "cause": "ai_wrong", "sub_cause": "should_have_asked"}):      # only the proof of this cause looks for a question asked back
            review.review(w.store, w.cfg, w.platform, c["case_id"], "reviewer@example.invalid", "confirmed", "The measure was never named.")
    finally:
        for c in TYPES:
            if plain[c] is object.__getattribute__:
                del c.__getattribute__
            else:
                c.__getattribute__ = plain[c]
    return seen, given


def test_no_agent_reads_a_field_the_adapter_never_sets(reads):
    assert len(reads[0]) >= 20, "the recorder saw almost nothing, so this proves nothing"
    assert not reads[0] & set(NEVER_SET)


def test_what_agents_read_the_simulator_sets_too(reads):
    seen, given = reads
    # Fields that say "this went wrong" or "not known" stay empty when nothing did, `already` when a view adds no condition, and `mechanism` where no table has a policy; the default route is the simulator's own.
    quiet = {("CertifiedRoute", "unknown"), ("CertifiedRoute", "already"), ("Verified", "reason"), ("Verified", "route"), ("Visibility", "mechanism")}
    # The checker's own words about its period, unit and segment are optional: silence is a normal reply.
    optional = {("Verified", f) for f in ("unit", "period_start", "period_end", "segment", "source", "definition")}
    # The simulated platform does not read conversations yet (docs/enterprise-plan.md, stream G).
    waiting = {("Asked", f.name) for f in dataclasses.fields(P.Asked)} - {("Asked", "question")}
    never = seen - given - quiet - optional - waiting
    assert not never


SPEC = RecomputeSpec(ORDERS, "net_revenue", "sum", Interval(date(2026, 11, 1), date(2026, 12, 1)))


@pytest.mark.parametrize("which", ["sim", "databricks"])
def test_both_platforms_answer_in_the_same_types(which, full, stage1):
    """Sixteen calls each. Unknown input, too, is answered in the right type and never with a guess."""
    p = stage1.platform if which == "sim" else full
    q = W.phrase("net_revenue", "last_month")
    listed = lambda v, cls: isinstance(v, list) and all(isinstance(x, cls) for x in v)  # noqa: E731
    assert isinstance(p.ask(q), P.Answer) and isinstance(p.verify(q), P.Verified) and isinstance(p.describe(q), P.QuestionContext)
    assert isinstance(p.resolve([{"question": q, "time": AT}]), P.Asked) and p.resolve([{"question": q, "time": AT}]).question == q
    assert isinstance(p.asset_health(ORDERS, AT), P.Health) and p.asset_health("no.such.table", AT).known is False and p.asset_health("", None).known is False
    for asset in (ORDERS, "no.such.table", "agent:x", "x; DROP TABLE y"):
        h, li = p.history(asset, AT), p.lineage(asset)
        assert h is None or (h and listed(h, P.HistoryEvent) and all(e.operation in P.OPERATIONS for e in h) and [e.at for e in h] == sorted(e.at for e in h))
        assert li is None or listed(li, P.Edge)
        (v,) = p.visibility([asset])
        assert v.asset == asset and v.affects_measure in ("yes", "no", "unknown") and (v.known or v.mechanism is None) and (v.mechanism is None or v.mechanism in P.MECHANISMS)
    route = p.certified_route(q, AT)
    assert route is None or (isinstance(route, P.CertifiedRoute) and set(route.unknown) <= {"source", "measure", "aggregate", "window", "filters", "joins", "agent"})
    assert listed(p.definitions(q), P.Definition)
    for v in (p.recompute(SPEC), p.value_as_of(SPEC, AT), p.recompute(RecomputeSpec("a", "b", "c"))):
        assert isinstance(v, P.Verified) and (v.value is None) == (v.reason in ("no_route", "no_number", "route_failed", "not_cleared"))
    assert p.join_max_rows("main.finance.customers", ["customer_id"]) in (None, 1, 2, 3)
    assert listed(p.changes(None), dict) and isinstance(p.pulse(), dict) and isinstance(p.test_identities([ORDERS]), list)
    assert p.investigate(q, "recompute", AT)["outcome"] in ("supports", "refutes", "inconclusive")
    assert isinstance(p.complete("x", "hosted-model"), (str, type(None)))


def test_everything_ships_off(answering, lake):  # noqa: F811
    """With the switches as shipped, the adapter sends nothing at all, whatever it is asked."""
    from core.config import Config
    from core.databricks_platform import DatabricksPlatform, NotConfigured
    p = DatabricksPlatform(Config.load(overrides={"deployment": {"mode": "databricks"}, "endpoints": {"verifier_job_id": "1", "verifier_metric_views": {"net_revenue": VIEW}, "model_endpoint": "m"}}), lake)
    with pytest.raises(NotConfigured):
        p.ask(QUESTION)
    assert p.verify(QUESTION).reason == "no_route" and p.certified_route(QUESTION) is None and p.recompute(SPEC).value is None and p.complete("x") is None
    assert p.describe(QUESTION) == P.QuestionContext() and p.investigate(QUESTION, "recompute")["outcome"] == "inconclusive"
    assert p.recompute(RecomputeSpec(VIEW, "net_revenue", "measure")).value is None
    assert not answering.log
