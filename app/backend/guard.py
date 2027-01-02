"""What every request and every answer passes, whichever file the route is in.

On the way in: the request comes from this app's own pages, is not too large, and is JSON when it changes something.
On the way out: security headers, a summary entry in the log for every refusal, and the privacy gate
(`core.privacy.Gate`) over every JSON answer given to a person on staff. A route added later is covered without doing anything.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from anyio import to_thread
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints



class Body(BaseModel):
    """A request body. Yes and no are `true` and `false`, a number is a number, and a field nobody knows is refused:
    the text "false" can never be read as yes, and a misspelt switch never passes silently. Refused with 422."""
    model_config = ConfigDict(extra="forbid", strict=True)


Name = Annotated[str, StringConstraints(max_length=200)]
Text = Annotated[str, StringConstraints(max_length=4000)]
BODY_MAX = 64 * 1024
SAFE = ("GET", "HEAD", "OPTIONS")
OWN_DATA = ("/api/me", "/api/my-feedback", "/api/livez", "/api/meta")       # a person's own data, or none
# Requests one person may make in a minute, and how many at once. A page makes fewer than ten.
RATE = {"read": (600, 240), "change": (120, 60)}


def _policy(dist: Path) -> str:
    """The content policy. The page has one small inline script (the theme, before first paint): it is allowed by its digest."""
    page = dist / "index.html"
    scripts = re.findall(r"<script>(.*?)</script>", page.read_text(), re.S) if page.exists() else []
    own = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in scripts)
    return (f"default-src 'self'; script-src 'self' {own}".rstrip() + "; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class Rate:
    """A token bucket per person and kind of request. Held in this process: it slows a script down, it is not a wall."""

    def __init__(self):
        self.buckets: dict[tuple, tuple[float, float]] = {}
        self.lock = threading.Lock()

    def take(self, who: str, method: str) -> None:
        kind = "read" if method in SAFE else "change"
        per_minute, burst = RATE[kind]
        now = time.monotonic()
        with self.lock:
            if len(self.buckets) > 10000:
                self.buckets = {k: v for k, v in self.buckets.items() if now - v[1] < 60}
            left, at = self.buckets.get((who, kind), (float(burst), now))
            left = min(float(burst), left + (now - at) * per_minute / 60)
            self.buckets[(who, kind)] = (left - 1 if left >= 1 else left, now)
        if left < 1:
            raise HTTPException(429, "Too many requests. Wait a minute and try again.", headers={"Retry-After": "10"})


RATES = Rate()


def _foreign(headers: dict[str, str]) -> bool:
    """Whether a browser says this request was started by another site. A caller that is not a browser sends neither header."""
    site, origin = headers.get("sec-fetch-site"), headers.get("origin")
    if site is not None:
        return site not in ("same-origin", "none")
    if origin is None:
        return False
    here = {h.strip().lower() for h in (headers.get("x-forwarded-host"), headers.get("host")) if h}
    return urlsplit(origin).netloc.lower() not in here


class Guard:
    def __init__(self, app, store, floor, dist: Path):
        self.app, self.store, self.floor, self.policy = app, store, floor, _policy(dist)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, method = scope["path"], scope["method"]
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        api = path.startswith("/api/")
        scope.setdefault("state", {})
        held: dict = {"start": None, "body": [], "json": False}

        async def reply(status: int, detail: str):
            body = json.dumps({"detail": detail}).encode()
            await out({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            await out({"type": "http.response.body", "body": body})

        async def out(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": self._headers(message["headers"], api)}
                if api and message["status"] in (401, 403, 429):
                    await to_thread.run_sync(self._refusal, scope, method, message["status"])
            await send(message)

        async def answer(message):
            user = scope["state"].get("user")
            if message["type"] == "http.response.start":
                kind = dict((k.lower(), v) for k, v in message["headers"]).get(b"content-type", b"")
                held["json"] = api and path not in OWN_DATA and message["status"] < 300 and kind.startswith(b"application/json") and bool(user and user["roles"])
                if held["json"]:
                    held["start"] = message
                    return
                return await out(message)
            if not held["json"]:
                return await out(message)
            held["body"].append(message.get("body", b""))
            if message.get("more_body"):
                return
            try:
                body = await to_thread.run_sync(self._gate, b"".join(held["body"]), user)
            except Exception:       # fails closed: an answer the gate could not read is not given
                import logging
                logging.getLogger("arbiter").exception("the privacy gate failed on %s", path)
                return await reply(500, "This answer could not be checked for privacy, so it is not shown.")
            start = held["start"]
            kept = [(k, v) for k, v in start["headers"] if k.lower() != b"content-length"]
            await out({**start, "headers": kept + [(b"content-length", str(len(body)).encode())]})
            await out({"type": "http.response.body", "body": body})

        if api and method not in SAFE:
            if _foreign(headers):
                return await reply(403, "This request was started by another site.")
            size = headers.get("content-length", "0")
            if not size.isdigit() or int(size) > BODY_MAX:
                return await reply(413, f"The request is larger than {BODY_MAX // 1024} KB.")
            chunks, total, more = [], 0, True
            while more:                 # counted as it arrives: a stated length can be missing or wrong
                m = await receive()
                if m["type"] == "http.disconnect":
                    return
                chunks.append(m.get("body", b""))
                total, more = total + len(chunks[-1]), m.get("more_body", False)
                if total > BODY_MAX:
                    return await reply(413, f"The request is larger than {BODY_MAX // 1024} KB.")
            if total and not headers.get("content-type", "").split(";")[0].strip().lower() == "application/json":
                return await reply(415, "Send the request body as application/json.")
            given = {"type": "http.request", "body": b"".join(chunks), "more_body": False}
            first = [given]

            async def again():
                return first.pop() if first else await receive()
            return await self.app(scope, again, answer)
        return await self.app(scope, receive, answer)

    def _headers(self, headers, api: bool) -> list:
        mine = {b"x-content-type-options": b"nosniff", b"referrer-policy": b"same-origin", b"x-frame-options": b"DENY", b"content-security-policy": self.policy.encode(),
                b"cross-origin-opener-policy": b"same-origin", b"cross-origin-resource-policy": b"same-origin", b"permissions-policy": b"camera=(), microphone=(), geolocation=()"}
        if api:
            mine[b"cache-control"] = b"no-store"
        return [(k, v) for k, v in headers if k.lower() not in mine] + list(mine.items())

    def _gate(self, body: bytes, user: dict) -> bytes:
        from core import privacy
        return json.dumps(privacy.gate_for(self.store(), user, self.floor()).apply(json.loads(body)), ensure_ascii=False, separators=(",", ":")).encode()

    def _refusal(self, scope, method: str, status: int) -> None:
        from core import log
        user, route = scope["state"].get("user"), scope.get("route")
        try:
            log.refused(self.store(), (user or {}).get("email") or "not signed in", f"{method} {getattr(route, 'path', None) or 'before a route'}", status)
        except Exception:
            import logging
            logging.getLogger("arbiter").exception("a refusal could not be logged")
