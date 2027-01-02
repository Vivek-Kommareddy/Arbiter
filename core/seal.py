"""Seals on the activity log: an edit, a deletion, an insertion or a reordering after sealing is found, and located.

A seal covers the next rows of the log in order of time and id. It holds a SHA-256 digest that every one of those rows
went into, the digest of the seal before it, and a signature. The key is in a secret scope that only the seal identity
reads, never the app: whoever can write the tables can therefore change a row or a seal, but cannot make the two agree.

    seal(store, cfg)           job `seal`: adds seals for rows that have settled
    verify_audit(store, cfg)   job `verify_audit`: recomputes every seal and says exactly which rows do not match
    settle(store, ...)         an admin explains what one check found. Signed with a second key, which the app and `verify_audit` hold
    standing(store)            what the last checks found, and whether an admin has written down how it came about

What this does not show, and why (docs/security.md):
  * a change made before a row was sealed: a row is sealed about an hour after it is written;
  * the newest seals removed, or all of them, by somebody who may write the table `seals`: what is left is a whole, shorter
    chain. Only a record outside these tables shows that. Set ARBITER_SEAL_HEADS to a folder that the seal identity alone
    may write, such as a volume: every run leaves the newest head there, and both jobs then refuse a chain that lacks one.
    Without it the result says so (`head_kept_outside`), and an earlier head from a job's output can be given as `expect_head`;
  * that the admin named in an explanation is who pressed the button, to somebody who runs code as the app: the app signs for them.
UNTESTED in a workspace (docs/untested.md U47).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from datetime import timedelta
from difflib import SequenceMatcher

from board.schema import TABLES
from core import util

SETTLED = "audit.settled"     # the log entry an admin leaves: how the differences of one check came about
KEY_ENV = "ARBITER_SEAL_KEY"
EXPLAIN_ENV = "ARBITER_EXPLAIN_KEY"      # the app signs explanations with it, and the seal identity checks them. No other job holds it: they can write the log
HEADS_ENV = "ARBITER_SEAL_HEADS"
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


def _explain_key() -> bytes | None:
    """None in a workspace where it was not set up: then nobody can explain anything, and no explanation counts."""
    from core.config import Config
    value = os.environ.get(EXPLAIN_ENV, "") or ("invented-data-only" if Config.load().sim else "")
    return value.encode() or None


def _sign_word(key: bytes, by: str, d: dict) -> str:
    return hmac.new(key, json.dumps([by, *(d.get(k) for k in ("at", "found", "check_id", "differences", "reason"))], separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


def _through_the_app(key: bytes | None, a: dict) -> bool:
    """Was this explanation written by the app, which lets only an admin do it? Everybody else who may write the log lacks the key."""
    d = a["detail"] or {}
    return key is not None and hmac.compare_digest(_sign_word(key, a["actor"], d), str(d.get("signature") or ""))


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


def _heads() -> list[str] | None:
    """The heads kept outside the tables, one empty file for each, named by it. None when no folder is set."""
    folder = os.environ.get(HEADS_ENV, "").strip()
    if not folder:
        return None
    os.makedirs(folder, exist_ok=True)
    return [n.partition("-")[2] for n in sorted(os.listdir(folder)) if re.fullmatch(r"\d{8}-[0-9a-f]{64}", n)]


def _keep_head(number: int, head: str) -> None:
    kept = _heads()
    if kept is not None and head not in kept:
        with open(os.path.join(os.environ[HEADS_ENV].strip(), f"{number:08d}-{head}"), "x"):
            pass


def _chain(store) -> list[dict]:
    """The seals in the order they were made: each one's place comes after the one before."""
    return sorted(store.select("seals", {"table_name": TABLE}), key=lambda s: (s["last_id"] or "", s["sealed_at"] or "", s["seal_id"]))


