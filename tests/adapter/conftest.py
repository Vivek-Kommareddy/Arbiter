"""Everything here runs against tests/adapter/fake_workspace.py: an invented workspace on this machine."""
import os

import pytest

from core import periods, util
from core.config import Config
from core.databricks_platform import DatabricksPlatform
from core.log import set_setting
from tests.adapter import calendar_reference
from tests.adapter.fake_workspace import FakeWorkspace, Lakehouse, install_sdk

DEEP = os.environ.get("ARBITER_DEEP") == "1"
VIEW = "main.finance.revenue_view"
FAST = {"deployment": {"mode": "databricks"}, "catalog": "main",
        "endpoints": {"retries": 2, "retry_seconds": 0.01, "timeout_seconds": 0.5, "poll_seconds": 0.02, "verifier_timeout_seconds": 5, "verifier_job_id": "1", "model_endpoint": "hosted-model",
                      "verifier_metric_views": {
                          "net_revenue": {"view": VIEW, "measure": "net_revenue", "time": "order_date", "words": ["net revenue", "net sales"], "segments": {"region": ["north", "south", "east"]},
                                          "unit": "USD", "owner": "finance"},
                          "order_count": {"view": VIEW, "measure": "order_count", "time": "order_date", "segments": {"region": ["north", "south", "east"], "channel": ["web", "store"]}}}},
        "verify": {"certified_sources": {"main.finance.orders": {"time": "order_date"}, "main.finance.customers": {}}, "recompute_seconds": 2},
        "identities": {"verifier": "arbiter-verifier"}}


@pytest.fixture(scope="session")
def _server():
    w = FakeWorkspace()
    yield w
    w.close()


@pytest.fixture()
def workspace(_server, monkeypatch):
    w = _server
    w.reset()
    w.runs, w.statements, w.polls, w.statement_polls, w.ends, w.stream = {}, {}, 1, 0, ("TERMINATED", "SUCCESS"), False
    w.checker = lambda parameters: '{"value": 10}'
    w.ontology = lambda query: {"content": [], "structuredContent": {}}
    w.genie = lambda question, who: {"content": [{"type": "text", "text": "Net revenue was $10."}], "structuredContent": {}}
    w.model = lambda prompt: "{}"
    install_sdk(monkeypatch, w.host)
    monkeypatch.setattr(periods, "window", calendar_reference.window)
    monkeypatch.setenv("DATABRICKS_WAREHOUSE_ID", "abc123")
    for who in ("ARBITER_VERIFIER", "ARBITER_TEST_FULL"):
        monkeypatch.setenv(f"ARBITER_SP_{who}_CLIENT_ID", who.lower().replace("_", "-"))
        monkeypatch.setenv(f"ARBITER_SP_{who}_CLIENT_SECRET", "invented")
    yield w
    util.set_now(None)


@pytest.fixture()
def lake():
    s = Lakehouse()
    s.ensure_schema()
    return s


@pytest.fixture()
def adapter(workspace, lake):
    """A real adapter with every switch on, against the invented workspace. `adapter(**flags)` changes switches."""
    def make(over=None, **flags):
        on = {"genie_one_mcp": True, "genie_code_task": True, "metric_view_verifier": True, "ontology_mcp": True, "hosted_models": True, "certified_route": True, "reruns": True, **flags}
        cfg = Config.load(overrides=FAST).with_overrides({"features": on}).with_overrides(over or {})
        set_setting(lake, "features", on, "test")
        return DatabricksPlatform(cfg, lake)
    return make
