"""An outage is never an answer: every way a call can fail, at every step it can fail at.

The invented server fails in eleven ways that are all outages (OUTAGES), the last reported inside a well-formed reply. Each is put at each request a call makes, once so
that a retry gets through and once so that none does. The result must be the clean one, or `Unavailable`. Nothing else."""
import time

import pytest

from core import benchmark, controls
from core.databricks_platform import DatabricksPlatform, NotConfigured
from core.platform import Interval, RecomputeSpec, Unavailable
from core.util import parse_ts
from tests.adapter.conftest import VIEW
from tests.adapter.fake_workspace import OUTAGES, SqlError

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
    """Eleven kinds of outage, each at every request, passing and lasting: 22 inputs for a one-request call, 66 for a checker run, 286 in all."""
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
    for text in ("PERMISSION_DENIED on a table", "Table main.ops.rate_limits not found", "[TABLE_OR_VIEW_NOT_FOUND] The table or view `main`.`web`.`service_unavailable` cannot be found.",
                 "user lacks SELECT on main.ops.http_500", "Column 'too many requests' cannot be resolved"):
        answering.reset()
        answering.fail("genie", "isError", retry_after=text)
        a = adapter().ask("What was net revenue last month?")
        assert (a.status, a.error, a.clarifying, len(answering.calls("genie"))) == ("error", "tool_error", False, 1), text
    for text in ("Rate limit exceeded, try again later", "The request timed out. Please try again.", "Internal server error (500)", "upstream connect error or disconnect/reset before headers", "DEADLINE_EXCEEDED",
                 "HTTP 503 from upstream", "Warehouse is starting, try again later", "Something went wrong.", ""):
        answering.reset()
        answering.fail("genie", "isError", retry_after=text or " ")
        with pytest.raises(Unavailable):
            adapter().ask("What was net revenue last month?")
    answering.reset()
    answering.genie = lambda q, who: {"isError": False}
    with pytest.raises(Unavailable):                       # nothing at all is not an empty answer
        adapter().ask("What was net revenue last month?")


def test_a_question_that_fails_while_another_is_answered_is_genies_own_failure(answering, adapter, lake):
    """A timeout may be the platform's or the question's. Another question is asked in between: only a failure that stays
    with the one question is an answer, or a case about a query that never ends would wait for ever."""
    slow, other, good = "What was net revenue last month?", "What was order count last month?", answering.genie
    benchmark.add(lake, other, 40.0, "correction", [ORDERS])

    def genie(broken, text="TIMEOUT: tool execute_sql exceeded 120 seconds"):
        n = [0]

        def reply(q, who):
            n[0] += 1
            return {"isError": True, "content": [{"type": "text", "text": text}]} if broken(q, n[0]) else good(q, who)
        return reply
    answering.genie = genie(lambda q, n: q == slow)
    a = adapter().ask(slow)
    assert (a.status, a.cost) == ("error", 0.15) and [c["body"]["params"]["arguments"]["question"] for c in answering.calls("genie")] == [slow, other, slow]
    answering.genie = genie(lambda q, n: n == 1)                       # it passes: the second answer is the answer
    assert (adapter().ask(slow).value, adapter().ask(slow).status) == (40, "ok")
    for broken, text in ((lambda q, n: True, "TIMEOUT"), (lambda q, n: n <= 2, "TIMEOUT"), (lambda q, n: q == slow, "Internal server error"), (lambda q, n: q == slow and n == 1 or n == 3, "HTTP 503 from upstream")):
        answering.genie = genie(broken, text)
        with pytest.raises(Unavailable):
            adapter().ask(slow)
    answering.genie = genie(lambda q, n: q == other, "PERMISSION_DENIED")      # a clear answer to the other one shows that Genie One is up
    assert adapter().ask(slow).value == 40
    n = []
    answering.genie = lambda q, who: n.append(q) or (good(q, who) if len(n) == 2 else {"isError": True, "content": [{"type": "text", "text": "Rate limit exceeded" if len(n) == 3 else "TIMEOUT"}]})
    with pytest.raises(Unavailable):                                   # the last failure says itself that it is the platform's
        adapter().ask(slow)
    lake.delete("benchmark", {"state": "active"})                      # with no other question known, nothing is concluded
    answering.genie = genie(lambda q, n: q == slow)
    with pytest.raises(Unavailable):
        adapter().ask(slow)


