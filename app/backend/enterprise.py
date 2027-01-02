"""Incidents, the audit trail and search: what an operator, an auditor and anyone in a hurry needs.

Every route here reads. The only things written are entries in the append-only
activity log: who acknowledged or annotated an incident, who carried out a
remedy and why, and who exported the audit trail with which filters. What a
person typed goes to `staff_notes`, redacted; the log gets the note's id.

A remedy never does anything new. It calls the route function that already
exists for that action in `main.py` (or, for the one action without its own
route, the same core function the existing routes call), so the role check,
the stop switch, the outbound switch and the workspace restrictions on jobs
are exactly the ones that already guard that action.

`main.py` imports this module, so its globals (the store, the configuration)
are reached through `_main()` at call time, never at import time.
"""
from __future__ import annotations

import csv
import io
import json
import re
import time
from collections import Counter

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse

from app.backend import agents_view, views
from app.backend.auth import current_user, need
from app.backend.guard import Body, Name, Text
from app.backend.labels import LABELS
from board.schema import TABLES
from core import approvals, incidents, privacy, util
from core.log import activity

router = APIRouter(prefix="/api")

AUDITORS = ("governance", "admin")          # who may read and export the audit trail
EXPORT_MAX = 50_000                         # rows one export may carry; more than this is cut, and the response says so
EXPORT_CHUNK = 1000
FACET_SAMPLE = 5000                         # the filter lists are built from this many of the newest entries
WITHHELD = "[withheld]"
# The activity log is written with ids, counts, closed-list values and reasons typed by staff. No writer puts a raw
# question, an answer, SQL or a draft in it. This list is a second line: if a later writer ever does, the audit
# screen and the export still do not show it. Credentials are never logged either; the same applies.
MASKED_KEYS = {"question", "answer", "sql", "draft", "raw", "raw_question", "raw_answer", "narrative", "prompt", "output", "text"}
SECRET_KEYS = {"access_token", "authorization", "password", "secret", "api_key"}
LOG_COLUMNS = ["activity_id", "time", "actor", "action", "subject", "detail", "cost"]


def _main():
    from app.backend import main
    return main


class Ack(Body):
    owner: Name | None = None
    note: Text = ""


class Note(Body):
    note: Text


class Remedy(Body):
    reason: Text = ""
    target: Name | None = None       # one work item, fix or agent; left out, the remedy applies to everything it lists


# ---- incidents --------------------------------------------------------------------------------------------------------
def _incident(main, incident_id: str, user: dict | None = None) -> dict:
    found = incidents.get(main.STORE if user is None else main._seen(user), main.cfg(), incident_id)
    if found is None:
        raise HTTPException(404, "No such incident. It may be older than the window incidents are kept for.")
    return found


@router.get("/incidents")
def incident_list(status: str | None = None, severity: str | None = None, page: int = 1, page_size: int = 25, days: int = incidents.LOOKBACK_DAYS,
                  user=Depends(current_user)):
    """Incidents derived from the board: what still holds first, worst first."""
    main = _main()
    need(user, *main.STAFF)
    out = incidents.listing(main._seen(user), main.cfg(), status, severity, page, page_size, days)
    out["can"] = {"acknowledge": "admin" in user["roles"], "roles": user["roles"]}
    return out


@router.get("/incidents/{incident_id}")
def incident_detail(incident_id: str, user=Depends(current_user)):
    main = _main()
    need(user, *main.STAFF)
    out = _incident(main, incident_id, user)
    for r in out["remedies"]:
        r["allowed"] = bool(set(r["roles"]) & set(user["roles"]))
    out["can"] = {"acknowledge": "admin" in user["roles"], "roles": user["roles"]}
    return out


@router.post("/incidents/{incident_id}/ack")
def incident_ack(incident_id: str, body: Ack, user=Depends(current_user)):
    """An admin takes the incident, or hands it to a named owner."""
    main = _main()
    need(user, "admin")
    try:
        incidents.acknowledge(main.STORE, _incident(main, incident_id, user), user["email"], body.owner, privacy.staff_text(main.STORE, incident_id, user["email"], body.note))
    except incidents.IncidentError as exc:
        raise HTTPException(409, str(exc))
    return incident_detail(incident_id, user)


