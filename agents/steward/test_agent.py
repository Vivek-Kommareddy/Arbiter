"""Steward: drafts only. Invented data only."""
from board.schema import FIX_TYPES
from core import approvals


def test_steward_writes_drafts_and_nothing_leaves(stage2):
    fixes = stage2.store.select("fixes")
    assert fixes and {f["type"] for f in fixes} <= set(FIX_TYPES)
    assert not [f for f in fixes if f["state"] in approvals.DONE or f["handoff_ref"]]


def test_steward_has_no_outbound_tool():
    import inspect
    from agents.steward import agent
    src = inspect.getsource(agent)
    assert "platform.send" not in src and "handoff(" not in src
