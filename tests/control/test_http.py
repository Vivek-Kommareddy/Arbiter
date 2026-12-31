"""The edge of the app: who a request comes from, where it was started, how large it is, and what every answer carries."""
import base64
import hashlib
import io
import json
import re
import urllib.error

import pytest

from app.backend import auth, guard
from control.people import A1, REV, WHY
from core.config import Config

SITE = {"content-type": "application/json"}


# ---- started by this app's own pages --------------------------------------------------------------------------------
@pytest.mark.parametrize("headers,allowed", [
    ({"sec-fetch-site": "cross-site"}, False), ({"sec-fetch-site": "same-site"}, False), ({"sec-fetch-site": "garbage"}, False),
    ({"sec-fetch-site": "same-origin"}, True), ({"sec-fetch-site": "none"}, True),
    ({"origin": "https://evil.example.invalid"}, False), ({"origin": "null"}, False), ({"origin": "http://testserver.evil.example.invalid"}, False),
    ({"origin": "http://testserver"}, True), ({"origin": "https://arbiter.example.invalid", "x-forwarded-host": "arbiter.example.invalid"}, True),
    ({"origin": "https://evil.example.invalid", "sec-fetch-site": "cross-site", "x-forwarded-host": "testserver"}, False), ({}, True)])
def test_a_change_is_started_by_this_app_only(shared, headers, allowed):
    r = shared("POST", "/ops/alerts/seen", "admin", A1, headers=headers)
    assert (r.status_code == 200) == allowed and (allowed or r.status_code == 403)


def test_a_form_on_another_page_changes_nothing(shared):
    for kind in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", ""):
        r = shared("POST", "/ops/stop", "admin", A1, content=b'{"on": true}', headers={"content-type": kind})
        assert r.status_code == 415, kind


def test_a_large_body_is_refused_whatever_length_it_states(shared):
    from core import controls
    big = json.dumps({"on": True, "reason": "x" * 8_000_000}).encode()
    assert shared("POST", "/ops/stop", "admin", A1, content=big, headers=SITE).status_code == 413

    def pieces():
        for i in range(0, len(big), 65536):
            yield big[i:i + 65536]
    assert shared("POST", "/ops/stop", "admin", A1, content=pieces(), headers=SITE).status_code == 413        # no length stated at all
    assert shared("POST", "/ops/stop", "admin", A1, {"on": True, "reason": "x" * 5000}).status_code == 422 and not controls.stopped(shared.store)


def test_every_answer_carries_the_headers(shared):
    for r in (shared("GET", "/livez"), shared("GET", "/overview"), shared("GET", "/overview", "none"), shared("GET", "/nothing-here"), shared.http.get("/")):
        assert r.headers["x-content-type-options"] == "nosniff" and "frame-ancestors 'none'" in r.headers["content-security-policy"] and r.headers["referrer-policy"]
        assert "unsafe-eval" not in r.headers["content-security-policy"] and "script-src 'self'" in r.headers["content-security-policy"]
    assert shared("GET", "/overview").headers["cache-control"] == "no-store"
    assert "paths" not in shared.http.get("/openapi.json").text


def test_the_pages_own_scripts_are_the_only_inline_ones_allowed(tmp_path):
    (tmp_path / "index.html").write_text("<html><script>one()</script><script src='/a.js'></script></html>")
    policy = guard._policy(tmp_path)
    digest = base64.b64encode(hashlib.sha256(b"one()").digest()).decode()
    assert f"'sha256-{digest}'" in policy and policy.count("sha256-") == 1 and "script-src 'self' 'unsafe-inline'" not in policy


def test_a_page_far_away_and_a_huge_page_are_bounded(shared):
    for path in ("/cases", "/recalls", "/incidents", "/audit"):
        r = shared("GET", f"{path}?page=99999999999999&page_size=99999999")
        assert r.status_code in (200, 422), path
        if r.status_code == 200:
            assert r.json().get("page_size", 0) <= 1000
        assert shared("GET", f"{path}?page=-5&page_size=0").status_code in (200, 422)


def test_a_person_who_asks_too_fast_waits(shared, monkeypatch):
    monkeypatch.setitem(guard.RATE, "change", (60, 5))
    got = [shared("POST", "/ops/alerts/seen", "admin", A1).status_code for _ in range(8)]
    assert got[:5] == [200] * 5 and 429 in got[5:]
    assert shared("POST", "/ops/alerts/seen", "admin", "somebody.else@example.invalid").status_code == 200


