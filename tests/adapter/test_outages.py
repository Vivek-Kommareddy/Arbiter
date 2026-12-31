"""An outage is never an answer: every way a call can fail, at every step it can fail at.

The invented server fails in nine ways that are all outages (OUTAGES). Each is put at each request a call makes, once so
that a retry gets through and once so that none does. The result must be the clean one, or `Unavailable`. Nothing else."""
import time

import pytest

from core import controls
from core.databricks_platform import NotConfigured
from core.platform import Interval, RecomputeSpec, Unavailable
from core.util import parse_ts
from tests.adapter.conftest import VIEW
from tests.adapter.fake_workspace import OUTAGES

ORDERS = "main.finance.orders"


def tables(w):
    w.sql.table(ORDERS, {"order_date": "TEXT", "region": "TEXT", "net_revenue": "REAL"}, [("2026-11-03", "north", 40.0), ("2026-11-20", "south", 60.0), ("2026-12-02", "north", 7.0)])
    w.sql.view(VIEW, ORDERS, {"net_revenue": "SUM(net_revenue)", "order_count": "COUNT(*)"},
               f"version: 0.1\nsource: {ORDERS}\nmeasures:\n  - name: net_revenue\n    expr: SUM(net_revenue)\n  - name: order_count\n    expr: COUNT(1)\n")


SPEC = RecomputeSpec(VIEW, "net_revenue", "measure", Interval(parse_ts("2026-11-01").date(), parse_ts("2026-12-01").date()), {"region": "north"})
CALLS = {     # what is called, the route it uses, and how many requests a clean run makes
    "ask": ("genie", 1, lambda p: p.ask("What was net revenue last month?")),
    "verify": ("jobs", 3, lambda p: p.verify("What was net revenue last month?", "2026-12-10")),
    "investigate": ("jobs", 3, lambda p: p.investigate("What was net revenue last month?", "recompute")["outcome"]),
    "describe": ("ontology", 1, lambda p: p.describe("What was net revenue last month?")),
    "variants": ("models", 1, lambda p: p.describe("What was net revenue last month?").variants),
    "definitions": ("ontology", 1, lambda p: p.definitions("What was net revenue last month?")),
    "route": ("sql", 1, lambda p: p.certified_route("What was net revenue last month?", "2026-12-10")),
    "recompute": ("sql", 1, lambda p: p.recompute(SPEC)),
    "complete": ("models", 1, lambda p: p.complete("Say yes.", "hosted-model")),
}


@pytest.fixture()
def answering(workspace):
    tables(workspace)
    workspace.genie = lambda q, who: {"content": [{"type": "text", "text": "Net revenue was $40."}], "structuredContent": {"cited_assets": [ORDERS], "agent": "agent:finance"}}
    workspace.checker = lambda p: "PROBE: SUPPORTS" if p.get("probe") else '{"value": 40, "unit": "USD", "period_start": "2026-11-01", "period_end": "2026-12-01"}'
    workspace.model = lambda prompt: '{"metric": "net revenue", "variants": [{"kind": "rewording", "question": "Show net revenue"}]}'
    workspace.ontology = lambda q: {"structuredContent": {"owner": "finance", "domain": "revenue", "certified_definitions": [{"id": "net", "source": VIEW, "measure": "net_revenue", "default": True}]}}
    return workspace


@pytest.mark.parametrize("name", CALLS)
def test_an_outage_is_waited_out_or_raised_and_never_an_answer(answering, adapter, name):
    """Nine kinds of outage, each at every request, passing and lasting: 18 inputs for a one-request call, 54 for a checker run."""
    route, requests, call = CALLS[name]
    clean = call(adapter())
    assert clean and len(answering.calls(route)) == requests, "the clean call must succeed, or this test proves nothing"
    seen = {"clean": 0, "postponed": 0}
    for kind in OUTAGES:
        for step in range(requests):
            for times in (1, 10 ** 6):
                answering.reset()
                answering.fail(route, kind, step, times)
                p = adapter()
                spent = controls.spent_today(p.store)
                try:
                    got = call(p)
                except Unavailable as e:
                    assert e.dependency in ("genie_one", "verifier", "ontology", "models", "warehouse"), "a paused worker must know what it waits for"
                    assert controls.spent_today(p.store) == spent, f"{kind}: nothing was learned, and it was charged"
                    seen["postponed"] += 1
                    continue
                assert got == clean, f"{kind} at request {step} changed the answer"
                assert not p.gaps(), f"{kind} at request {step} was reported as something else"
                seen["clean"] += 1
    assert seen["postponed"] >= requests * len(OUTAGES), "an outage that lasts must postpone"
    assert seen["clean"], "an outage that passes must be waited out"


