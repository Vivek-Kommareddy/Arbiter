"""A yes is `true` and nothing else: forty wrong values in every switch, every check and every setting read as a switch."""
import json

import pytest

from control.people import A1, REV, WHY
from core import controls
from core.config import Config, effective
from core.log import set_setting

WRONG = ["true", "True", "TRUE", "false", "False", "yes", "Yes", "no", "on", "off", "y", "n", "t", "f", "1", "0", "", " ", "enabled", "null", "None", "true ", " true", "vrai", "\u2713",
         0, 1, -1, 2, 0.0, 1.0, 0.5, 10 ** 12, [], [True], [False], {}, {"on": True}, {"value": True}, ["true"], "true\x00", "tru\u0435"]
assert len({json.dumps(v) for v in WRONG}) == len(WRONG) >= 40


def _state(store):
    return json.dumps([[r["key"], r["value"]] for r in store.select("settings", order="key asc")], sort_keys=True), store.count("change_requests")


def test_every_switch_and_check_refuses_every_wrong_value(shared):
    s, gate = shared.store, shared("GET", "/admin/gate").json()
    fields = [("PUT", "/admin/features", lambda v, f=f: {"flags": {f: v}}) for f in effective(shared.world.base, s).get("features")]
    fields += [("PUT", "/admin/gate", lambda v, d=d["dependency"]: {"dependencies": {d: v}}) for d in gate["dependencies"]]
    fields += [("PUT", "/admin/gate", lambda v, c=c["check"]: {"other_checks": {c: v}}) for c in gate["other_checks"]]
    fields += [("PUT", "/approval-modes/explanation", lambda v: {"unlocked": v}), ("POST", "/ops/stop", lambda v: {"on": v}), ("POST", "/admin/privacy/hold", lambda v: {"on": v})]
    case, fix = s.select("cases", limit=1)[0]["case_id"], s.select("fixes", limit=1)[0]["fix_id"]
    fields += [("POST", f"/cases/{case}/second-look", lambda v: {"agrees": v}), ("POST", f"/fixes/{fix}/at-target", lambda v: {"found": v})]
    before, asked = _state(s), 0
    from app.backend import guard
    for method, path, body in fields:
        for v in WRONG:
            guard.RATES.buckets.clear()
            r = shared(method, path, "admin", A1, {**body(v), "reason": WHY})
            assert r.status_code == 422, (path, v, r.status_code, r.text[:200])
            asked += 1
    assert _state(s) == before
    print(f"\n{len(fields)} switches and checks x {len(WRONG)} wrong values = {asked} requests")


def test_a_wrong_value_that_is_already_stored_is_off(shared):
    cfg, s = shared.world.base, shared.store
    names = [d["dependency"] for d in shared("GET", "/admin/gate").json()["dependencies"]]
    for v in WRONG:
        set_setting(s, "features", {"outbound": v, "auto_mode": v, "reruns": v}, "test")
        now = effective(cfg, s)
        assert not now.flag("outbound") and not now.flag("auto_mode") and not now.flag("reruns"), v
        set_setting(s, "compliance", {"dependencies": dict.fromkeys(names, v)}, "test")
        assert all(d["cleared"] is None for d in shared("GET", "/admin/gate").json()["dependencies"]), v
    for key in ("features", "compliance"):
        set_setting(s, key, {}, "test")


@pytest.mark.parametrize("wrong", [v for v in WRONG if v not in (False,)][:12] + [{"on": "false"}, {"on": 0}, [1]])
def test_a_damaged_stop_switch_stops(store, wrong):
    set_setting(store, "stop_switch", wrong, "test")
    assert controls.stopped(store)


@pytest.mark.parametrize("value", [0.49, 1.01, 2, -1, "0.9", True, None, "", [0.9], {"v": 0.9}, 1e9])
def test_a_threshold_is_a_number_in_its_range(shared, value):
    before = _state(shared.store)
    r = shared("PUT", "/approval-modes/ontology_page", "admin", A1, {"min_confidence": value, "reason": WHY})
    assert r.status_code in (400, 422) and _state(shared.store) == before


def test_a_field_nobody_knows_is_refused(shared):
    for method, path, body in (("PUT", "/admin/features", {"flags": {"reruns": False}, "falgs": {}}), ("POST", "/ops/stop", {"on": True, "off": False}),
                               ("PUT", "/admin/gate", {"dependancies": {"model_serving": True}}), ("PUT", "/approval-modes/reply", {"mod": "auto"})):
        assert shared(method, path, "admin", A1, body).status_code == 422, path
    assert shared("PUT", "/admin/features", "admin", A1, {"flags": {"no_such_switch": True}, "reason": WHY}).status_code == 400
    assert shared("POST", "/ops/stop", "reviewer", REV, {}).status_code == 422


@pytest.mark.parametrize("wrong", ["false", 0, "no", None, "", []])
def test_two_person_control_is_on_unless_the_file_says_false(wrong):
    from core import duties
    base = Config.load()
    assert duties.two_person(base) and duties.two_person(Config({**base.data, "duties": {"two_person": wrong}})) and duties.two_person(Config({}))
    assert not duties.two_person(Config({**base.data, "duties": {"two_person": False}}))