def test_the_question_asked_in_between_names_no_person(answering, adapter, lake):
    """With no benchmark yet it is one that somebody liked the answer to, screened as the benchmark's own questions are."""
    slow, good = "What was net revenue last month?", answering.genie
    for i, q in enumerate(("What was order count last month?", "What did jane.doe@example.invalid order last month?")):
        lake.insert("turns", {"turn_id": f"t{i}", "time": f"2026-12-0{i + 1}T08:00:00Z", "question": q, "answer": "It was 40.", "status": "ok", "pattern_key": f"k{i}"})
        lake.insert("signals", {"turn_id": f"t{i}", "thumb": "up", "impact_tier": 0, "follow_ups": 0})
    answering.genie = lambda q, who: {"isError": True, "content": [{"type": "text", "text": "TIMEOUT"}]} if q == slow else good(q, who)
    assert adapter().ask(slow).status == "error"
    assert [c["body"]["params"]["arguments"]["question"] for c in answering.calls("genie")] == [slow, "What was order count last month?", slow]


def test_every_server_error_is_an_outage_whatever_its_number(answering, adapter):
    """Ten codes outside the usual four, on five calls. A gateway in front of a workspace has codes of its own."""
    fix = {"type": "ontology_page", "title": "Net revenue", "draft": "Text", "target": "t", "fix_id": "fix_1"}
    for code in (501, 505, 507, 509, 520, 521, 522, 524, 529, 530):
        for name in ("complete", "describe", "recompute", "ask"):
            answering.reset()
            answering.fail(CALLS[name][0], f"http_{code}")
            p = adapter()
            with pytest.raises(Unavailable):
                CALLS[name][2](p)
            assert not p.gaps()
        answering.reset()
        answering.fail("ontology", f"http_{code}")
        with pytest.raises(Unavailable) as e:
            adapter().send(fix, {"case_id": "c1"})
        assert e.value.maybe_applied is True and len(answering.calls("ontology")) == 1


def test_a_table_may_be_called_anything(answering, adapter, lake):
    """Names that are also words for an outage, in the ways a warehouse quotes them. None is an outage, and a real one still is."""
    for name in ("sessions", "session", "connections", "connection", "maintenance", "timeouts", "http_503", "unavailable_items", "permission denied", "is a view"):
        for text in (f"ServerOperationError [TABLE_OR_VIEW_NOT_FOUND] The table or view `main`.`web`.`{name}` cannot be found. Verify the spelling. SQLSTATE: 42P01", f"Table main.web.{name} not found", f"Table or view '{name}' not found",
                     f"AnalysisException: cannot resolve '`x`' given input columns: [{name}_id]"):
            if " " in name and "main.web" in text and "`" not in text:
                continue
            lake.errors = {"DESCRIBE HISTORY": RuntimeError(text)}
            p = adapter()
            assert p.asset_health(ORDERS, "2026-11-10T12:00:00Z").known is False and p.gaps() == [{"what": "history", "reason": "malformed"}], text
            answering.sql.run = lambda *a, t=text: (_ for _ in ()).throw(SqlError("BAD_REQUEST", t))
            try:
                assert adapter().recompute(SPEC).reason == "route_failed", text
            finally:
                del answering.sql.run
    for text in ("[INVALID_HANDLE.SESSION_CLOSED] The handle is invalid", "[REQUEST_LIMIT_EXCEEDED] table `main`.`a`.`b` not found in time", "HTTPSConnectionPool: Max retries exceeded", "Connection reset by peer", "Session is closed",
                 "Error during request to server: HTTP 520", "The warehouse is undergoing maintenance"):
        lake.errors = {"DESCRIBE HISTORY": RuntimeError(text)}
        with pytest.raises(Unavailable):
            adapter().asset_health(ORDERS, "2026-11-10T12:00:00Z")
        answering.sql.run = lambda *a, t=text: (_ for _ in ()).throw(SqlError("BAD_REQUEST", t))
        try:
            with pytest.raises(Unavailable):
                adapter().recompute(SPEC)
        finally:
            del answering.sql.run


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


