"""Table definitions of the case board. One definition serves every store.

Column types: str, int, float, bool, ts (timestamp), json.
Tier decides the schema a table lives in and who may read it.
"""
from __future__ import annotations

RESTRICTED, ANALYTICS = "restricted", "analytics"
SCHEMA_VERSION = 4      # raise when a table here changes; the setup job must run before the new code does

TABLES: dict[str, dict] = {
    # -- restricted tier: raw questions, answers, SQL and results ------------------
    "turns": {"tier": RESTRICTED, "key": "turn_id", "columns": {
        "turn_id": "str", "time": "ts", "conversation_id": "str", "channel": "str",
        "person_hash": "str", "team": "str", "question": "str", "answer": "str",
        "cited_assets": "json", "tools": "json", "agent": "str", "sql": "str",
        "status": "str", "error": "str", "duration_ms": "int", "pattern_key": "str",
        "ingested_at": "ts"}},
    "findings": {"tier": RESTRICTED, "key": "finding_id", "columns": {
        "finding_id": "str", "case_id": "str", "agent": "str", "claim": "str",
        "value": "json", "evidence": "json", "confidence": "float", "cost": "float",
        "agent_version": "str", "created_at": "ts"}},
    "reruns": {"tier": RESTRICTED, "key": "rerun_id", "columns": {
        "rerun_id": "str", "case_id": "str", "fix_id": "str", "purpose": "str",
        "variant_kind": "str", "question": "str", "pattern_key": "str", "identity": "str",
        "phase": "str", "answer": "str", "answer_value": "float", "expected_value": "float",
        "judge": "str", "cost": "float", "created_at": "ts"}},
    "recalls": {"tier": RESTRICTED, "key": "recall_id", "columns": {
        "recall_id": "str", "case_id": "str", "turn_id": "str", "person_hash": "str",
        "impact_tier": "int", "state": "str", "wrong_value": "float", "corrected_value": "float",
        "signed_off_by": "str", "notified_at": "ts", "acknowledged_at": "ts", "created_at": "ts",
        "reason": "str"}},      # corrected | source_was_stale | unknown
    "benchmark": {"tier": RESTRICTED, "key": "benchmark_id", "columns": {
        "benchmark_id": "str", "question": "str", "pattern_key": "str", "verified_value": "float",
        "verified_answer": "str", "source": "str", "assets": "json", "last_verified": "ts",
        "time_sensitive": "bool", "state": "str", "created_at": "ts"}},
    "activity_log": {"tier": RESTRICTED, "key": "activity_id", "append_only": True, "columns": {
        "activity_id": "str", "time": "ts", "actor": "str", "action": "str", "subject": "str",
        "detail": "json", "cost": "float"}},
    # -- analytics tier: redacted text, hashed people, team-level counts ----------
    "turns_redacted": {"tier": ANALYTICS, "key": "turn_id", "columns": {
        "turn_id": "str", "time": "ts", "conversation_id": "str", "channel": "str",
        "person_hash": "str", "team": "str", "question": "str", "answer": "str",
        "cited_assets": "json", "agent": "str", "status": "str", "duration_ms": "int",
        "pattern_key": "str", "domain": "str"}},
    "signals": {"tier": ANALYTICS, "key": "turn_id", "columns": {
        "turn_id": "str", "thumb": "str", "thumb_time": "ts", "rephrase": "bool", "cancel": "bool",
        "abandon": "bool", "clarifying_question": "bool", "stated_expectation": "bool",
        "share": "bool", "schedule": "bool", "artifact": "bool", "notification": "bool",
        "follow_ups": "int", "impact_tier": "int"}},
    "scores": {"tier": ANALYTICS, "key": "turn_id", "columns": {
        "turn_id": "str", "satisfaction": "float", "low": "float", "high": "float",
        "basis": "json", "scored_at": "ts"}},
    "cases": {"tier": ANALYTICS, "key": "case_id", "columns": {
        "case_id": "str", "trigger": "str", "state": "str", "turn_id": "str", "turn_ids": "json",
        "pattern_key": "str", "domain": "str", "assets": "json", "cause": "str", "sub_cause": "str",
        "reach": "int", "impact": "int", "priority": "float", "owner": "str", "confidence": "float",
        "related_cases": "json", "planted": "bool", "expected_verdict": "str", "reopened": "int",
        "note": "str", "opened_at": "ts", "updated_at": "ts", "closed_at": "ts", "search": "str",
        "reopened_at": "ts", "reopened_by_fix": "str", "metric": "str"}},
    "verdicts": {"tier": ANALYTICS, "key": "verdict_id", "columns": {
        "verdict_id": "str", "case_id": "str", "verdict": "str", "sub_cause": "str",
        "confidence": "float", "rule": "str", "rules_version": "str", "precedents": "json",
        "support": "json", "reviewer": "str", "review_outcome": "str", "review_reason": "str",
        "superseded": "bool", "created_at": "ts", "reviewed_at": "ts",
        "contributing": "json",      # every cause the evidence carries: [{cause, asset, basis, confidence}]
        "basis": "str", "skipped_review": "bool", "review_reasons": "json"}},
    "fixes": {"tier": ANALYTICS, "key": "fix_id", "columns": {
        "fix_id": "str", "case_id": "str", "type": "str", "target": "str", "title": "str",
        "draft": "str", "proof": "json", "state": "str", "mode": "str", "approver": "str",
        "reason": "str", "auto_checks": "json", "handoff_ref": "str", "undo": "json",
        "watch_until": "ts", "watch_result": "json", "created_at": "ts", "decided_at": "ts",
        "handed_off_at": "ts", "digest": "str", "patch": "json", "decision_token": "str", "cause": "str"}},
    "precedents": {"tier": ANALYTICS, "key": "precedent_id", "columns": {
        "precedent_id": "str", "pattern_key": "str", "domain": "str", "verdict": "str",
        "sub_cause": "str", "decision": "str", "binding": "bool", "cases": "json",
        "case_count": "int", "state": "str", "supersedes": "str", "decided_at": "ts",
        "last_seen": "ts", "scope": "str", "metric": "str",      # scope: pattern | metric
        "effective_from": "ts", "expires_at": "ts"}},
    "asset_trust": {"tier": ANALYTICS, "key": "trust_id", "columns": {
        "trust_id": "str", "asset": "str", "asset_type": "str", "domain": "str", "period": "str",
        "trust": "float", "low": "float", "high": "float", "volume": "int", "trend": "float",
        "computed_at": "ts"}},
    "approvals": {"tier": ANALYTICS, "key": "approval_id", "append_only": True, "columns": {
        "approval_id": "str", "fix_id": "str", "case_id": "str", "decision": "str", "mode": "str",
        "approver": "str", "reason": "str", "policy": "json", "shown": "json", "time": "ts",
        "digest": "str", "opened": "json"}},      # the digest of the text that was decided on, and what the person opened first
    # -- the agent board: typed messages between agents, FRIDAY's belief state, what the system has learned --
    "messages": {"tier": ANALYTICS, "key": "message_id", "columns": {
        "message_id": "str", "case_id": "str", "seq": "int", "time": "ts", "sender": "str", "recipient": "str",
        "kind": "str", "payload": "json", "confidence": "float", "cost": "float", "reply_to": "str"}},
    "beliefs": {"tier": ANALYTICS, "key": "belief_id", "columns": {
        "belief_id": "str", "case_id": "str", "step": "int", "after": "str", "posterior": "json",
        "entropy": "float", "top": "str", "time": "ts"}},
    "deliberations": {"tier": RESTRICTED, "key": "deliberation_id", "columns": {
        "deliberation_id": "str", "case_id": "str", "agent": "str", "model": "str", "purpose": "str",
        "output": "json", "narrative": "str", "screened": "str", "cost": "float", "time": "ts"}},
    "memory": {"tier": ANALYTICS, "key": "memory_id", "columns": {
        "memory_id": "str", "kind": "str", "scope": "str", "value": "json", "weight": "float", "updated_at": "ts"}},
    "agent_health": {"tier": ANALYTICS, "key": "agent", "columns": {
        "agent": "str", "state": "str", "strikes": "int", "runs": "int", "violations": "int", "reason": "str",
        "calibration": "json", "updated_at": "ts"}},
    "guard_events": {"tier": ANALYTICS, "key": "event_id", "append_only": True, "columns": {
        "event_id": "str", "time": "ts", "case_id": "str", "agent": "str", "rule": "str", "severity": "str",
        "action": "str", "detail": "json"}},
    "proposals": {"tier": ANALYTICS, "key": "proposal_id", "columns": {
        "proposal_id": "str", "kind": "str", "target": "str", "change": "json", "evidence": "json", "replay": "json",
        "state": "str", "proposed_by": "str", "decided_by": "str", "reason": "str", "created_at": "ts", "decided_at": "ts"}},
    # -- running at volume: the work queue, question clusters, evaluation runs --------------------
    "work": {"tier": ANALYTICS, "key": "work_id", "columns": {
        "work_id": "str", "kind": "str", "subject": "str", "state": "str", "priority": "float", "attempts": "int",
        "lease_owner": "str", "lease_until": "ts", "not_before": "ts", "error": "str", "seen": "str",
        "result": "str", "duration_ms": "int", "statements": "int", "created_at": "ts", "updated_at": "ts",
        "waiting_on": "str", "error_ref": "str"}},
    "work_runs": {"tier": ANALYTICS, "key": "run_id", "columns": {       # one row per attempt: what health and the load test measure
        "run_id": "str", "work_id": "str", "subject": "str", "worker": "str", "result": "str", "attempt": "int",
        "duration_ms": "int", "statements": "int", "finished_at": "ts", "trace_id": "str", "error_ref": "str"}},
    "alerts": {"tier": ANALYTICS, "key": "alert_id", "columns": {          # one row per alert: parallel writers never overwrite each other
        "alert_id": "str", "kind": "str", "message": "str", "subject": "str", "time": "ts", "seen": "bool", "seen_by": "str"}},
    "spend": {"tier": ANALYTICS, "key": "spend_id", "columns": {           # the rerun and model budget as a ledger, summed on read
        "spend_id": "str", "day": "str", "amount": "float", "time": "ts"}},
    "clusters": {"tier": ANALYTICS, "key": "cluster_id", "columns": {
        "cluster_id": "str", "case_id": "str", "domain": "str", "slots": "str", "tokens": "json", "centroid": "json",
        "members": "int", "joined_by_similarity": "int", "open": "bool", "updated_at": "ts"}},
    "eval_set": {"tier": RESTRICTED,      # frozen findings are evidence, so the set lives with the evidence
     "key": "item_id", "columns": {
        "item_id": "str", "case_id": "str", "label": "str", "source": "str", "findings": "json", "precedents": "json",
        "domain": "str", "frozen_at": "ts", "strength": "str", "causes": "json"}},      # strength: blind | reviewer | answer_key | fix_effect
    "eval_runs": {"tier": ANALYTICS, "key": "run_id", "columns": {
        "run_id": "str", "label": "str", "subject": "str", "candidate": "json", "metrics": "json", "baseline": "json",
        "passed": "bool", "reasons": "json", "by": "str", "time": "ts"}},
    "settings": {"tier": ANALYTICS, "key": "key", "columns": {
        "key": "str", "value": "json", "updated_by": "str", "updated_at": "ts", "version": "int"}},
    # -- running safely: planned effects, circuit breakers, traces of the work itself ---------------
    "intents": {"tier": ANALYTICS, "key": "intent_id", "columns": {        # what a step is about to do, so a stopped worker's step can be finished
        "intent_id": "str", "kind": "str", "subject": "str", "target_state": "str", "effects": "json", "done": "json",
        "state": "str", "created_at": "ts", "updated_at": "ts"}},
    "breakers": {"tier": ANALYTICS, "key": "dependency", "columns": {
        "dependency": "str", "state": "str", "failures": "int", "open_until": "ts", "changed_at": "ts", "reason": "str"}},
    "spans": {"tier": RESTRICTED, "key": "span_id", "columns": {           # one step of one attempt; errors carry code frames, so restricted
        "span_id": "str", "trace_id": "str", "case_id": "str", "work_id": "str", "attempt": "int", "step": "str", "agent": "str",
        "dependency": "str", "outcome": "str", "error_type": "str", "frames": "json", "error_ref": "str", "duration_ms": "int",
        "started_at": "ts"}},
    "metrics": {"tier": ANALYTICS, "key": "metric_id", "columns": {
        "metric_id": "str", "name": "str", "value": "float", "at": "ts"}},
    "migrations": {"tier": ANALYTICS, "key": "migration_id", "columns": {
        "migration_id": "str", "checksum": "str", "applied_at": "ts", "rows": "int"}},
    "intake_shares": {"tier": ANALYTICS, "key": "share_id", "columns": {
        "share_id": "str", "turn_id": "str", "kind": "str", "at": "ts"}},
    # -- who may do what, and proof of what was done ------------------------------------------------
    "change_requests": {"tier": ANALYTICS, "key": "request_id", "columns": {
        "request_id": "str", "action": "str", "subject": "str", "change": "json", "before_digest": "str", "requested_by": "str",
        "reason": "str", "state": "str", "decided_by": "str", "decision_reason": "str", "created_at": "ts", "expires_at": "ts",
        "decided_at": "ts"}},
    "seals": {"tier": ANALYTICS, "key": "seal_id", "append_only": True, "columns": {      # signed summaries of the log: an edit after sealing shows
        "seal_id": "str", "table_name": "str", "first_id": "str", "last_id": "str", "row_count": "int", "root": "str",
        "previous_root": "str", "signature": "str", "sealed_at": "ts"}},
    "audit_checks": {"tier": ANALYTICS, "key": "check_id", "append_only": True, "columns": {      # what each full check of those seals found, signed as well
        "check_id": "str", "at": "ts", "ok": "bool", "differences": "int", "found": "str", "rows_checked": "int", "head": "str", "signature": "str"}},
    "staff_notes": {"tier": RESTRICTED, "key": "note_id", "columns": {     # what staff typed; other tables hold only the note's id
        "note_id": "str", "subject": "str", "author": "str", "text": "str", "digest": "str", "erased": "bool", "created_at": "ts"}},
    "audit_samples": {"tier": ANALYTICS, "key": "sample_id", "columns": {
        "sample_id": "str", "verdict_id": "str", "case_id": "str", "stratum": "str", "probability": "float", "drawn_at": "ts",
        "outcome": "str", "decided_at": "ts"}},
    "assignments": {"tier": ANALYTICS, "key": "assignment_id", "columns": {
        "assignment_id": "str", "item_type": "str", "item_id": "str", "assignee": "str", "assigned_by": "str", "due_at": "ts",
        "state": "str", "updated_at": "ts"}},
    "delegations": {"tier": ANALYTICS, "key": "delegation_id", "columns": {
        "delegation_id": "str", "person": "str", "delegate": "str", "role": "str", "starts_at": "ts", "ends_at": "ts",
        "granted_by": "str", "state": "str"}},
}