def test_a_refused_request_says_what_was_not_read_and_a_required_one_postpones(answering, adapter):
    for status, reason in (("http_403", "no_access"), ("http_404", "not_configured"), ("http_400", "not_configured")):
        for route, what, call in (("ontology", "ontology", lambda p: p.definitions("What was churn last month?")), ("models", "model", lambda p: p.describe("What was churn last month?"))):
            answering.reset()
            answering.fail(route, status)
            p = adapter(**({"hosted_models": False} if route == "ontology" else {"ontology_mcp": False, "certified_route": False}))
            call(p)
            assert {"what": what, "reason": reason} in p.gaps()
            assert p.gaps() == [], "a gap is handed over once"
        for route, call in (("genie", CALLS["ask"][2]), ("jobs", CALLS["verify"][2])):
            answering.reset()
            answering.fail(route, status)
            with pytest.raises(Unavailable) as e:
                call(adapter())
            assert e.value.reason == reason and len(answering.calls(route)) == 1, "a refusal is not sent again and again"


def test_a_redirect_is_not_followed(answering, adapter):
    """Today's client follows one, and carries the workspace token to wherever it points."""
    answering.fail("genie", "http_302")
    with pytest.raises(Unavailable):
        adapter().ask("What was net revenue last month?")
    assert [r["path"] for r in answering.log] == ["/api/2.0/mcp/genie-one"]


def test_retry_after_is_honoured_and_a_date_does_not_crash(answering, adapter):
    for header, least in (("0.3", 0.3), ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0), ("soon", 0.0), ("-5", 0.0)):
        answering.reset()
        answering.fail("genie", "http_429", 0, 1, header)
        began = time.monotonic()
        assert adapter().ask("What was net revenue last month?").value == 40
        assert least <= time.monotonic() - began < least + 1.0
    answering.reset()
    answering.fail("genie", "http_429", retry_after="3600")
    with pytest.raises(Unavailable) as e:
        adapter({"endpoints": {"retries": 1}}).ask("What was net revenue last month?")
    assert e.value.retry_after == 3600, "whoever pauses the queue must know for how long"


def test_genies_own_error_is_an_answer_and_its_throttling_is_not(answering, adapter):
    answering.fail("genie", "isError", retry_after="PERMISSION_DENIED on a table")
    a = adapter().ask("What was net revenue last month?")
    assert (a.status, a.error, a.clarifying) == ("error", "tool_error", False)
    answering.reset()
    answering.fail("genie", "isError", retry_after="Rate limit exceeded, try again later")
    with pytest.raises(Unavailable):
        adapter().ask("What was net revenue last month?")


def test_an_mcp_reply_may_come_as_a_stream_or_as_plain_json(answering, adapter):
    for answering.stream in (False, True):
        assert adapter().ask("What was net revenue last month?").value == 40


# -- the checker job -------------------------------------------------------------------------
def test_a_start_whose_reply_was_lost_is_not_a_second_run(answering, adapter):
    answering.fail("jobs", "cut_short", 0, 1)
    assert adapter().verify("What was net revenue last month?").value == 40
    assert len(answering.runs) == 1 and answering.runs[1]["token"]
    adapter().verify("What was net revenue last month?")
    assert len({r["token"] for r in answering.runs.values()}) == 2, "a new check is a new run"


def test_a_late_run_is_cancelled_and_its_figure_is_never_read(answering, adapter):
    answering.polls = 10 ** 6
    with pytest.raises(Unavailable):
        adapter({"endpoints": {"verifier_timeout_seconds": 1}}).verify("What was net revenue last month?")
    assert [r["cancelled"] for r in answering.runs.values()] == [True]
    assert not [r for r in answering.log if "get-output" in r["path"]]