def test_how_a_run_ended_decides_what_was_learned(answering, adapter, monkeypatch):
    """A task that failed twice is `route_failed`. A run the platform skipped, timed out, cancelled or broke says nothing."""
    p = adapter(metric_view_verifier=False)
    for code, learned in (("RUN_EXECUTION_ERROR", True), ("FAILED", True), ("SKIPPED", False), ("TIMEDOUT", False), ("CANCELED", False), ("INTERNAL_ERROR", False), ("CLUSTER_ERROR", False),
                          ("CLOUD_FAILURE", False), ("REPOSITORY_CHECKOUT_FAILED", False), ("LIBRARY_INSTALLATION_ERROR", False), ("SUCCESS_WITH_FAILURES", False), ("A NEW CODE", False)):
        answering.runs, answering.ends = {}, ("TERMINATED", code)
        if learned:
            v = p.verify("What was net revenue last month?")
            assert (v.value, v.reason, len(answering.runs)) == (None, "route_failed", 2) and v.cost > 0
        else:
            with pytest.raises(Unavailable):
                p.verify("What was net revenue last month?")
    real = answering._jobs
    with monkeypatch.context() as patch:
        for kind, outage in (("CLOUD_FAILURE", True), ("INTERNAL_ERROR", True), ("CLIENT_ERROR", False)):          # the same code, and whose failure it was
            patch.setattr(answering, "_jobs", lambda path, body, k=kind: (200, {"status": {"state": "TERMINATED", "termination_details": {"code": "RUN_EXECUTION_ERROR", "type": k}}}) if "runs/get?" in path else real(path, body), raising=False)
            if outage:
                with pytest.raises(Unavailable):
                    p.verify("What was net revenue last month?")
            else:
                assert p.verify("What was net revenue last month?").reason == "route_failed"
    answering.runs, answering.ends = {}, lambda run: ("TERMINATED", "FAILED" if run["token"] == answering.runs[1]["token"] else "SUCCESS")
    assert p.verify("What was net revenue last month?").value == 40, "one failed run gets one second try"
    assert len(answering.runs) == 2


def test_a_run_whose_output_is_not_where_it_is_looked_for_retires_nothing(answering, adapter, lake, monkeypatch):
    """The names of the output fields are guesses. A wrong guess is not "no figure": read so, one run would retire every question."""
    real, shape = answering._jobs, {}
    monkeypatch.setattr(answering, "_jobs", lambda path, body: (200, shape) if "get-output" in path else real(path, body), raising=False)
    p = adapter(metric_view_verifier=False)
    for m in ("one", "two", "three"):
        benchmark.add(lake, f"What was net revenue last month in {m}?", 40.0, "correction", [ORDERS])
    for shape in ({}, {"metadata": {}}, {"error": "internal error", "metadata": {}}, {"genie_code_task_output": {"text": '{"value": 40}'}}):
        with pytest.raises(Unavailable) as e:
            p.verify("What was net revenue last month?")
        assert e.value.reason == "malformed"
        with pytest.raises(Unavailable):
            benchmark.reverify(lake, p.cfg, p)
    for shape in ({"notebook_output": {"result": '{"value": 40}', "truncated": True}}, {"notebook_output": {}}, {"notebook_output": {"result": ""}}, {"genie_code_output": {"text": "I would say forty."}}):      # the task wrote nothing whole: it failed
        assert p.verify("What was net revenue last month?").reason == "route_failed"
        assert benchmark.reverify(lake, p.cfg, p)["retired"] == 0
    assert lake.count("benchmark", {"state": "active"}) == 3


def test_the_wait_for_a_run_ends_well_inside_the_lease(adapter):
    assert [adapter({"queue": {"lease_seconds": lease}, "endpoints": {"verifier_timeout_seconds": wait}})._job_timeout() for lease, wait in ((1800, 600), (1800, 5000), (300, 600), (1, 600))] == [600, 900, 150, 1]


def test_a_long_retry_after_does_not_hold_a_worker(answering, adapter, monkeypatch):
    slept = []
    monkeypatch.setattr("core.databricks_platform.time.sleep", slept.append)
    answering.fail("genie", "http_429", 0, 1, "100")
    assert adapter().ask("What was net revenue last month?").value == 40 and 60 <= slept[0] <= 75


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


