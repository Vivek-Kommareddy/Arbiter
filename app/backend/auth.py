"""Who is calling, and what they may do.

In a Databricks App the platform forwards the signed-in person's own access token. The person is whoever the workspace
says that token belongs to. The forwarded name and address headers are only compared with it: a header is something a
caller can write, a token is not. Locally (invented data only) a developer header picks the person and role, so every
surface can be previewed. UNTESTED in a workspace (docs/untested.md U49).
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import urllib.error
import urllib.request

from fastapi import HTTPException, Request

from core import privacy

ROLES = ("admin", "approver", "reviewer", "governance")
KEEP_SECONDS, KEEP_MOST = 300, 2000
_known: dict[str, tuple[float, dict]] = {}      # sha256 of the token -> (until, who). Never the token, and never a failure.
_lock = threading.Lock()


def _who(token: str) -> dict:
    """Ask the workspace whose token this is: {"email", "names", "groups"}."""
    from databricks.sdk.core import Config as SdkConfig  # type: ignore
    req = urllib.request.Request(SdkConfig().host.rstrip("/") + "/api/2.0/preview/scim/v2/Me", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        me = json.loads(resp.read())
    names = [me.get("userName")] + [e.get("value") for e in me.get("emails") or []]
    names = [str(n).strip().lower() for n in names if n]
    return {"email": names[0] if names else "", "names": names, "groups": [str(g["display"]) for g in me.get("groups") or [] if g.get("display")]}


def identity(token: str) -> dict:
    key, now = hashlib.sha256(token.encode()).hexdigest(), time.time()
    with _lock:
        hit = _known.get(key)
    if hit and hit[0] > now:
        return hit[1]
    try:
        who = _who(token)
    except urllib.error.HTTPError as exc:
        raise HTTPException(401 if exc.code in (400, 401, 403) else 503, "The workspace did not accept this sign-in." if exc.code in (400, 401, 403) else "The workspace could not say who is signed in. Try again.")
    except Exception:
        raise HTTPException(503, "The workspace could not say who is signed in. Try again.")
    if not who["email"]:
        raise HTTPException(401, "The workspace gave no name for this sign-in.")
    with _lock:
        if len(_known) >= KEEP_MOST:
            for k in sorted(_known, key=lambda k: _known[k][0])[:KEEP_MOST // 4]:
                del _known[k]
        _known[key] = (now + KEEP_SECONDS, who)
    return who


def current_user(request: Request) -> dict:
    from app.backend.guard import RATES, SAFE
    cfg = request.app.state.cfg()
    if cfg.sim:
        email = request.headers.get("x-arbiter-dev-user") or "finance.01@example.invalid"
        asked = request.headers.get("x-arbiter-dev-role") or "admin"
        roles = list(ROLES) if asked == "admin" else [asked] if asked in ROLES else []
        user = {"email": email, "name": email.split("@")[0], "roles": roles, "token": None, "sim": True}
    else:
        token = (request.headers.get("x-forwarded-access-token") or "").strip()
        if not token:
            raise HTTPException(401, "No signed-in person was forwarded to the app.")
        who = identity(token)
        said = (request.headers.get("x-forwarded-email") or "").strip().lower()
        if said and said not in who["names"]:
            raise HTTPException(401, "The forwarded name is not the person this sign-in belongs to.")
        mine = set(who["names"]) | {g.lower() for g in who["groups"]}
        roles = [r for r in ROLES if mine & {str(x).strip().lower() for x in (cfg.get(f"roles.{r}s") or cfg.get(f"roles.{r}") or [])}]
        if "admins" in {g.lower() for g in who["groups"]} and "admin" not in roles:      # workspace admins are always admins
            roles.append("admin")
        user = {"email": who["email"], "name": who["email"].split("@")[0], "roles": roles, "token": token, "sim": False}
    user["person_hash"] = privacy.hash_person(user["email"], cfg)
    user["floor"] = int(cfg.nonzero("privacy.min_group_size"))
    if request.method in SAFE:          # one privacy gate for the whole request (core/privacy.py gate_for)
        user["gate"] = {}
    request.state.user = user
    RATES.take(user["email"], request.method)
    return user


def need(user: dict, *roles: str) -> None:
    if not set(roles) & set(user["roles"]):
        raise HTTPException(403, f"This needs the role: {' or '.join(roles)}.")