SQLITE_TYPES = {"str": "TEXT", "int": "INTEGER", "float": "REAL", "bool": "INTEGER", "ts": "TEXT", "json": "TEXT"}
DELTA_TYPES = {"str": "STRING", "int": "BIGINT", "float": "DOUBLE", "bool": "BOOLEAN", "ts": "TIMESTAMP", "json": "STRING"}

CASE_STATES = ["open", "enrich", "investigate", "verdict", "review", "act", "prove", "close", "learn"]
VERDICTS = ["ai_wrong", "data_wrong", "belief_wrong", "org_disagrees", "unresolved"]
# The causes the rules may issue today, and five that wait for an admin's approval. Until then the Diagnoser reports what
# it saw as an observation and a person decides. Belief may weigh all of them, because belief never issues a verdict.
CORE_SUB_CAUSES = ["wrong_source", "wrong_metric_definition", "wrong_time_window", "wrong_agent",
                   "missing_knowledge", "should_have_asked", "access_gap", "tool_error"]
PROPOSED_SUB_CAUSES = ["wrong_join_grain", "wrong_filter", "wrong_aggregation", "presentation_error", "lost_context"]
SUB_CAUSES = CORE_SUB_CAUSES + PROPOSED_SUB_CAUSES
FIX_TYPES = ["ontology_page", "agent_instruction", "clarification_rule", "access_request",
             "data_incident", "reply", "decision_brief", "follow_up", "explanation", "recall_notice"]
