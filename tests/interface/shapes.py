"""The shape of every answer the interface reads, learned from what the app really sends: app/frontend/src/shapes.json.

    ARBITER_MODE=sim PYTHONPATH=.:tests python -m interface.shapes [a seeded demo file]

writes it anew. The client holds each answer against it (src/shapes.ts), so a page can say which part it could not read and keep the
rest. test_shapes.py fails when the app begins to send something else.

Notation: "s" text, "n" number, "b" yes or no, "x" anything. Any of these may be null. [T] a list, [T, null] one that may be null.
{"k": T} an object, "k?" a key that may be missing, "": null one that may be null, {"*": T} a map whose keys are data.
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "app/frontend/src/shapes.json"
ROLES = ("admin", "approver", "reviewer", "governance", "none")

# Objects whose keys are data: the codes, names and days that happen to be there.
MAPS = ("/board.cases", ".kinds", ".posterior", ".by_case", ".priors[].counts", ".verdict_totals", "/recalls.counts", ".pulse.checks", ".per_verdict", ".endpoints", ".windows", ".agents", *(f".labels.{k}" for k in (
    "action", "case_state", "cause", "claim", "feedback", "fix_state", "fix_type", "gap_part", "proof", "proposal", "recall_reason", "recall_state", "run_kind", "sent_back", "sql_outcome", "sql_part", "still_wrong", "verdict", "watch")))
# Parts that carry something of another form for every kind of row: only that there is an object is checked.
ANY = (".detail", ".mapping", ".findings[].value", ".payload", ".patch", ".undo", ".outcomes", ".loadtest", ".verdicts[].support", ".benchmark", ".value.*", ".restricted", ".labels.*")
# What a value is that no answer happened to hold.
NAMES = {"s": ("_at", "_by", "_on", "_until", "_from", "_for", "_run", "_hours_ago", ".owner", ".assignee", ".decision", ".asset", ".metric", ".since", ".until", ".last", ".alert", ".reason", ".reply_to", "_note"), "n": (".rate", ".confidence", ".hidden_small_groups"), "b": (".cleared", ".suspended", ".helped")}


class Node:
    def __init__(self):
        self.null, self.kinds, self.item, self.keys, self.times, self.n = False, set(), None, {}, Counter(), 0

    def see(self, v) -> "Node":
        if v is None:
            self.null = True
        elif isinstance(v, bool):
            self.kinds.add("b")
        elif isinstance(v, (int, float)):
            self.kinds.add("n")
        elif isinstance(v, str):
            self.kinds.add("s")
        elif isinstance(v, list):
            self.kinds.add("l")
            self.item = self.item or Node()
            for x in v:
                self.item.see(x)
        else:
            self.kinds.add("o")
            self.n += 1
            for k, x in v.items():
                self.keys.setdefault(k, Node()).see(x)
                self.times[k] += 1
        return self

    def merge(self, o: "Node") -> "Node":
        self.null |= o.null
        self.kinds |= o.kinds
        if o.item:
            self.item = self.item.merge(o.item) if self.item else o.item
        for k, x in o.keys.items():
            self.keys[k] = self.keys[k].merge(x) if k in self.keys else x
        return self

    def shape(self, at: str):
        if not self.kinds:                  # nothing but null was seen: the name says what it is when it is there
            return next((kind for kind, names in NAMES.items() if at.endswith(names)), "x")
        if len(self.kinds) != 1:
            return "x"
        kind = next(iter(self.kinds))
        if kind in "sbn":
            return kind
        if kind == "l":
            one = self.item.shape(at + "[]") if self.item and (self.item.kinds or self.item.null) else "x"
            return [one, None] if self.null else [one]
        if at.endswith(ANY):
            out = {}
        elif at.endswith(MAPS):
            every = Node()
            for x in self.keys.values():
                every.merge(x)
            out = {"*": every.shape(at + ".*")} if self.keys else {}
        else:
            out = {k + "?" * (self.times[k] < self.n): x.shape(f"{at}.{k}") for k, x in sorted(self.keys.items())}
        return {**out, "": None} if self.null else out


def fits(shape, v, at: str = "") -> list[str]:
    """Where `v` is not what the shape says: the same rules as src/shapes.ts."""
    if shape == "x":
        return []
    if isinstance(shape, str):
        ok = {"s": isinstance(v, str), "n": isinstance(v, (int, float)) and not isinstance(v, bool), "b": isinstance(v, bool)}[shape]
        return [] if ok or v is None else [f"{at}: {type(v).__name__}, expected {shape}"]
    if v is None:
        may = len(shape) == 2 if isinstance(shape, list) else "" in shape
        return [] if may else [f"{at}: null"]
    if isinstance(shape, list):
        return [e for i, x in enumerate(v) for e in fits(shape[0], x, f"{at}[]")] if isinstance(v, list) else [f"{at}: {type(v).__name__}, expected a list"]
    if not isinstance(v, dict):
        return [f"{at}: {type(v).__name__}, expected an object"]
    if "*" in shape:
        return [e for k, x in v.items() for e in fits(shape["*"], x, f"{at}.*")]
    out = []
    for k, t in shape.items():
        if k:
            name = k.removesuffix("?")
            out += fits(t, v[name], f"{at}.{name}") if name in v else [] if k.endswith("?") else [f"{at}.{name}: missing"]
    return out


def answers(ask, store):
    """(route, answer) for every address the interface reads, as each role. `ask(path, role)` gives (status, body)."""
    cases = list(dict.fromkeys(c["case_id"] for st in ("open", "investigate", "review", "act", "prove", "close", "learn") for c in store.select("cases", {"state": st}, limit=3)))
    plain = ("/me", "/meta", "/overview", "/cases", "/cases?state=open", "/my-feedback", "/ledger", "/regions", "/recalls", "/beliefs", "/inbox", "/ops", "/ops/records", "/changes", "/changes?state=waiting", "/approval-modes",
             "/admin/sources", "/admin/features", "/admin/gate", "/admin/privacy", "/board", "/friday", "/learning", "/health", "/quality", "/desk/items", "/desk/items?list=resolved", "/desk/items?list=team", "/delegations", "/second-looks", "/governance/metrics",
             "/incidents", "/audit", "/search?q=rate", "/search?q=case_", "/known-issues/lookup?q=rate")
    for role in ROLES:
        for path in plain:
            yield path.split("?")[0], path, role
        for c in cases:
            yield "/cases/:id", f"/cases/{c}", role
            yield "/cases/:id/investigation", f"/cases/{c}/investigation", role
        for st in ("awaiting_approval", "approved", "proved", "handed_off", "rejected", "verified", "failed"):
            for f in store.select("fixes", {"state": st}, columns=["fix_id"], limit=4):
                yield "/desk/items/:id", f"/desk/items/{f['fix_id']}", role
        for i in (ask("/incidents", "admin")[1] or {}).get("incidents") or []:
            yield "/incidents/:id", f"/incidents/{i['id']}", role


def asked(store):
    """A way to ask the app about one store, and the app put back as it was afterwards."""
    from control.people import A1, Api
    from app.backend import guard
    api = Api(store)

    def ask(path, role):
        guard.RATES.buckets.clear()
        r = api("GET", path, role, A1 if role == "admin" else f"{role}.shape@example.invalid")
        return r.status_code, r.json() if r.status_code == 200 else None
    return ask, api.close


def learn(stores) -> dict:
    seen: dict[str, Node] = {}
    for s in stores:
        ask, done = asked(s)
        try:
            for route, path, role in answers(ask, s):
                status, body = ask(path, role)
                if status == 200:
                    seen.setdefault(route, Node()).see(body)
        finally:
            done()
    return {r: n.shape(r) for r, n in sorted(seen.items())}


def worlds():
    import conftest
    from product import stores as made
    w = made.confirmed(conftest.World(investigate=True))
    yield made.empty()
    yield w.store


if __name__ == "__main__":
    from core.store import SqliteStore
    os.environ.setdefault("ARBITER_MODE", "sim")
    found = learn([*worlds(), *(SqliteStore(p) for p in sys.argv[1:])])
    FILE.write_text("{\n" + ",\n".join(f"{json.dumps(r)}: {json.dumps(s, separators=(',', ':'))}" for r, s in found.items()) + "\n}\n")
    print(len(found), "addresses,", FILE.stat().st_size, "bytes")