def seal(store, cfg, settle_minutes: float = SETTLE_MINUTES, rows_per_seal: int = ROWS_PER_SEAL) -> dict:
    """Seal every settled row that no seal covers yet. Safe to run again. Refuses to add to a chain that is broken:
    a new seal on top would vouch for what somebody changed."""
    key, seals = _key(cfg), _chain(store)
    if seals and not _whole(key, seals[-1]):
        raise RuntimeError("the newest seal does not carry a valid signature: run verify_audit and find out why before sealing again")
    if set(_heads() or []) - {_head(s) for s in seals}:
        raise RuntimeError("a head kept outside the tables is no longer in the chain, so seals were removed: run verify_audit and find out why before sealing again")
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
    if seals or made:
        _keep_head(len(seals) + made, previous)
    return {"sealed_rows": covered, "seals_made": made, "head": previous, "seals": len(seals) + made, "head_kept_outside": _heads() is not None}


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
    happened and the place in the log. The result is kept in `audit_checks`, signed like a seal. Anything found raises the alert
    `audit_chain_broken`, unless an admin has written down how exactly these differences came about (`settled`): a changed
    line stays changed, so without that every later check would report the same, and a new difference would drown in it. A check that
    could not read the log to its end is never explained: what it did not reach is not known."""
    key = _key(cfg)
    try:
        out = _verify(store, key, expect_head)
    except (ValueError, TypeError):         # a change left something no reader can parse: it is named, and the rest is checked once it is dealt with
        broken = _unreadable(store)
        out = {"ok": False, "problems": broken[:200], "problem_count": len(broken), "decisions": {"checked": None, "problems": []}, "found": _digest(broken)}
    out["settled"] = not out["ok"] and "rows_checked" in out and out["found"] == _last_word(store)["found"] and _was_found(store, key, out["found"])
    _keep_check(store, key, out)
    if not out["ok"] and not out["settled"]:
        _say(store, out)
    return out


def _count(out: dict) -> int:
    return out["problem_count"] + len(out["decisions"].get("problems") or [])


def _digest(problems: list[dict]) -> str:
    """One fingerprint of everything a check found: what, where, and how it stands there now. Another difference, one less, or the same
    line changed once more gives another."""
    return hashlib.sha256("\n".join(sorted(f"{p['what']} {p['where']} {p.get('row') or ''} {p.get('now') or ''}" for p in problems)).encode()).hexdigest() if problems else ""


def _now(*rows: dict) -> str:
    """What these rows hold at this moment, as one digest."""
    return hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode()).hexdigest()


def _keep_check(store, key: bytes, out: dict) -> None:
    """One row for each check. That it could not be kept never hides what was found: the job's own result says it."""
    row = {"check_id": util.new_id("chk"), "at": util.iso(), "ok": out["ok"], "differences": _count(out), "found": out["found"], "rows_checked": out.get("rows_checked"), "head": out.get("head")}
    try:
        store.insert("audit_checks", {**row, "signature": _sign_check(key, row)})
    except Exception:
        import logging
        logging.getLogger("arbiter").error("the result of the audit check could not be kept (board/grants.py: the seal identity writes `audit_checks`)")


def _was_found(store, key: bytes, found: str) -> bool:
    """Did an earlier check of this job find exactly this, and so raise the alert? Whoever can write the log could write a settlement
    before the first check looks: without a signed check behind it, it explains nothing."""
    return any(hmac.compare_digest(_sign_check(key, c), str(c["signature"] or "")) for c in store.select("audit_checks", {"found": found, "ok": False}))