@router.post("/incidents/{incident_id}/note")
def incident_note(incident_id: str, body: Note, user=Depends(current_user)):
    main = _main()
    need(user, "admin")
    privacy.reason_given(body.note, 3)
    try:
        incidents.add_note(main.STORE, _incident(main, incident_id, user), user["email"], privacy.staff_text(main.STORE, incident_id, user["email"], body.note))
    except incidents.IncidentError as exc:
        raise HTTPException(400, str(exc))
    return incident_detail(incident_id, user)


def _carry_out(main, user: dict, name: str, target: str | None, reason: str):
    """One remedy on one target, through the function that already exists for it."""
    if name == "retry_work":
        return main.retry_work(target, user)
    if name == "retry_handoff":
        fix = main.retry_handoff(target, user, reason)
        return {"state": fix["state"]}
    if name == "reinstate_agent":
        main.friday_agent(target, "reinstate", main.Reason(reason=reason), user)
        return {"state": "active"}
    if name == "release_stop":
        return main.stop(main.Stop(on=False, reason=reason), Response(), user)      # asks for a second admin, as the switch itself does
    if name in ("run_pulse", "run_intake", "run_workers"):
        ran = main.run_one({"run_pulse": "pulse", "run_intake": "intake", "run_workers": "investigate"}[name], user)
        return {"job": ran["job"]}
    if name == "rerun_evaluation":
        ran = main.quality_run(user)
        return {"passed": ran["passed"], "reasons": ran["reasons"]}
    if name == "alerts_seen":
        return main.alerts_seen(user)
    if name == "release_held":
        # The one action with no route of its own: the stop switch and feature routes call this same function.
        # It sends nothing while outbound is off or the stop switch or safe mode is on.
        need(user, "admin")
        return {"sent": approvals.release_held(main.STORE, main.BASE, main.platform())}
    raise HTTPException(404, "No such remedy.")


@router.post("/incidents/{incident_id}/remedy/{name}")
def incident_remedy(incident_id: str, name: str, body: Remedy, user=Depends(current_user)):
    """Carry out one of the remedies this incident offers. Logged with who, what, on what and why."""
    main = _main()
    need(user, *main.STAFF)
    incident = _incident(main, incident_id, user)
    remedy = next((r for r in incident["remedies"] if r["name"] == name), None)
    if remedy is None:
        raise HTTPException(404, "This incident does not offer that remedy.")
    need(user, *remedy["roles"])
    if not remedy["available"]:
        raise HTTPException(409, f"Nothing to do: {remedy['why_not'] or 'the condition no longer holds'}.")
    reason = body.reason.strip()
    if remedy["needs_reason"]:
        privacy.reason_given(reason)
    offered = [t["id"] for t in remedy["targets"]]
    if remedy["target_kind"]:
        if body.target is not None and body.target not in offered:
            raise HTTPException(400, "That item is not part of this incident.")
        targets = [body.target] if body.target is not None else offered[:50]
        if not targets:
            raise HTTPException(409, "Nothing to do: this incident lists nothing to act on.")
    else:
        targets = [None]
    done, failed, status = [], [], 409
    for t in targets:
        try:
            done.append({"target": t, "result": _carry_out(main, user, name, t, reason)})
        except HTTPException as exc:
            if exc.status_code == 403:
                raise
            failed.append({"target": t, "error": str(exc.detail)})
            status = exc.status_code
        except ValueError as exc:       # the core functions refuse with a ValueError and a plain sentence
            failed.append({"target": t, "error": str(exc)})
            status = 400
    incidents.record_remedy(main.STORE, incident, user["email"], remedy, [t for t in targets if t], privacy.staff_text(main.STORE, incident_id, user["email"], reason), {"done": len(done), "failed": failed})
    if failed and not done:
        raise HTTPException(status, failed[0]["error"])
    after = incidents.get(main.STORE, main.cfg(), incident_id)
    return {"ok": True, "remedy": name, "done": done, "failed": failed, "status": after["status"] if after else "resolved"}


