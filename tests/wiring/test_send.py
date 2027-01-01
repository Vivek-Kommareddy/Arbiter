"""A connector sends once, and every failure says whether the target may have it. Fifteen ways the target can fail, for both kinds of target, and seven more."""
import socket

import pytest

from core import approvals
from core.databricks_platform import DatabricksPlatform, NotConfigured
from core.platform import Unavailable
from tests.adapter.conftest import _server, adapter, lake, workspace  # noqa: F401

TICKET = {"type": "data_incident", "title": "t", "draft": "d", "target": "t", "fix_id": "fix_9"}
PAGE = {"type": "ontology_page", "title": "Net revenue", "draft": "Text", "target": "t", "fix_id": "fix_1"}
MAYBE = ("cut_short", "hang", "reset", "http_500", "http_503", "http_520", "http_302", "http_408", "http_409")
NOT = ("http_429", "http_425", "http_400", "http_401", "http_403", "http_404")


@pytest.fixture()
def ticketing(workspace, adapter, monkeypatch):  # noqa: F811
    p, real = adapter(), DatabricksPlatform._send
    monkeypatch.setenv(p.cfg.get("endpoints.ticket_webhook_env"), "https://tickets.example.invalid/hook")
    monkeypatch.setattr(DatabricksPlatform, "_send", lambda self, url, *a, **k: real(self, url.replace("https://tickets.example.invalid", workspace.host), *a, **k))
    return p


@pytest.mark.parametrize("kind, applied", [(k, True) for k in MAYBE] + [(k, False) for k in NOT])
@pytest.mark.parametrize("fix, route", [(TICKET, "hook"), (PAGE, "ontology")])
def test_every_failure_says_whether_it_may_have_arrived(ticketing, workspace, fix, route, kind, applied):  # noqa: F811
    workspace.fail(route, kind)
    with pytest.raises((Unavailable, NotConfigured)) as e:
        ticketing.send(fix, {"case_id": "c"})
    assert e.value.maybe_applied is applied and len(workspace.calls(route)) == 1
    assert approvals._never_arrived(e.value) is not applied


def test_nobody_there_and_nothing_set_up_are_known_not_to_have_arrived(ticketing, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    real = DatabricksPlatform._send
    monkeypatch.setattr(DatabricksPlatform, "_send", lambda self, url, *a, **k: real(self, f"http://127.0.0.1:{port}/hook", *a, **k))
    with pytest.raises(Unavailable) as e:
        ticketing.send(TICKET, {"case_id": "c"})
    assert e.value.maybe_applied is False
    monkeypatch.delenv(ticketing.cfg.get("endpoints.ticket_webhook_env"))
    with pytest.raises(NotConfigured) as e:
        ticketing.send(TICKET, {"case_id": "c"})
    assert e.value.maybe_applied is False


def test_a_login_that_fails_sent_nothing(ticketing, monkeypatch):
    def broken(identity=None):
        raise RuntimeError("no token")
    monkeypatch.setattr(ticketing, "_sdk", broken)
    with pytest.raises(Unavailable) as e:
        ticketing.send(PAGE, {"case_id": "c"})
    assert e.value.maybe_applied is False


def test_an_answer_of_the_tool_that_is_no_answer_may_have_been_applied(ticketing, workspace):  # noqa: F811
    for kind in ("bad_json", "wrong_shape", "cut_stream", "told"):
        workspace.reset()
        workspace.fail("ontology", kind)
        with pytest.raises(Unavailable) as e:
            ticketing.send(PAGE, {"case_id": "c"})
        assert e.value.maybe_applied is True and len(workspace.calls("ontology")) == 1, kind
