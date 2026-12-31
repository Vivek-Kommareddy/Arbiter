"""Names and small helpers for the proofs in this folder."""
import os

DEEP = os.environ.get("ARBITER_DEEP") == "1"
A1, A2, A3 = "admin.one@example.invalid", "admin.two@example.invalid", "admin.three@example.invalid"
REV, REV2, APP, GOV = "rev.one@example.invalid", "rev.two@example.invalid", "app.one@example.invalid", "gov.one@example.invalid"
WHY = "Checked by hand against the source."


def who(role, email=None):
    return {"X-Arbiter-Dev-Role": role, "X-Arbiter-Dev-User": email or f"{role}.person@example.invalid"}


def waiting(store, **where):
    return [f for f in store.select("fixes", {"state": "awaiting_approval", **where}, order="created_at asc") if f["type"] != "recall_notice"]


class Api:
    """The app on a store of its own, asked as any person in any role."""

    def __init__(self, store):
        from fastapi.testclient import TestClient
        from app.backend import enterprise, main
        self.main, self.store, self.before = main, store, main.STORE
        main.STORE = store
        enterprise._incident_cache.clear()
        self.http = TestClient(main.app, raise_server_exceptions=False)

    def close(self):
        self.main.STORE = self.before

    def __call__(self, method, path, role="admin", email=None, body=None, **kw):
        from app.backend import enterprise
        enterprise._incident_cache.clear()
        return self.http.request(method, "/api" + path, headers={**who(role, email), **kw.pop("headers", {})}, **({"json": body} if body is not None else {}), **kw)

    def settle(self, reply, second=A2):
        """The second admin's half of a change."""
        assert reply.status_code == 202, reply.text
        done = self("POST", f"/changes/{reply.json()['request_id']}/decide", "admin", second, {"decision": "approved", "reason": WHY})
        assert done.status_code == 200, done.text
        return done.json()["request"]
