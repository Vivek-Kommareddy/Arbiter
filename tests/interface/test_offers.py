"""What a page offers is what the server does: a button that is always refused is worse than none, and a sum has to add up."""
import pytest

from board.schema import CASE_STATES
from control.people import REV, WHY, Api
from core import duties, privacy


@pytest.fixture(scope="module")
def world():
    import conftest
    return conftest.World(investigate=True)


@pytest.fixture
def api(world):
    a = Api(world.store)
    yield a
    a.close()


def _case(world, state):
    c = next(c for c in world.store.select("cases", {"state": ("in", ["review", "act", "close", "prove"])}, order="case_id asc") if world.store.count("verdicts", {"case_id": c["case_id"], "superseded": False}))
    world.store.update("cases", {"case_id": c["case_id"]}, {"state": state})
    return c["case_id"]


@pytest.mark.parametrize("state", CASE_STATES)
def test_the_review_of_a_verdict_is_offered_where_it_is_taken(world, api, state):
    """A case whose fix was under way showed `Review the verdict`, and the server always said no."""
    case = _case(world, state)
    shown = api("GET", f"/cases/{case}", "reviewer", REV).json()["case"]
    assert not shown.get("withheld"), "a small group proves nothing here"
    got = api("POST", f"/cases/{case}/review", "reviewer", REV, {"outcome": "confirmed", "reason": WHY, "verdict": None, "sub_cause": None})
    assert shown["may_review"] is (got.status_code == 200) is (state == "review"), (state, got.text)
    assert (shown["review_note"] is None) is (state == "review")
    if state == "act":      # and the way there is a real one
        waits = world.store.count("fixes", {"case_id": case, "state": "awaiting_approval"})
        assert ("sends the draft back" in shown["review_note"]) is bool(waits)


def test_somebody_who_complained_is_told_so_and_looking_is_no_exception(world, api):
    case = _case(world, "review")
    turn = world.store.get("cases", case)["turn_id"]
    world.store.update("turns_redacted", {"turn_id": turn}, {"person_hash": privacy.hash_person(REV, world.base)})
    shown = api("GET", f"/cases/{case}", "reviewer", REV).json()["case"]
    assert shown["may_review"] is False and "you raised one of the complaints" in shown["review_note"].lower()
    assert api("POST", f"/cases/{case}/review", "reviewer", REV, {"outcome": "confirmed", "reason": WHY, "verdict": None, "sub_cause": None}).status_code in (403, 409)
    was = duties._base, api.main.BASE.data.get("duties")
    try:
        api.main.BASE.data["duties"] = {"two_person": False}
        api("GET", f"/cases/{case}", "reviewer", REV)
        assert not world.store.count("activity_log", {"action": "duties.one_person"}), "a page that was opened is not an act"
    finally:
        duties._base = was[0]
        api.main.BASE.data["duties"] = was[1]


def test_nobody_else_is_told_about_a_review(world, api):
    shown = api("GET", f"/cases/{_case(world, 'act')}", "approver", "app.two@example.invalid").json()["case"]
    assert shown["may_review"] is False and shown["review_note"] is None


def test_every_part_of_a_case_is_paid_for_once(world):
    """The closing entry carried the price of every agent again, so an investigation was shown at twice what it cost."""
    s, seen = world.store, 0
    for m in s.select("messages", {"kind": "handoff"}):
        log = s.select("activity_log", {"subject": m["case_id"], "action": ("in", ["agent.run", "investigation.closed"])})
        seen += bool(m["payload"]["cost"])
        assert sum(a["cost"] or 0 for a in log) == pytest.approx(m["payload"]["cost"]) == pytest.approx(next(a["detail"]["cost_of_all"] for a in log if a["action"] == "investigation.closed"))
    assert seen > 5


def test_a_reviewer_without_rights_of_their_own_still_gets_the_page(world):
    """The raw question is read with the reviewer's own rights. Without them the whole page answered 500."""
    from app.backend import agents_view, views

    class Refused:
        def __getattr__(self, name):
            raise PermissionError("User does not have USE CATALOG on Catalog 'secret_catalog'")
    case = _case(world, "review")
    page = views.case_detail(world.store, world.base, case, Refused(), True)
    assert page["restricted"] is None and "CAN USE" in page["restricted_missing"] and page["verdicts"] and page["evidence"]
    talk = agents_view.investigation(world.store, case, Refused())
    assert talk["notes"] is None and "CAN USE" in talk["notes_missing"] and talk["messages"]
    assert "secret_catalog" not in str(page["restricted_missing"]) + str(talk["notes_missing"])