# ---- the audit trail ---------------------------------------------------------------------------------------------------
def mask(value, _hits: list | None = None):
    """A copy of a log entry's detail with anything that could be restricted text or a credential withheld."""
    hits = _hits if _hits is not None else []
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            # Free text under one of these names is withheld. A short single word is kept: the source mapping
            # logs column names under `question` and `answer`, and those are names, not anyone's words.
            if str(k).lower() in MASKED_KEYS and isinstance(v, str) and (len(v) > 64 or len(v.split()) > 1):
                out[k] = WITHHELD
                hits.append(k)
            elif str(k).lower() in SECRET_KEYS and v not in (None, "", [], {}):
                out[k] = WITHHELD
                hits.append(k)
            else:
                out[k] = mask(v, hits)
        return out
    if isinstance(value, list):
        return [mask(v, hits) for v in value]
    return value


def _when(value: str | None, name: str, end: bool = False) -> str | None:
    """A day or a moment from the query string, as the store compares times. A bare day as `until` includes that day."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        at = util.parse_ts(value)
    except (ValueError, TypeError):
        raise HTTPException(400, f"{name} is not a date or a time: use 2026-01-31 or 2026-01-31T14:00:00Z.")
    if end and len(value) <= 10:
        from datetime import timedelta
        at += timedelta(days=1) - timedelta(milliseconds=1)
    return util.iso(at)


def _filters(actor, action, subject, since, until, q) -> dict:
    return {"actor": (actor or "").strip(), "action": (action or "").strip(), "subject": (subject or "").strip(),
            "since": _when(since, "since"), "until": _when(until, "until", end=True), "q": (q or "").strip()}


def _said(store, user: dict, f: dict) -> dict:
    """The filters of an export as the log keeps them. Nobody can take a line out of the log again, so what was typed goes where
    everything goes that staff type: redacted, into `staff_notes`. Dates and the actions there are stay readable."""
    known = f["action"] in LABELS["action"] or any(a.startswith(f["action"]) for a in LABELS["action"])
    return {k: v if k in ("since", "until") or (k == "action" and known) else privacy.staff_text(store, "audit", user["email"], v) for k, v in f.items() if v}


# Entries that name a case in their detail and something else as their subject.
NAMING = ("precedent.", "approval.", "incident.", "recall.", "memory.", "duties.", "change.")


def _hidden(store, user) -> tuple[list[str], list[str]]:
    """What this person may not see entries about (core/privacy.py): the cases whose verdict is withheld and what was made
    for them, and single entries that name one of those. How many entries there are would tell the verdict: what was
    drafted, sent, recalled and watched follows from it."""
    gate = privacy.gate_for(store, user, views.FLOOR)
    cases = sorted(gate.closed_cases())
    if not cases:
        return [], []
    subjects = cases + [x[k] for table, k in (("fixes", "fix_id"), ("recalls", "recall_id")) for x in store.select(table, {"case_id": ("in", cases)}, columns=[k])]
    naming = [r for a in NAMING for r in store.select("activity_log", {"action": ("like", a + "%")}, columns=["activity_id", "action", "subject", "detail"])]
    gate._find(gate._names(naming))
    return subjects, [r["activity_id"] for r in naming if gate.hides(r)]


def _where(store, f: dict, params: list, before: str | None = None, hidden: tuple = ((), ())) -> str:
    """The filters as SQL, built by the store from schema column names and bound parameters only.

    The store's own `where` takes one condition per column; a time range needs two, and free text over the JSON
    detail needs the needle encoded the way the detail was, so the pieces are joined here."""
    like = lambda s: s.replace("%", "")    # noqa: E731  the caller's text is a needle, never a pattern
    pieces = []
    for col, cond in (("actor", ("like", "%" + like(f["actor"]) + "%") if f["actor"] else None),
                      ("action", ("like", like(f["action"]) + "%") if f["action"] else None),
                      ("subject", ("like", "%" + like(f["subject"]) + "%") if f["subject"] else None),
                      ("time", (">=", f["since"]) if f["since"] else None),
                      ("time", ("<=", f["until"]) if f["until"] else None),
                      ("time", ("<=", before) if before else None)):
        if cond is not None:
            pieces.append(store._where("activity_log", {col: cond}, params)[len(" WHERE "):])
    listed = lambda ids: ", ".join(f"'{i}'" for i in sorted(ids) if re.fullmatch(r"[a-z]+_[0-9a-z]+", i)) or "''"      # noqa: E731
    if hidden[0]:
        # An entry found by words this person may not read would tell them the words are there: with free text these are left out altogether.
        kept = "" if f["q"] else " OR action IN (" + ", ".join(f"'{a}'" for a in privacy.KEPT_ENTRIES) + ")"
        pieces.append(f"(subject IS NULL OR subject NOT IN ({listed(hidden[0])}){kept})")
    if hidden[1]:
        pieces.append(f"activity_id NOT IN ({listed(hidden[1])})")
    if f["q"] and hidden[0]:          # nor may a count over every case be found by guessing it
        pieces.append("action NOT IN (" + ", ".join(f"'{a}'" for a in privacy.COUNTED) + ")")
    if f["q"]:
        params.append("%" + json.dumps(like(f["q"]))[1:-1] + "%")
        pieces.append(f"detail LIKE {store._ph(len(params) - 1)}")
    return " WHERE " + " AND ".join(pieces) if pieces else ""


def _read(store, f: dict, limit: int, offset: int, before: str | None = None, hidden: tuple = ((), ())) -> list[dict]:
    params: list = []
    sql = (f"SELECT {', '.join(LOG_COLUMNS)} FROM {store._table('activity_log')}" + _where(store, f, params, before, hidden) +
           f" ORDER BY time DESC, activity_id DESC LIMIT {int(limit)} OFFSET {int(offset)}")
    cols = TABLES["activity_log"]["columns"]
    return [{c: store._dec(cols[c], r.get(c)) for c in LOG_COLUMNS} for r in store._run(sql, params)]


def _count(store, f: dict, before: str | None = None, hidden: tuple = ((), ())) -> int:
    params: list = []
    return int(store._run(f"SELECT COUNT(*) AS n FROM {store._table('activity_log')}" + _where(store, f, params, before, hidden), params)[0]["n"])


def _entry(row: dict) -> dict:
    hits: list = []
    detail = mask(row["detail"] or {}, hits)
    return {"activity_id": row["activity_id"], "time": row["time"], "actor": row["actor"], "action": row["action"], "subject": row["subject"] or "",
            "cost": row["cost"] or 0.0, "detail": detail, "masked": sorted(set(map(str, hits)))}


@router.get("/audit")
def audit(actor: str | None = None, action: str | None = None, subject: str | None = None, since: str | None = None, until: str | None = None,
          q: str | None = None, page: int = 1, page_size: int = 50, user=Depends(current_user)):
    """One page of the activity log, newest first. Filtered in the store, never in the app."""
    main = _main()
    need(user, *AUDITORS)
    f = _filters(actor, action, subject, since, until, q)
    page, page_size = main._page(page, page_size)
    hidden = _hidden(main.STORE, user)
    total = _count(main.STORE, f, None, hidden)
    rows = _read(main.STORE, f, page_size, (page - 1) * page_size, None, hidden)
    sample = main._seen(user).select("activity_log", columns=["actor", "action"], order="time desc", limit=FACET_SAMPLE)
    actions = Counter(r["action"] for r in sample)
    groups = Counter(a.split(".")[0] for a in actions.elements())
    return {"entries": [_entry(r) for r in rows], "total": total, "page": page, "page_size": page_size, "pages": max(1, -(-total // page_size)),
            "filters": f, "export_max": EXPORT_MAX, "some_withheld": bool(hidden[0]),        # the table has more: what became of a small group's case is not listed
            "facets": {"actions": [{"action": a, "n": n} for a, n in sorted(actions.items())], "groups": [{"prefix": g, "n": n} for g, n in sorted(groups.items())],
                       "actors": [{"actor": a, "n": n} for a, n in Counter(r["actor"] for r in sample).most_common(40)], "sample": len(sample)}}


@router.get("/audit/entry/{activity_id}")
def audit_entry(activity_id: str, user=Depends(current_user)):
    main = _main()
    need(user, *AUDITORS)
    row = main._seen(user).get("activity_log", activity_id)
    if row is None:
        raise HTTPException(404, "No such entry, or it is about a case whose verdict is withheld because few people had asked about its subject.")
    return _entry(row)


def _cell(value) -> str:
    """A spreadsheet must never read a logged value as a formula."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@router.get("/audit/export")
