"""Intake: sources → turns, signals, scores, cases.

Reads the attached source tables (never writes to them), redacts before
anything enters the analytics tier, and opens cases. Safe to run repeatedly:
each source has a checkpoint, re-read with an overlap so late rows are not lost.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta

from board.cases import domain_of, open_case
from board.schema import CASE_STATES, TABLES as SCHEMA
from core import privacy, util
from core.config import effective
from core.log import activity, set_setting, setting
from intake.extract import as_list, as_text, mapped
from intake.signals import conversation_signals, satisfaction

ACTOR = "intake"


def _source(cfg, kind):
    s = cfg.get(f"sources.{kind}") or {}
    return (s.get("location") or "").strip(), s.get("mapping") or {}


def _read(store, cfg, kind):
    location, mapping = _source(cfg, kind)
    if not location:
        return [], mapping, None
    time_path = mapping.get("time") or ""
    time_col = time_path if time_path and "." not in time_path else None
    if not time_col and not cfg.sim:
        # Without a top-level time column every run would read the whole source table.
        raise RuntimeError(f"the {kind} table needs a top-level time column mapped (Admin, Sources); a nested one cannot be read incrementally")
    saved = setting(store, f"intake.watermark.{kind}")
    # Rows land late: a trace stamped 10:02 can arrive after one stamped 10:05 was read. Reading strictly after
    # the checkpoint would lose it for good. So each run re-reads a window behind the checkpoint, and everything
    # downstream ignores what it has already taken (turns by id, thumbs by latest value, shares as a set).
    back = float(cfg.setting("intake.lookback_minutes") or 0)
    mark = util.iso(util.parse_ts(saved) - timedelta(minutes=back)) if saved and back else saved
    if not mark:
        # The first run never reads the whole history of a large table: it starts a fixed number of days back.
        # The invented company on the simulator has a month of history; a real first run is kept short on purpose.
        mark = util.ago(days=45.0 if cfg.sim else float(cfg.nonzero("intake.first_run_days")))
    rows = store.read_source(location, time_col, mark)
    out = [mapped(r, mapping) for r in rows]
    if mark and not time_col:      # nested time column: filter here
        out = [r for r in out if r.get("time") and util.iso(r["time"]) > mark]
    newest = max((util.iso(r["time"]) for r in out if r.get("time")), default=None)
    return out, mapping, max(newest, saved) if newest and saved else newest


def run(store, cfg) -> dict:
    cfg = effective(cfg, store)
    stats = dict(turns=0, annotations=0, shares=0, cases_opened=0, cases_joined=0, cases_reopened=0, skipped=None)
    if not cfg.flag("genie_one_tracing"):
        stats["skipped"] = "the Genie One tracing flag is off"
        activity(store, ACTOR, "intake.skipped", "", stats)
        return stats
    if not _source(cfg, "traces")[0]:
        stats["skipped"] = "no trace table is attached (Admin → Sources)"
        activity(store, ACTOR, "intake.skipped", "", stats)
        return stats

    teams = {}
    directory, directory_error = _read_all(store, cfg, "directory")
    if directory_error:
        stats["directory_error"] = directory_error      # every team reads "unknown" this run: say so, do not hide it
    for r in directory:
        if r.get("person"):
            teams[str(r["person"]).strip().lower()] = r.get("team")

    # -- turns -----------------------------------------------------------------
    traces, _, newest_trace = _read(store, cfg, "traces")
    touched: set[str] = set()
    new_turns, redacted = [], []
    ids = list(dict.fromkeys(str(t["trace_id"]) for t in traces if t.get("trace_id")))
    # What an earlier run already finished is read from each table on its own. A run that died half-way left
    # turns without a redacted copy, or without signals; this run completes them instead of skipping them.
    have = {name: {r["turn_id"] for r in store.select(name, {"turn_id": ("in", ids)}, columns=["turn_id"])} if ids else set()
            for name in ("turns", "turns_redacted", "signals")}
    done: set[str] = set()
    questions: dict[str, str] = {}
    for t in traces:
        tid = str(t.get("trace_id") or "")
        if not tid or tid in done:
            continue
        done.add(tid)
        if tid in have["turns"] and tid in have["turns_redacted"]:
            if tid not in have["signals"]:
                touched.add(str(t.get("conversation_id") or tid))
            continue
        person = str(t.get("person") or "").strip().lower()
        question, answer = as_text(t.get("question")) or "", as_text(t.get("answer")) or ""
        assets = [a if isinstance(a, str) else str(a.get("name") or a.get("full_name") or a) for a in as_list(t.get("cited_assets"))]
        tools = [{"name": c.get("name"), "type": c.get("type")} if isinstance(c, dict) else {"name": str(c)} for c in as_list(t.get("tool_calls"))]
        clean_q = privacy.redact(question)
        row = {
            "turn_id": str(t["trace_id"]), "time": util.iso(t["time"]), "conversation_id": str(t.get("conversation_id") or t["trace_id"]),
            "channel": t.get("channel"), "person_hash": privacy.hash_person(person, cfg), "team": teams.get(person) or "unknown",
            "question": question, "answer": answer, "cited_assets": assets, "tools": tools, "agent": t.get("agent"),
            "sql": as_text(t.get("sql")), "status": str(t.get("status") or "ok").lower(), "error": as_text(t.get("error")),
            "duration_ms": int(float(t["duration_ms"])) if t.get("duration_ms") not in (None, "") else None,
            "pattern_key": privacy.key(question), "ingested_at": util.iso()}
        if tid not in have["turns"]:
            new_turns.append(row)
        if tid not in have["turns_redacted"]:
            questions[tid] = question
            redacted.append({k: row[k] for k in ("turn_id", "time", "conversation_id", "channel", "person_hash", "team", "cited_assets", "agent", "status", "duration_ms", "pattern_key")}
                            | {"question": clean_q, "answer": privacy.redact(answer), "domain": domain_of(assets)})
        touched.add(row["conversation_id"])
    if redacted and cfg.flag("redaction_model"):
        from core.platform import get_platform
        platform = get_platform(cfg, store)
        for field in ("question", "answer"):
            checked, seen = privacy.second_pass([r[field] or "" for r in redacted], cfg, store, platform)
            for r, text in zip(redacted, checked):
                r[field] = text if r[field] else r[field]
            stats["redaction_withheld"] = stats.get("redaction_withheld", 0) + seen["withheld"]
            stats["redaction_second_pass_changed"] = stats.get("redaction_second_pass_changed", 0) + seen["changed"]
        raw = {r["turn_id"]: r for r in new_turns}
        for r in redacted:
            asked = questions[r["turn_id"]]
            if r["question"] != privacy.redact(asked):
                # The model removed more, or the text was withheld. The key must not be built from words that
                # were removed: keep the words that were stored, plus one tag for the question as a whole.
                kept = "" if r["question"] == privacy.WITHHELD else util.pattern_key(r["question"])
                r["pattern_key"] = (kept + " zq" + privacy._tag(asked, "REMOVED")).strip()
                if r["turn_id"] in raw:
                    raw[r["turn_id"]]["pattern_key"] = r["pattern_key"]
                else:                   # the raw turn was stored by a run that died before this one: keep the two in step
                    store.update("turns", {"turn_id": r["turn_id"]}, {"pattern_key": r["pattern_key"]})
    store.insert("turns", new_turns)
    store.insert("turns_redacted", redacted)
    stats["turns"] = len(new_turns)

    # -- thumbs: one row per change, the latest wins --------------------------------
    annotations, _, newest_ann = _read(store, cfg, "annotations")
    ups = {str(v).lower() for v in cfg.get("annotation_values.up", [])}
    downs = {str(v).lower() for v in cfg.get("annotation_values.down", [])}
    thumbs: dict[str, tuple[str, str]] = {}
    for a in sorted(annotations, key=lambda r: util.iso(r["time"]) if r.get("time") else ""):
        raw = a.get("value")
        raw = raw.get("value") if isinstance(raw, dict) else raw
        value = "up" if str(raw).lower() in ups else "down" if str(raw).lower() in downs else None
        if value and a.get("trace_id"):
            thumbs[str(a["trace_id"])] = (value, util.iso(a["time"]) if a.get("time") else util.iso())
    stats["annotations"] = len(annotations)
    if thumbs:
        for t in store.select("turns", {"turn_id": ("in", list(thumbs))}, columns=["turn_id", "conversation_id"]):
            touched.add(t["conversation_id"])

    # -- shares, from the audit log -----------------------------------------------
    share_pattern = cfg.get("signals.audit_patterns.share", "share")
    new_shares: dict[str, list[str]] = {}
    newest_audit = None
    if cfg.flag("audit_logs"):
        import re
        audit, _, newest_audit = _read(store, cfg, "audit")
        for e in audit:
            if e.get("conversation_id") and re.search(share_pattern, str(e.get("action") or ""), re.I):
                new_shares.setdefault(str(e["conversation_id"]), []).append(util.iso(e["time"]))
        touched.update(new_shares)
        stats["shares"] = sum(len(v) for v in new_shares.values())
    store.insert_absent("intake_shares", [share_row(conv, at) for conv, times in new_shares.items() for at in sorted(set(times))])

    # -- signals and scores for every conversation touched --------------------------
    opened = []
    signal_rows, score_rows = [], []          # written once at the end: two tables, a handful of statements, any volume
    convs = sorted(touched)
    by_conv: dict[str, list[dict]] = {}
    all_shares: dict[str, list[str]] = {}
    for i in range(0, len(convs), 400):                 # every touched conversation in a few reads, not two reads each
        for t in store.select("turns", {"conversation_id": ("in", convs[i:i + 400])}, order="time asc"):
            by_conv.setdefault(t["conversation_id"], []).append(t)
        for r in store.select("intake_shares", {"turn_id": ("in", convs[i:i + 400])}, order="at asc"):
            all_shares.setdefault(r["turn_id"], []).append(r["at"])
    all_ids = [t["turn_id"] for ts in by_conv.values() for t in ts]
    old: dict[str, dict] = {}
    for i in range(0, len(all_ids), 400):
        old.update({s["turn_id"]: s for s in store.select("signals", {"turn_id": ("in", all_ids[i:i + 400])})})
    fresh_ids = {n["turn_id"] for n in new_turns}
    for conv in convs:
        turns = by_conv.get(conv)
        if not turns:
            continue
        fresh = conversation_signals(turns, all_shares.get(conv, []), cfg)
        for t in turns:
            s = fresh[t["turn_id"]]
            prev = old.get(t["turn_id"]) or {}
            s["thumb"], s["thumb_time"] = prev.get("thumb"), prev.get("thumb_time")
            if t["turn_id"] in thumbs and (not s["thumb_time"] or thumbs[t["turn_id"]][1] >= s["thumb_time"]):
                s["thumb"], s["thumb_time"] = thumbs[t["turn_id"]]
            signal_rows.append({"turn_id": t["turn_id"], **s})
            score = satisfaction(s, t["status"])
            score_rows.append({"turn_id": t["turn_id"], **score, "scored_at": util.iso()})
            newly_down = s["thumb"] == "down" and prev.get("thumb") != "down"
            silent = (s["thumb"] is None and score["satisfaction"] < cfg.threshold("silent_failure_score")
                      and (not prev or t["turn_id"] in fresh_ids))
            if newly_down or silent:
                opened.append((t, "thumbs_down" if newly_down else "silent_failure", s))
    if cfg.flag("clustering"):
        from intake import cluster
        cluster.learn_words(store, [(t["question"], t.get("domain")) for t in redacted if t.get("question")])
    # Cases first, signals second, checkpoint last. "This thumb is new" is judged against the stored signals, so
    # the signals must not be stored until the case exists: a run that dies here is simply done again, and
    # opening a case for a turn that already has one changes nothing.
    for turn, trigger, s in sorted(opened, key=lambda x: x[0]["time"]):
        _, what = open_case(store, turn, trigger, s, cfg=cfg)
        if what in ("opened", "joined", "reopened"):
            stats[f"cases_{what}"] += 1
    store.upsert_many("scores", score_rows)        # scores before signals: a turn counts as done only once its signal is stored
    store.upsert_many("signals", signal_rows)

    for kind, newest in (("traces", newest_trace), ("annotations", newest_ann), ("audit", newest_audit)):
        if newest:
            store.update_setting(f"intake.watermark.{kind}", lambda old: max(old, newest) if old else newest, ACTOR)     # never back, when two runs overlap
    activity(store, ACTOR, "intake.run", "", stats)
    return stats


def share_row(conversation_id: str, at: str) -> dict:
    """One time a conversation was shared. The table's `turn_id` holds the conversation's id: the audit log names no turn."""
    return {"share_id": "shr_" + hashlib.sha256(f"{conversation_id}|{at}".encode()).hexdigest()[:20], "turn_id": conversation_id, "kind": "share", "at": at}


def _read_all(store, cfg, kind):
    location, mapping = _source(cfg, kind)
    if not location:
        return [], None
    try:
        return [mapped(r, mapping) for r in store.read_source(location)], None
    except Exception as exc:
        return [], type(exc).__name__


def retention(store, cfg) -> dict:
    """Time-to-live of the restricted tier. Deleting a conversation does not delete its trace, so Arbiter must. What a legal
    hold covers stays (core/erasure.py)."""
    from core import backup, erasure
    cfg = effective(cfg, store)
    days = cfg.setting("privacy.retention_days")
    cutoff = util.ago(days=days)
    removed, hold = {}, erasure.on_hold(store)
    if hold and hold["all"]:
        removed["copies"] = backup.clear(store, cfg)
        activity(store, ACTOR, "retention.run", "", {"cutoff": cutoff, "removed": removed, "held": "everything"})
        return removed

    privacy.remember_first(store, cfg.setting("privacy.min_group_size"))           # before the questions that say it go

    def drop(table, cond):
        """Remove what is old, less what a hold names."""
        named = {c: set(hold[w]) for c, w in (("turn_id", "turns"), ("case_id", "cases")) if c in SCHEMA[table]["columns"]} if hold else {}
        if any(named.values()):
            key = SCHEMA[table]["key"]
            rows = store.select(table, cond, columns=list(dict.fromkeys([key, *named])))
            cond = {key: ("in", [r[key] for r in rows if not any(r[c] in ids for c, ids in named.items())])}
        removed[table] = store.count(table, cond)
        if removed[table]:
            store.delete(table, cond)
    # Everything that holds question or answer text, raw or redacted. Redaction can miss an identifier, so the
    # redacted copies are not kept longer than the raw ones. What staff typed has a time of its own (`expire_notes`).
    for table, col in (("turns", "time"), ("turns_redacted", "time"), ("findings", "created_at"), ("reruns", "created_at"), ("deliberations", "time"),
                       ("spans", "started_at")):
        drop(table, {col: ("<", cutoff)})
    # What was said about a question goes with it: a thumb or a score of nothing tells nobody anything, and only slows the pages.
    for table in ("signals", "scores"):
        removed[table] = store.delete_left(table, "turns_redacted")
    # The steps of an investigation go as its findings did, once the case is closed.
    working = {c["case_id"] for c in store.select("cases", {"state": ("in", [s for s in CASE_STATES if s not in ("learn", "close")])}, columns=["case_id"])}
    steps = store.select("beliefs", {"time": ("<", cutoff)}, columns=["belief_id", "case_id"])
    kept = working | set((hold or {}).get("cases") or [])
    drop("beliefs", {"belief_id": ("in", [s["belief_id"] for s in steps if s["case_id"] not in kept])})
    # Operational history that only grows: attempts, read alerts, the spend ledger, finished agent threads, steps that
    # were carried out, measurements and the shares behind old signals.
    for table, col, where in (("work_runs", "finished_at", {}), ("alerts", "time", {"seen": True}), ("spend", "time", {}), ("messages", "time", {}),
                              ("intents", "updated_at", {"state": "done"}), ("metrics", "at", {}), ("intake_shares", "at", {})):
        drop(table, {col: ("<", cutoff), **where})
    old = store.select("cases", {"opened_at": ("<", cutoff), "state": ("in", ["learn", "close"])}, columns=["case_id", "search"])
    old = [c["case_id"] for c in old if c["search"] and c["case_id"] not in set((hold or {}).get("cases") or [])]
    if old:                                     # a closed case keeps its verdict and its record, not the question text
        store.update("cases", {"case_id": ("in", old)}, {"search": None})
    removed["case_text"] = len(old)
    removed["staff_notes"] = erasure.expire_notes(store, cfg, hold)
    removed["copies"] = backup.clear(store, cfg)        # they hold the same text, and backups may have stopped
    activity(store, ACTOR, "retention.run", "", {"cutoff": cutoff, "removed": removed, **({"held": "some people"} if hold else {})})
    return removed
