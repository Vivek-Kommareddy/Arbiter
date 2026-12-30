"""Who is calling, and what they may do.

In a Databricks App the signed-in person arrives in forwarded headers. Locally
(invented data only) a developer header picks the person and role, so every
surface can be previewed.
"""
from __future__ import annotations

import json
import time
import urllib.request

from fastapi import HTTPException, Request

from core import privacy

ROLES = ("admin", "approver", "reviewer", "governance")
_groups_cache: dict[str, tuple[float, set]] = {}


def _groups(token: str) -> set:
    """Group names of the signed-in person, from the workspace they are signed in to."""
    hit = _groups_cache.get(token)
    if hit and hit[0] > time.time():
        return hit[1]
    groups: set = set()
    try:
        from databricks.sdk.core import Config as SdkConfig  # type: ignore
        req = urllib.request.Request(SdkConfig().host.rstrip("/") + "/api/2.0/preview/scim/v2/Me", headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            groups = {g.get("display") for g in json.loads(resp.read()).get("groups", [])}
    except Exception:
        pass
    _groups_cache[token] = (time.time() + 300, groups)
    return groups


def current_user(request: Request) -> dict:
    cfg = request.app.state.cfg()
    if cfg.sim:
        email = request.headers.get("x-arbiter-dev-user") or "finance.01@example.invalid"
        asked = request.headers.get("x-arbiter-dev-role") or "admin"
        roles = list(ROLES) if asked == "admin" else [asked] if asked in ROLES else []
        return {"email": email, "name": email.split("@")[0], "roles": roles, "token": None, "sim": True,
                "person_hash": privacy.hash_person(email, cfg)}
    email = request.headers.get("x-forwarded-email") or request.headers.get("x-forwarded-preferred-username")
    if not email:
        raise HTTPException(401, "No signed-in person was forwarded to the app.")
    token = request.headers.get("x-forwarded-access-token")
    groups = _groups(token) if token else set()
    mine = {email.lower()} | {str(g).lower() for g in groups if g}
    roles = [r for r in ROLES if mine & {str(x).lower() for x in (cfg.get(f"roles.{r}s") or cfg.get(f"roles.{r}") or [])}]
    if "admins" in mine and "admin" not in roles:      # workspace admins are always admins
        roles.append("admin")
    return {"email": email, "name": request.headers.get("x-forwarded-preferred-username") or email, "roles": roles, "token": token,
            "sim": False, "person_hash": privacy.hash_person(email, cfg)}


def need(user: dict, *roles: str) -> None:
    if not set(roles) & set(user["roles"]):
        raise HTTPException(403, f"This needs the role: {' or '.join(roles)}.")