def audit_export(format: str = "csv", actor: str | None = None, action: str | None = None, subject: str | None = None, since: str | None = None,
                 until: str | None = None, q: str | None = None, user=Depends(current_user)):
    """The same filters as the screen, as a file. Streamed; at most EXPORT_MAX rows, newest first; logged before a byte leaves."""
    main = _main()
    need(user, *AUDITORS)
    if format not in ("csv", "jsonl"):
        raise HTTPException(400, "format is csv or jsonl")
    store, f = main.STORE, _filters(actor, action, subject, since, until, q)
    hidden = _hidden(store, user)
    matched = _count(store, f, None, hidden)
    rows_out = min(matched, EXPORT_MAX)
    activity(store, user["email"], "audit.exported", "", {"format": format, "filters": _said(store, user, f), "matched": matched,
                                                          "rows": rows_out, "truncated": matched > EXPORT_MAX, "cap": EXPORT_MAX})
    gate = privacy.gate_for(store, user, views.FLOOR)       # as on the screen, except that what staff typed stays in Arbiter: the file has the notes' ids
    before = util.iso()         # entries written after this moment are not in this file, so the pages do not shift under it

    def lines():
        seen, sent, offset = set(), 0, 0
        if format == "csv":
            buf = io.StringIO()
            csv.writer(buf).writerow(LOG_COLUMNS)
            yield buf.getvalue()
        while sent < EXPORT_MAX:
            rows = _read(store, f, min(EXPORT_CHUNK, EXPORT_MAX - sent), offset, before, hidden)
            if not rows:
                break
            offset += len(rows)
            buf = io.StringIO()
            out = csv.writer(buf) if format == "csv" else None
            for r in gate.apply(rows, notes=False):
                if r["activity_id"] in seen:
                    continue
                seen.add(r["activity_id"])
                e = _entry(r)
                if out:
                    out.writerow([e["activity_id"], e["time"], _cell(e["actor"]), _cell(e["action"]), _cell(e["subject"]),
                                  _cell(json.dumps(e["detail"], separators=(",", ":"), default=str, ensure_ascii=False)), e["cost"]])
                else:
                    buf.write(json.dumps({k: e[k] for k in LOG_COLUMNS}, separators=(",", ":"), default=str, ensure_ascii=False) + "\n")
                sent += 1
            yield buf.getvalue()

    stamp = util.now().strftime("%Y%m%dT%H%M%SZ")
    return StreamingResponse(lines(), media_type="text/csv; charset=utf-8" if format == "csv" else "application/x-ndjson",
                             headers={"Content-Disposition": f'attachment; filename="arbiter-audit-{stamp}.{format}"', "X-Arbiter-Export-Matched": str(matched),
                                      "X-Arbiter-Export-Withheld": "true" if hidden[0] else "false", "X-Arbiter-Export-Cap": str(EXPORT_MAX), "X-Arbiter-Export-Truncated": "true" if matched > EXPORT_MAX else "false",
                                      "Cache-Control": "no-store"})


