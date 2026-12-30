"""Table definitions of the case board. One definition serves every store.

Column types: str, int, float, bool, ts (timestamp), json.
Tier decides the schema a table lives in and who may read it.
"""
from __future__ import annotations

RESTRICTED, ANALYTICS = "restricted", "analytics"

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
        "signed_off_by": "str", "notified_at": "ts", "acknowledged_at": "ts", "created_at": "ts"}},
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
        "note": "str", "opened_at": "ts", "updated_at": "ts", "closed_at": "ts", "search": "str"}},
    "verdicts": {"tier": ANALYTICS, "key": "verdict_id", "columns": {
        "verdict_id": "str", "case_id": "str", "verdict": "str", "sub_cause": "str",
        "confidence": "float", "rule": "str", "rules_version": "str", "precedents": "json",
        "support": "json", "reviewer": "str", "review_outcome": "str", "review_reason": "str",
        "superseded": "bool", "created_at": "ts", "reviewed_at": "ts"}},
    "fixes": {"tier": ANALYTICS, "key": "fix_id", "columns": {
        "fix_id": "str", "case_id": "str", "type": "str", "target": "str", "title": "str",
        "draft": "str", "proof": "json", "state": "str", "mode": "str", "approver": "str",
        "reason": "str", "auto_checks": "json", "handoff_ref": "str", "undo": "json",
        "watch_until": "ts", "watch_result": "json", "created_at": "ts", "decided_at": "ts",
        "handed_off_at": "ts"}},
    "precedents": {"tier": ANALYTICS, "key": "precedent_id", "columns": {
        "precedent_id": "str", "pattern_key": "str", "domain": "str", "verdict": "str",
        "sub_cause": "str", "decision": "str", "binding": "bool", "cases": "json",
        "case_count": "int", "state": "str", "supersedes": "str", "decided_at": "ts",
        "last_seen": "ts"}},
    "asset_trust": {"tier": ANALYTICS, "key": "trust_id", "columns": {
        "trust_id": "str", "asset": "str", "asset_type": "str", "domain": "str", "period": "str",
        "trust": "float", "low": "float", "high": "float", "volume": "int", "trend": "float",
        "computed_at": "ts"}},
    "approvals": {"tier": ANALYTICS, "key": "approval_id", "columns": {
        "approval_id": "str", "fix_id": "str", "case_id": "str", "decision": "str", "mode": "str",
        "approver": "str", "reason": "str", "policy": "json", "shown": "json", "time": "ts"}},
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
        "result": "str", "duration_ms": "int", "statements": "int", "created_at": "ts", "updated_at": "ts"}},
    "work_runs": {"tier": ANALYTICS, "key": "run_id", "columns": {       # one row per attempt: what health and the load test measure
        "run_id": "str", "work_id": "str", "subject": "str", "worker": "str", "result": "str", "attempt": "int",
        "duration_ms": "int", "statements": "int", "finished_at": "ts"}},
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
        "domain": "str", "frozen_at": "ts"}},
    "eval_runs": {"tier": ANALYTICS, "key": "run_id", "columns": {
        "run_id": "str", "label": "str", "subject": "str", "candidate": "json", "metrics": "json", "baseline": "json",
        "passed": "bool", "reasons": "json", "by": "str", "time": "ts"}},
    "settings": {"tier": ANALYTICS, "key": "key", "columns": {
        "key": "str", "value": "json", "updated_by": "str", "updated_at": "ts"}},
}

SQLITE_TYPES = {"str": "TEXT", "int": "INTEGER", "float": "REAL", "bool": "INTEGER", "ts": "TEXT", "json": "TEXT"}
DELTA_TYPES = {"str": "STRING", "int": "BIGINT", "float": "DOUBLE", "bool": "BOOLEAN", "ts": "TIMESTAMP", "json": "STRING"}

CASE_STATES = ["open", "enrich", "investigate", "verdict", "review", "act", "prove", "close", "learn"]
VERDICTS = ["ai_wrong", "data_wrong", "belief_wrong", "org_disagrees", "unresolved"]
SUB_CAUSES = ["wrong_source", "wrong_metric_definition", "wrong_time_window", "wrong_agent",
              "missing_knowledge", "should_have_asked", "access_gap", "tool_error"]
FIX_TYPES = ["ontology_page", "agent_instruction", "clarification_rule", "access_request",
             "data_incident", "reply", "decision_brief", "follow_up", "explanation", "recall_notice"]
FIX_STATES = ["drafted", "proving", "awaiting_approval", "held", "approved", "sending", "rejected",
              "handed_off", "watching", "confirmed", "reverted", "failed"]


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