def test_a_statement_that_never_got_a_warehouse_says_nothing_and_a_refused_one_is_not_cleared(answering, adapter, monkeypatch):
    monkeypatch.setattr(answering, "_sql", lambda path, body: (200, {"statement_id": "s1", "status": {"state": "PENDING"}}), raising=False)
    with pytest.raises(Unavailable):
        adapter({"verify": {"recompute_seconds": 1}}).recompute(SPEC)
    for error in ({"error_code": "BAD_REQUEST", "message": "[INSUFFICIENT_PERMISSIONS] Insufficient privileges"}, {"error_code": "PERMISSION_DENIED", "message": ""}):
        monkeypatch.setattr(answering, "_sql", lambda path, body, e=error: (200, {"statement_id": "s1", "status": {"state": "FAILED", "error": e}}), raising=False)
        p = adapter()
        assert p.recompute(SPEC).reason == "not_cleared" and p.gaps() and controls.spent_today(p.store) == 0


def test_a_recompute_runs_as_the_verifier_within_the_days_budget_and_the_stop_switch(answering, adapter):
    p = adapter()
    assert p.recompute(SPEC).value == 40 and controls.spent_today(p.store) == p.cfg.get("budget.cost_per_recompute", 0.02)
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
    for kind in ("cut_short", "hang", "reset", "http_503", "bad_json", "wrong_shape", "cut_stream", "told", "http_302"):
        answering.reset()
        answering.fail("ontology", kind)
        with pytest.raises(Unavailable) as e:
            adapter().send(fix, {"case_id": "c1"})
        assert len(answering.calls("ontology")) == 1, f"{kind}: the draft may be saved already"
        assert e.value.maybe_applied is True
    answering.reset()
    answering.fail("ontology", "http_429", 0, 1)          # certainly not applied: the approval desk may send it again, the connector does not
    with pytest.raises(Unavailable) as e:
        adapter().send(fix, {"case_id": "c1"})
    assert e.value.maybe_applied is False and len(answering.calls("ontology")) == 1
    assert adapter().send(fix, {"case_id": "c1"})["ref"] == "ontology-draft:page-1"
    answering.reset()
    answering.fail("ontology", "isError", retry_after="PERMISSION_DENIED")
    with pytest.raises(NotConfigured):                      # it says it did nothing
        adapter().send(fix, {"case_id": "c1"})


def test_a_ticket_whose_reply_was_lost_is_not_filed_twice(answering, adapter, monkeypatch):
    p, real = adapter(), DatabricksPlatform._send
    monkeypatch.setenv(p.cfg.get("endpoints.ticket_webhook_env"), "https://tickets.example.invalid/hook")
    monkeypatch.setattr(DatabricksPlatform, "_send", lambda self, url, *a, **k: real(self, url.replace("https://tickets.example.invalid", answering.host), *a, **k))
    fix = {"type": "data_incident", "title": "t", "draft": "d", "target": "t", "fix_id": "fix_9"}
    assert p.send(fix, {"case_id": "c"})["ref"].startswith("data_incident:") and answering.calls("hook")[0]["headers"]["Idempotency-Key"] == "fix_9"
    for kind in ("http_500", "http_520", "http_302", "reset", "cut_short"):
        answering.reset()
        answering.fail("hook", kind)
        with pytest.raises(Unavailable) as e:
            p.send(fix, {"case_id": "c"})
        assert e.value.maybe_applied is True and len(answering.calls("hook")) == 1, kind
    answering.reset()
    answering.fail("hook", "http_400")
    with pytest.raises(NotConfigured):
        p.send(fix, {"case_id": "c"})


def test_a_connector_address_must_be_https(answering, adapter, monkeypatch):
    p = adapter()
    monkeypatch.setenv(p.cfg.get("endpoints.ticket_webhook_env"), answering.host + "/hook")
    with pytest.raises(NotConfigured):
        p.send({"type": "data_incident", "title": "t", "draft": "d", "target": "t", "fix_id": "f"}, {"case_id": "c"})
    assert not answering.calls("hook")