# ---- search -----------------------------------------------------------------------------------------------------------
_incident_cache: dict = {}
INCIDENT_CACHE_SECONDS = 5.0        # the palette asks on every pause in typing; incidents are derived, so reuse them briefly


def _incidents_for_search(main, user: dict) -> list[dict]:
    key = (id(main.STORE), frozenset(user["roles"]))        # who may see what depends on the roles alone
    hit = _incident_cache.get(key)
    if hit and time.time() - hit[0] < INCIDENT_CACHE_SECONDS:
        return hit[1]
    rows = [incidents.brief(i) | {"cause": i["cause"]} for i in incidents.derive(main._seen(user), main.cfg())]
    _incident_cache[key] = (time.time(), rows)
    return rows


@router.get("/search")
def search(q: str = "", limit: int = 6, user=Depends(current_user)):
    """One box over cases, fixes, incidents, agents and audit actions. What comes back depends on who asks:
    someone with no role in Arbiter gets matches in their own feedback and nothing else."""
    main = _main()
    store, text = main.STORE, " ".join((q or "").lower().split())
    limit = max(1, min(20, limit))
    groups: list[dict] = []
    if len(text) < 2:
        return {"q": text, "groups": groups, "total": 0}
    needle = "%" + text.replace("%", "") + "%"
    staff = bool(set(main.STAFF) & set(user["roles"]))

    if not staff:
        mine = views.my_feedback(store, user["person_hash"])["feedback"]
        hits = [m for m in mine if text in (m["question"] or "").lower()][:limit]
        if hits:
            groups.append({"type": "feedback", "label": "My feedback", "items": [
                {"id": m["turn_id"], "title": m["question"], "sub": LABELS["feedback"][m["status"]], "to": "/my-feedback"} for m in hits]})
        return {"q": text, "groups": groups, "total": sum(len(g["items"]) for g in groups)}

    store = main._seen(user)            # a title found by its words, for a case whose verdict is withheld, would tell the verdict
    if text.startswith("case_") or text.startswith("case-"):
        cases = store.select("cases", {"case_id": ("like", text.replace("%", "") + "%")}, order="opened_at desc", limit=limit)
    else:
        cases = store.select("cases", {"search": ("like", "%" + text.replace("%", "").replace("_", " ") + "%"), "planted": False}, order="opened_at desc", limit=limit)
        have = {c["case_id"] for c in cases}
        if len(cases) < limit:
            cases += [c for c in store.select("cases", {"pattern_key": ("like", needle), "planted": False}, order="opened_at desc", limit=limit)
                      if c["case_id"] not in have][:limit - len(cases)]
    if cases:
        groups.append({"type": "case", "label": "Cases", "items": [
            {"id": c["case_id"], "title": c["question"], "sub": " · ".join(x for x in (c["case_id"], LABELS["case_state"].get(c["state"], c["state"]), LABELS["verdict"].get(c["cause"]), c["domain"]) if x),
             "to": f"/cases/{c['case_id']}"} for c in views.case_rows(store, cases)]})

    fixes = store.select("fixes", {"fix_id" if text.startswith("fix") else "title": ("like", (text.replace("%", "") + "%") if text.startswith("fix") else needle)},
                         columns=["fix_id", "case_id", "title", "type", "state"], order="created_at desc", limit=limit)
    if fixes:
        groups.append({"type": "fix", "label": "Fixes", "items": [
            {"id": x["fix_id"], "title": x["title"] or x["fix_id"], "sub": " · ".join([x["fix_id"], LABELS["fix_type"].get(x["type"], x["type"] or ""), LABELS["fix_state"].get(x["state"], x["state"] or "")]),
             "to": f"/desk/{x['fix_id']}"} for x in fixes]})

    found = [i for i in _incidents_for_search(main, user) if text in f"{i['id']} {i['title']} {i['kind'].replace('_', ' ')} {i['severity']} {i['status']} {i['cause']}".lower()][:limit]
    if found:
        groups.append({"type": "incident", "label": "Incidents", "items": [
            {"id": i["id"], "title": i["title"], "sub": f"{i['severity']} · {i['status']} · {i['id']}", "to": f"/incidents/{i['id']}"} for i in found]})

    health = {r["agent"]: r for r in store.select("agent_health", columns=["agent", "state", "strikes"])}
    agents = [a for a in agents_view.AGENT_ORDER if text in a or text in "agent"][:limit]
    if agents:
        groups.append({"type": "agent", "label": "Agents", "items": [
            {"id": a, "title": a.upper() if a == "friday" else a.capitalize(), "sub": "supervisor" if a == "friday" else f"{(health.get(a) or {}).get('state') or 'active'} · {(health.get(a) or {}).get('strikes') or 0} strikes",
             "to": "/friday"} for a in agents]})

    if set(AUDITORS) & set(user["roles"]):
        sample = store.select("activity_log", {"action": ("like", needle)}, columns=["action"], order="time desc", limit=2000)
        actions = Counter(r["action"] for r in sample).most_common(limit)
        if actions:
            groups.append({"type": "audit", "label": "Audit trail", "items": [
                {"id": a, "title": a, "sub": f"{n}{'+' if len(sample) == 2000 else ''} recent entr{'y' if n == 1 else 'ies'}", "to": f"/audit?action={a}"} for a, n in actions]})
    return {"q": text, "groups": groups, "total": sum(len(g["items"]) for g in groups)}
