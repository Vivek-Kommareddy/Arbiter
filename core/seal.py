"""Seals on the activity log: an edit, a deletion, an insertion or a reordering after sealing is found, and located.

A seal covers the next rows of the log in order of time and id. It holds a SHA-256 digest that every one of those rows
went into, the digest of the seal before it, and a signature. The key is in a secret scope that only the seal identity
reads, never the app: whoever can write the tables can therefore change a row or a seal, but cannot make the two agree.

    seal(store, cfg)           job `seal`: adds seals for rows that have settled
    verify_audit(store, cfg)   job `verify_audit`: recomputes every seal and says exactly which rows do not match

What this does not show, and why (docs/security.md):
  * a change made before a row was sealed: a row is sealed about an hour after it is written;
  * the newest seals removed together with the rows they cover. The head that every run prints is kept in the job's
    output, outside these tables. Give an earlier one as `expect_head` to check that it is still there.
UNTESTED in a workspace (docs/untested.md U47).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import timedelta
from difflib import SequenceMatcher

from board.schema import TABLES
from core import util

KEY_ENV = "ARBITER_SEAL_KEY"
TABLE = "activity_log"
ROWS_PER_SEAL = 200
SETTLE_MINUTES = 60         # a row is written after its time was taken; one that is still on its way is not called an insertion
TAG = 12                    # hex digits kept per row, beside the full digest, to say WHICH row differs. The digest is the proof.
FIRST = "0" * 64
COLUMNS = list(TABLES[TABLE]["columns"])


def _key(cfg) -> bytes:
    value = os.environ.get(KEY_ENV, "")
    if not value:
        if not cfg.sim:
            raise RuntimeError(f"the sealing key is not set ({KEY_ENV}): only the seal identity's job may hold it")
        value = "invented-data-only"
    return value.encode()


def _place(row: dict) -> str:
    """Where a row stands in the log. Times are written to the same length, so this sorts as text."""
    return f"{row['time']} {row['activity_id']}"


def _row(row: dict) -> str:
    return hashlib.sha256(json.dumps([row.get(c) for c in COLUMNS], sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode()).hexdigest()


def _root(rows: list[str], previous: str) -> str:
    h = hashlib.sha256(previous.encode())
    for r in rows:
        h.update(r.encode())
    return h.hexdigest()


def _sign(key: bytes, seal: dict) -> str:
    body = json.dumps([seal[c] for c in ("seal_id", "table_name", "first_id", "last_id", "row_count", "root", "previous_root", "sealed_at")], separators=(",", ":"))
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def _rows(store, after: str, until: str | None = None, page: int = 5000):
    """The log in order from a place on, read in pages by time so that a long log is never read twice."""
    since, seen = after.split(" ")[0] if after else "", set()
    while True:
        got = store.select(TABLE, {"time": (">=", since)} if since else None, order="time asc, activity_id asc", limit=page + len(seen))
        new = [r for r in got if r["activity_id"] not in seen]
        for r in new:
            if r["time"] is not None and _place(r) > after:
                if until is not None and _place(r) > until:
                    return
                yield r
        if len(got) < page + len(seen) or not new:
            return
        since = new[-1]["time"] or since
        seen = {r["activity_id"] for r in got if r["time"] == since} | {r["activity_id"] for r in new if r["time"] == since}


def _chain(store) -> list[dict]:
    """The seals in the order they were made: each one's place comes after the one before."""
    return sorted(store.select("seals", {"table_name": TABLE}), key=lambda s: (s["last_id"] or "", s["sealed_at"] or "", s["seal_id"]))