FIX_STATES = ["drafted", "proving", "awaiting_approval", "held", "approved", "sending", "check_at_target", "rejected",
              "handed_off", "watching", "confirmed", "reverted", "failed"]
DECISIONS = ["approved", "rejected", "sent_back"]
WORK_KINDS = ["investigate", "advance", "sentinel_check"]
# Why FRIDAY may keep a verdict for a person. Closed: a reason outside this list cannot be posted.
HOLD_REASONS = ["agent_suspended", "agent_crashed", "contradiction", "alternative_not_ruled_out", "belief_disagrees_with_rules",
                "matches_overturned_verdict",
                "compound_cause", "cause_by_elimination", "cause_by_coincidence", "check_conflict", "ambiguous_number",
                "source_material_unknown", "visibility_scoped", "intermittent", "unmodelled_evidence",
                "answer_matches_other_definition", "sceptic_broke_it", "unverified_split"]
ALERT_KINDS = ["overturn_rate", "agent_suspended", "trust_drop", "eval_regression", "work_dead", "safe_mode", "handoff_failed",
               "handoff_interrupted", "auto_suspended", "service_target", "planted_missed",
               "dependency_down", "invariant_broken", "audit_chain_broken", "approval_text_changed", "restricted_read_volume",
               "human_target_missed", "one_person_mode", "undo_by_hand"]


def active_sub_causes(store) -> list[str]:
    """The sub-causes a verdict may carry today: the core eight, plus any an admin approved with a rule set."""
    row = store.get("settings", "rules.sub_causes") if store is not None else None
    approved = (row or {}).get("value") or []
    return CORE_SUB_CAUSES + [c for c in PROPOSED_SUB_CAUSES if c in approved]


def ddl(table: str, dialect: str, full_name: str | None = None) -> str:
    spec = TABLES[table]
    types = SQLITE_TYPES if dialect == "sqlite" else DELTA_TYPES
    cols = ", ".join(f"{c} {types[t]}" for c, t in spec["columns"].items())
    name = full_name or table
    if dialect == "sqlite":
        return f"CREATE TABLE IF NOT EXISTS {name} ({cols}, PRIMARY KEY ({spec['key']}))"
    props = "'delta.appendOnly' = 'true', " if spec.get("append_only") else ""
    return (f"CREATE TABLE IF NOT EXISTS {name} ({cols}) USING DELTA "
            f"TBLPROPERTIES ({props}'arbiter.tier' = '{spec['tier']}')")