def test_an_answer_the_privacy_gate_cannot_read_is_not_given(shared, monkeypatch):
    from core import privacy
    monkeypatch.setattr(privacy.Gate, "apply", lambda *a, **k: 1 / 0)
    r = shared("GET", "/cases")
    assert r.status_code == 500 and "cases" not in r.json()


# ---- who somebody is, in a workspace -----------------------------------------------------------------------------------
@pytest.fixture()
def workspace(shared, monkeypatch):
    """The app as it runs in a workspace, with a pretend directory in place of the real one."""
    monkeypatch.setenv("ARBITER_HASH_SALT", "a salt for this test")
    data = {**Config.load().data, "roles": {"admins": [A1], "approvers": ["g-approvers"], "reviewers": [REV]}}
    data["deployment"] = {**data["deployment"], "mode": "databricks"}
    cfg = Config(data)
    shared.main.app.state.cfg = lambda: cfg
    people = {"tok-admin": {"email": A1, "names": [A1, "alias.one@example.invalid"], "groups": []}, "tok-rev": {"email": REV, "names": [REV], "groups": ["g-approvers"]},
              "tok-new": {"email": "new@example.invalid", "names": ["new@example.invalid"], "groups": []}, "tok-ws": {"email": "ws@example.invalid", "names": ["ws@example.invalid"], "groups": ["admins"]}}
    asked = []

    def who(token):
        asked.append(token)
        if token == "tok-down":
            raise TimeoutError("directory")
        if token not in people:
            raise urllib.error.HTTPError("x", 401, "no", {}, io.BytesIO())
        return people[token]
    monkeypatch.setattr(auth, "_who", who)
    auth._known.clear()
    before = shared.main.app.state.cfg

    def me(**headers):
        return shared.http.get("/api/me", headers={k.replace("_", "-"): v for k, v in headers.items()})
    me.asked = asked
    yield me
    auth._known.clear()
    from core.config import effective
    assert before
    shared.main.app.state.cfg = lambda: effective(shared.main.BASE, shared.main.STORE)


def test_headers_alone_are_nobody(workspace):
    assert workspace(x_forwarded_email=A1).status_code == 401
    assert workspace(x_forwarded_preferred_username=A1, x_forwarded_user=A1).status_code == 401
    assert workspace(x_arbiter_dev_user=A1, x_arbiter_dev_role="admin").status_code == 401
    assert workspace(x_forwarded_access_token="made-up", x_forwarded_email=A1).status_code == 401
    assert workspace.asked == ["made-up"]


def test_a_token_is_its_owner_and_nobody_else(workspace):
    assert workspace(x_forwarded_access_token="tok-rev", x_forwarded_email=A1).status_code == 401
    me = workspace(x_forwarded_access_token="tok-rev", x_forwarded_email=REV, x_arbiter_dev_role="admin").json()
    assert me["email"] == REV and sorted(me["roles"]) == ["approver", "reviewer"]
    assert workspace(x_forwarded_access_token="tok-admin", x_forwarded_email="ALIAS.one@example.invalid").json()["roles"] == ["admin"]
    assert workspace(x_forwarded_access_token="tok-new").json()["roles"] == [] and workspace(x_forwarded_access_token="tok-ws").json()["roles"] == ["admin"]


def test_a_directory_that_does_not_answer_lets_nobody_in_and_is_asked_again(workspace):
    assert workspace(x_forwarded_access_token="tok-down").status_code == 503 and workspace(x_forwarded_access_token="tok-down").status_code == 503
    assert workspace.asked == ["tok-down", "tok-down"] and not auth._known
    for _ in range(3):
        workspace(x_forwarded_access_token="tok-admin")
    assert workspace.asked.count("tok-admin") == 1 and "tok-admin" not in repr(auth._known)       # kept for five minutes, under a digest


def test_the_cache_of_people_is_bounded(workspace, monkeypatch):
    monkeypatch.setattr(auth, "KEEP_MOST", 8)
    monkeypatch.setattr(auth, "_who", lambda t: {"email": f"{t}@example.invalid", "names": [f"{t}@example.invalid"], "groups": []})
    for n in range(50):
        assert workspace(x_forwarded_access_token=f"t{n}").status_code == 200
    assert len(auth._known) <= 8


def test_no_route_reads_a_header_for_who_somebody_is():
    from pathlib import Path
    for f in Path(guard.__file__).parent.glob("*.py"):
        if f.name not in ("auth.py", "guard.py"):
            assert not re.search(r"x-forwarded|x-arbiter-dev", f.read_text().lower()), f.name
    assert WHY