def seal(store, cfg, settle_minutes: float = SETTLE_MINUTES, rows_per_seal: int = ROWS_PER_SEAL) -> dict:
    """Seal every settled row that no seal covers yet. Safe to run again. Refuses to add to a chain that is broken:
    a new seal on top would vouch for what somebody changed."""
    key, seals = _key(cfg), _chain(store)
    if seals and not _whole(key, seals[-1]):
        raise RuntimeError("the newest seal does not carry a valid signature: run verify_audit and find out why before sealing again")
    after, previous = (seals[-1]["last_id"], _head(seals[-1])) if seals else ("", FIRST)
    until = util.iso(util.now() - timedelta(minutes=settle_minutes)) + " ~"
    made, batch, covered = 0, [], 0

    def close():
        nonlocal previous, made, covered
        hashes = [_row(r) for r in batch]
        row = {"seal_id": util.new_id("seal"), "table_name": TABLE, "first_id": _place(batch[0]), "last_id": _place(batch[-1]), "row_count": len(batch),
               "root": _root(hashes, previous) + "." + "".join(h[:TAG] for h in hashes), "previous_root": previous, "sealed_at": util.iso()}
        store.insert("seals", {**row, "signature": _sign(key, row)})
        previous, made, covered = _head(row), made + 1, covered + len(batch)
    for r in _rows(store, after, until):
        batch.append(r)
        if len(batch) == rows_per_seal:
            close()
            batch = []
    if batch:
        close()
    return {"sealed_rows": covered, "seals_made": made, "head": previous, "seals": len(seals) + made}


def _head(s: dict) -> str:
    return str(s["root"] or "").split(".")[0]


def _tags(s: dict) -> list[str]:
    text = str(s["root"] or "").partition(".")[2]
    return [text[i:i + TAG] for i in range(0, len(text), TAG)]


def _whole(key: bytes, s: dict) -> bool:
    return all(s[c] is not None for c in ("root", "last_id", "previous_root", "sealed_at")) and hmac.compare_digest(_sign(key, s), str(s["signature"] or ""))


def verify_audit(store, cfg, expect_head: str | None = None) -> dict:
    """Recompute every seal from the log as it is now.

    Returns {"ok", "problems", "seals", "rows_checked", "not_sealed_yet", "head", ...}. Each problem names the seal, what
    happened and the place in the log. Anything found raises the alert `audit_chain_broken`."""
    key = _key(cfg)
    try:
        out = _verify(store, key, expect_head)
    except (ValueError, TypeError):         # a change left something no reader can parse: it is named, and the rest is checked once it is dealt with
        broken = _unreadable(store)
        out = {"ok": False, "problems": broken[:200], "problem_count": len(broken), "decisions": {"checked": None, "problems": []}}
    if not out["ok"]:
        _say(store, out)
    return out


def _verify(store, key: bytes, expect_head: str | None) -> dict:
    seals, problems = _chain(store), []
    after, previous, checked = "", FIRST, 0
    log = _rows(store, "")
    held = next(log, None)
    for n, s in enumerate(seals):
        name = {"seal": s["seal_id"], "number": n + 1}
        if not _whole(key, s):
            problems.append({**name, "what": "seal_changed", "where": s["seal_id"], "detail": "this seal does not carry a valid signature"})
        if s["previous_root"] != previous:
            problems.append({**name, "what": "seal_missing", "where": s["seal_id"], "detail": "the seal before this one is not the one it was made after"})
        rows = []
        while held is not None and _place(held) <= str(s["last_id"] or ""):
            rows.append(held)
            held = next(log, None)
        checked += len(rows)
        hashes, tags = [_row(r) for r in rows], _tags(s)
        if _root(hashes, str(s["previous_root"])) != _head(s) or len(rows) != s["row_count"]:
            found = _differences(rows, [h[:TAG] for h in hashes], tags, after, str(s["last_id"]))
            problems += [{**name, **p} for p in found] or [{**name, "what": "seal_changed", "where": s["seal_id"], "detail": "the digest does not match although every row does"}]
        after, previous = str(s["last_id"] or after), _head(s)
    open_rows = 0
    oldest_open = held["time"] if held else None
    while held is not None:
        open_rows += 1
        held = next(log, None)
    for r in store.select(TABLE, {"time": None}, columns=["activity_id"], limit=200):
        problems.append({"seal": None, "number": None, "what": "row_added", "where": r["activity_id"], "detail": "this row has no time: Arbiter never writes one"})
    if expect_head and expect_head not in [_head(s) for s in seals]:
        problems.append({"seal": None, "number": None, "what": "seals_removed", "where": expect_head, "detail": "a head recorded earlier is no longer in the chain"})
    out = {"ok": not problems, "problems": problems[:200], "problem_count": len(problems), "seals": len(seals), "rows_checked": checked, "not_sealed_yet": open_rows,
           "oldest_not_sealed": oldest_open, "head": previous if seals else None, "since": seals[0]["first_id"].split(" ")[0] if seals and seals[0]["first_id"] else None,
           "decisions": _decisions(store),
           "covers": "Rows written before the first seal were sealed as they stood then. A change made earlier than that cannot be shown."}
    wrong = out["decisions"].get("problems") or []
    out["ok"] = out["ok"] and not wrong
    return out