def test_how_a_run_ended_decides_what_was_learned(answering, adapter):
    """A task that failed twice is `route_failed`. A run the platform skipped, timed out, cancelled or broke says nothing."""
    p = adapter(metric_view_verifier=False)
    for code, learned in (("RUN_EXECUTION_ERROR", True), ("FAILED", True), ("SKIPPED", False), ("TIMEDOUT", False), ("CANCELED", False), ("INTERNAL_ERROR", False), ("CLUSTER_ERROR", False)):
        answering.runs, answering.ends = {}, ("TERMINATED", code)
        if learned:
            v = p.verify("What was net revenue last month?")
            assert (v.value, v.reason, len(answering.runs)) == (None, "route_failed", 2) and v.cost > 0
        else:
            with pytest.raises(Unavailable):
                p.verify("What was net revenue last month?")
    answering.runs, answering.ends = {}, lambda run: ("TERMINATED", "FAILED" if run["token"] == answering.runs[1]["token"] else "SUCCESS")
    assert p.verify("What was net revenue last month?").value == 40, "one failed run gets one second try"
    assert len(answering.runs) == 2


def test_the_checker_is_given_the_question_and_its_time_and_nothing_it_could_copy(answering, adapter):
    adapter().verify("What was net revenue last month?", "2026-12-10T08:00:00Z")
    given = answering.runs[1]["parameters"]
    assert set(given) == {"question", "as_of"} and given["as_of"].startswith("2026-12-10T08:00:00")


# -- the statements --------------------------------------------------------------------------
def test_a_statement_that_outlasts_its_cap_is_cancelled(answering, adapter):
    answering.statement_polls = 10 ** 6
    v = adapter({"verify": {"recompute_seconds": 1}}).recompute(SPEC)
    assert (v.value, v.reason) == (None, "route_failed")
    assert [s["cancelled"] for s in answering.statements.values()] == [True]


def test_a_recompute_runs_as_the_verifier_within_the_days_budget_and_the_stop_switch(answering, adapter):
    p = adapter()
    assert p.recompute(SPEC).value == 40
    call = answering.calls("sql")[0]
    assert call["who"] == "arbiter-verifier" and call["body"]["row_limit"] <= 10 and call["body"]["byte_limit"] <= 1_000_000
    assert "north" not in call["body"]["statement"]
    answering.reset()
    assert adapter({"budget": {"rerun_spend_cap_per_day": 0.001}}).recompute(SPEC).reason == "not_cleared"
    assert adapter(metric_view_verifier=False, certified_route=False).recompute(SPEC).reason == "not_cleared"
    controls.set_stop(p.store, True, "admin@example.invalid", "test")
    assert p.recompute(SPEC).reason == "not_cleared" and p.join_max_rows(ORDERS, ["region"]) is None
    assert not answering.calls("sql")


# -- sending ---------------------------------------------------------------------------------
def test_a_send_whose_reply_was_lost_is_not_repeated(answering, adapter):
    fix = {"type": "ontology_page", "title": "Net revenue", "draft": "Text", "target": "t", "fix_id": "fix_1"}
    for kind in ("cut_short", "hang", "reset", "http_503", "bad_json", "wrong_shape", "cut_stream"):
        answering.reset()
        answering.fail("ontology", kind)
        with pytest.raises(Unavailable) as e:
            adapter().send(fix, {"case_id": "c1"})
        assert len(answering.calls("ontology")) == 1, f"{kind}: the draft may be saved already"
        assert e.value.maybe_applied is True
    answering.reset()
    answering.fail("ontology", "http_429", 0, 1)          # certainly not applied: safe to send again
    assert adapter().send(fix, {"case_id": "c1"})["ref"] == "ontology-draft:page-1"


def test_a_connector_address_must_be_https(answering, adapter, monkeypatch):
    p = adapter()
    monkeypatch.setenv(p.cfg.get("endpoints.ticket_webhook_env"), answering.host + "/hook")
    with pytest.raises(NotConfigured):
        p.send({"type": "data_incident", "title": "t", "draft": "d", "target": "t", "fix_id": "f"}, {"case_id": "c"})
    assert not answering.calls("hook")