def _sign_check(key: bytes, row: dict) -> str:
    return hmac.new(key, json.dumps([row[c] for c in ("check_id", "at", "ok", "differences", "found", "rows_checked", "head")], separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


def _last_word(store) -> dict:
    """The newest settlement an admin wrote: {time, by, found, differences, note, check_id}. Empty values where there is none.
    An entry that the app did not sign is none."""
    key = _explain_key()
    a = next((a for a in store.select(TABLE, {"action": SETTLED}, order="time desc") if _through_the_app(key, a)), None)
    d = (a or {}).get("detail") or {}
    return {"time": (a or {}).get("time"), "by": (a or {}).get("actor"), "found": d.get("found"), "differences": d.get("differences"), "note": d.get("reason"), "check_id": d.get("check_id")}


def standing(store) -> dict:
    """{last, open, earlier, settled}: the newest full check, the newest one whose differences nobody has explained, how many other
    findings came before that one and were not explained either, and the last explanation. That one covers what was found until the
    check it speaks of. A later check that finds the same again changes nothing; any other does."""
    word, checks = _last_word(store), store.select("audit_checks", order="at desc", limit=1)
    upto = (store.get("audit_checks", word["check_id"]) or {}).get("at") if word["check_id"] else None        # a check that ran while it was being written is not covered
    since = upto or word["time"]
    bad = [c for c in store.select("audit_checks", {"ok": False, **({"at": (">=", since)} if since else {})}, order="at desc", limit=100) if c["found"] != word["found"]]
    return {"last": checks[0] if checks else None, "open": bad[0] if bad else None, "earlier": len({c["found"] for c in bad} - {bad[0]["found"]}) if bad else 0, "settled": word if word["time"] else None}


def may_settle(check: dict | None) -> bool:
    """Only a check that read the log to its end can be explained."""
    return bool(check) and check["rows_checked"] is not None


def settle(store, by: str, reason: str, check_id: str) -> dict:
    """An admin writes down how the differences of one check came about, the one they had before them (`check_id`). It puts no line right
    and hides none: the log, which is sealed itself, then says who explained what, and only another difference raises the alert again."""
    from core import privacy
    from core.log import activity
    now = standing(store)
    c, read = now["open"], store.get("audit_checks", check_id) if check_id else None
    if c is None:
        raise ValueError("No check has found a difference that is still unexplained." if now["last"] else "No full check is on record yet. Run the verify_audit job first.")
    if not may_settle(c):
        raise ValueError("The last check could not read the log to its end, so nobody knows what else is in it. Put right the value it names, and run the verify_audit job again.")
    if read is None or read["found"] != c["found"]:
        raise ValueError("Another check has found something else since you opened this page. Read what it found before you explain it.")
    key = _explain_key()
    if key is None:
        raise ValueError(f"An explanation cannot be written down yet: the app has no key to sign it with ({EXPLAIN_ENV}, see docs/setup.md).")
    word = {"at": util.iso(), "check_id": c["check_id"], "found": c["found"], "differences": c["differences"], "reason": privacy.staff_text(store, "audit", by, reason)}
    activity(store, by, SETTLED, "audit", {**word, "signature": _sign_word(key, by, word)})
    if (after := standing(store))["open"] is None:          # else a check ran meanwhile, and its alert is still to be read
        store.update("alerts", {"kind": "audit_chain_broken", "seen": False}, {"seen": True, "seen_by": by})
    return after


def _verify(store, key: bytes, expect_head: str | None) -> dict:
    seals, problems = _chain(store), []
    after, previous, checked = "", FIRST, 0
    log = _rows(store, "")
    held = next(log, None)
    for n, s in enumerate(seals):
        name = {"seal": s["seal_id"], "number": n + 1}
        if not _whole(key, s):
            problems.append({**name, "what": "seal_changed", "where": s["seal_id"], "now": _now(s), "detail": "this seal does not carry a valid signature"})
        if s["previous_root"] != previous:
            problems.append({**name, "what": "seal_missing", "where": s["seal_id"], "now": _now(s), "detail": "the seal before this one is not the one it was made after"})
        rows = []
        while held is not None and _place(held) <= str(s["last_id"] or ""):
            rows.append(held)
            held = next(log, None)
        checked += len(rows)
        hashes, tags = [_row(r) for r in rows], _tags(s)
        if _root(hashes, str(s["previous_root"])) != _head(s) or len(rows) != s["row_count"]:
            found = _differences(rows, [h[:TAG] for h in hashes], tags, after, str(s["last_id"]))
            problems += [{**name, **p} for p in found] or [{**name, "what": "seal_changed", "where": s["seal_id"], "now": _now(s, *rows), "detail": "the digest does not match although every row does"}]
        after, previous = str(s["last_id"] or after), _head(s)
    open_rows = 0
    oldest_open = held["time"] if held else None
    while held is not None:
        open_rows += 1
        held = next(log, None)
    for r in store.select(TABLE, {"time": None}):
        problems.append({"seal": None, "number": None, "what": "row_added", "where": r["activity_id"], "now": _now(r), "detail": "this row has no time: Arbiter never writes one"})
    outside = _heads()
    for head in sorted({expect_head, *(outside or [])} - {None, ""} - {_head(s) for s in seals}):
        problems.append({"seal": None, "number": None, "what": "seals_removed", "where": head, "detail": "a head recorded earlier is no longer in the chain"})
    out = {"ok": not problems, "problems": problems[:200], "problem_count": len(problems), "seals": len(seals), "rows_checked": checked, "not_sealed_yet": open_rows,
           "oldest_not_sealed": oldest_open, "head": previous if seals else None, "since": seals[0]["first_id"].split(" ")[0] if seals and seals[0]["first_id"] else None,
           "decisions": _decisions(store), "head_kept_outside": outside is not None,
           "covers": "Rows written before the first seal were sealed as they stood then. A change made earlier than that cannot be shown."
                     + ("" if outside is not None else f" No head is kept outside the tables ({HEADS_ENV}): that the newest seals were removed cannot be shown either.")}
    wrong, explain = out["decisions"].get("problems") or [], _explain_key()
    if explain is None:
        out["covers"] += f" No explanation counts: the key that shows which ones the app wrote is not set ({EXPLAIN_ENV})."
    for a in store.select(TABLE, {"action": SETTLED}) if explain else []:
        if not _through_the_app(explain, a):
            problems.append({"seal": None, "number": None, "what": "explanation_not_from_the_app", "where": a["activity_id"], "now": _now(a), "detail": "this explanation of a difference was not written through the app"})
    for c in store.select("audit_checks"):
        if not hmac.compare_digest(_sign_check(key, c), str(c["signature"] or "")):
            problems.append({"seal": None, "number": None, "what": "check_changed", "where": c["check_id"], "now": _now(c), "detail": "this record of an earlier check does not carry a valid signature"})
    out |= {"ok": not problems and not wrong, "problems": problems[:200], "problem_count": len(problems), "found": _digest(problems + wrong)}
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
                out.append({"what": "row_changed", "where": _place(rows[c + i]), "row": a + i + 1, "now": _now(rows[c + i]), "detail": "this row is not what was sealed at its place"})
            elif i < gone:
                out.append({"what": "row_missing", "where": f"after {before or 'the start'}, up to {last}", "row": a + i + 1, "detail": f"row {a + i + 1} of this seal is gone"})
            else:
                out.append({"what": "row_added", "where": _place(rows[c + i]), "row": None, "now": _now(rows[c + i]), "detail": "this row was not there when the rows around it were sealed"})
    return out


def _decisions(store) -> dict:
    """The approvals table against the sealed log, both ways: every decision a person or the policy took is in both, about the
    same text and with the same words, and nothing was sent that nobody approved."""
    from core import approvals
    try:
        rows = {a["approval_id"]: a for a in store.select("approvals")}
    except Exception as exc:        # the seal identity needs SELECT on `approvals` for this part (board/grants.py)
        return {"checked": None, "why_not": type(exc).__name__}
    problems, said, void, n, first = [], {}, set(), 0, None
    wrong = lambda what, where, detail, *now: problems.append({"what": what, "where": where, "now": _now(*now), "detail": detail})      # noqa: E731
    who = lambda a: "policy" if a["action"] == "fix.auto_approved" else a["actor"]      # noqa: E731
    for a in store.select(TABLE, {"action": ("in", [approvals.DECIDING, approvals.NOT_DECIDED, *approvals.DECIDED])}, order="time asc"):
        d, token = a["detail"] or {}, (a["detail"] or {}).get("approval_id")
        if not token:
            continue                # written before decisions carried their id
        if a["action"] == approvals.NOT_DECIDED:
            void.add(token)
            continue
        decision = d.get("decision") or approvals.DECIDED.get(a["action"])
        if a["action"] == approvals.DECIDING:
            first = first or a["time"]
            said.setdefault(token, (a, {**d, "decision": decision}))
            continue
        n += 1
        row = rows.get(token) or store.get("approvals", token)          # it may have been written since the table was read
        if row is None:
            wrong("decision_missing", token, f"the approvals table does not agree with log entry {a['activity_id']}", a)
            continue
        # An entry that reconciliation wrote late carries neither digest: then who, what and which fix must agree.
        agrees = (row["fix_id"], row["decision"], row["approver"]) == (a["subject"], decision, who(a)) and (d.get("recorded_late") or row["digest"] == d.get("digest"))
        if not agrees or (d.get("record") and d["record"] != approvals.fingerprint(row)):
            wrong("decision_changed", token, f"the approvals table does not agree with log entry {a['activity_id']}", a, row)
        said.setdefault(token, (a, {**d, "decision": decision}))
    older = 0
    for token, row in rows.items():
        entry = said.get(token)
        if entry is None and row["digest"] is None and (first is None or (row["time"] or "") < first):
            older += 1              # from before decisions were written to the log first
        elif entry is None or token in void or (row["fix_id"], row["decision"], row["approver"]) != (entry[0]["subject"], entry[1]["decision"], who(entry[0])) \
                or (row["digest"] != entry[1].get("digest") and not entry[1].get("recorded_late")):
            wrong("decision_not_logged", token, "this row of the approvals table has no decision in the log that matches it", row, *(entry[:1] if entry else ()))
    for a in store.select(TABLE, {"action": "fix.sent"}, order="time asc"):
        d = a["detail"] or {}
        entry = said.get(d.get("approval_id"))
        if entry is None and (first is None or a["time"] < first):
            continue
        if entry is None or d["approval_id"] in void or (entry[1]["decision"], entry[0]["subject"], entry[1].get("digest")) != ("approved", a["subject"], d.get("digest")):
            wrong("sent_without_approval", a["subject"], f"log entry {a['activity_id']} says it was sent, and no approval of that text is in the log", a)
    return {"checked": n, "older_without_digest": older, "problems": problems}


def _say(store, out: dict) -> None:
    from core import approvals
    n = _count(out)
    try:
        if not store.count("alerts", {"kind": "audit_chain_broken", "seen": False}):
            first = (out["problems"] or out["decisions"]["problems"] or [{"detail": "the log could not be read"}])[0]
            approvals.alert(store, "audit_chain_broken", f"The activity log does not match its seals: {n} difference{'' if n == 1 else 's'}. The first: {first['detail']}. "
                                                         "Run the verify_audit job for the full list, and keep its output.", "audit")
    except Exception:       # the seal identity may not be allowed to write alerts: the job's own result still fails, and its output says why
        import logging
        logging.getLogger("arbiter").error("the audit chain is broken and the alert could not be written")