def _unreadable(store) -> list[dict]:
    """The rows whose stored values are not of their column's kind, such as a time that is no time."""
    out = []
    for table, key in ((TABLE, "activity_id"), ("seals", "seal_id")):
        for r in store.select(table, columns=[key]):
            try:
                store.get(table, r[key])
            except (ValueError, TypeError) as exc:
                out.append({"seal": None, "number": None, "what": "unreadable", "where": r[key], "detail": f"a value of this row of {table} cannot be read ({type(exc).__name__})"})
    return out


def _differences(rows: list[dict], have: list[str], want: list[str], after: str, last: str) -> list[dict]:
    """Which rows of one seal differ. The seal keeps a short tag per row in order, so the two lists can be lined up."""
    out = []
    for op, a, b, c, d in SequenceMatcher(None, want, have, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        before = _place(rows[c - 1]) if c else after
        gone, new = b - a, d - c
        for i in range(max(gone, new)):
            if i < gone and i < new:
                out.append({"what": "row_changed", "where": _place(rows[c + i]), "row": a + i + 1, "detail": "this row is not what was sealed at its place"})
            elif i < gone:
                out.append({"what": "row_missing", "where": f"after {before or 'the start'}, up to {last}", "row": a + i + 1, "detail": f"row {a + i + 1} of this seal is gone"})
            else:
                out.append({"what": "row_added", "where": _place(rows[c + i]), "row": None, "detail": "this row was not there when the rows around it were sealed"})
    return out


def _decisions(store) -> dict:
    """The approvals table against the sealed log: every decision a person took is in both, about the same text."""
    try:
        rows = {a["approval_id"]: a for a in store.select("approvals", columns=["approval_id", "fix_id", "decision", "approver", "digest", "mode"])}
    except Exception as exc:        # the seal identity needs SELECT on `approvals` for this part (board/grants.py)
        return {"checked": None, "why_not": type(exc).__name__}
    problems, n = [], 0
    for a in store.select(TABLE, {"action": ("in", ["fix.approved", "fix.rejected", "fix.sent_back"])}, order="time asc"):
        d = a["detail"] or {}
        if not d.get("approval_id"):
            continue                # written before decisions carried their id
        n += 1
        row = rows.get(d["approval_id"])
        if row is None or (row["fix_id"], "fix." + row["decision"], row["approver"], row["digest"]) != (a["subject"], a["action"], a["actor"], d.get("digest")):
            problems.append({"what": "decision_missing" if row is None else "decision_changed", "where": d["approval_id"], "detail": f"the approvals table does not agree with log entry {a['activity_id']}"})
    return {"checked": n, "problems": problems}


def _say(store, out: dict) -> None:
    from core import approvals
    n = out["problem_count"] + len(out["decisions"].get("problems") or [])
    try:
        if not store.count("alerts", {"kind": "audit_chain_broken", "seen": False}):
            first = (out["problems"] or out["decisions"]["problems"] or [{"detail": "the log could not be read"}])[0]
            approvals.alert(store, "audit_chain_broken", f"The activity log does not match its seals: {n} difference{'' if n == 1 else 's'}. The first: {first['detail']}. "
                                                         "Run the verify_audit job for the full list, and keep its output.", "audit")
    except Exception:       # the seal identity may not be allowed to write alerts: the job's own result still fails, and its output says why
        import logging
        logging.getLogger("arbiter").error("the audit chain is broken and the alert could not be written")
