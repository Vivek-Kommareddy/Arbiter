"""What every code is called on a screen. One table, read by every page through GET /api/meta: a word is written here or nowhere.

tests/product/test_labels.py fails when a verdict, cause, claim, state, type of fix or log action has no words here."""
from __future__ import annotations

from core.dossier import CAUSE, FIX_STATE, FIX_TYPE, GAP_PART, SQL_PART, VERDICT

CLAIM = {
    "answer_incorrect": "The answer does not match the certified figure", "answer_correct": "The answer matches the certified figure", "answer_unverifiable": "The answer could not be checked",
    "context_cause": "The cause is named", "no_context_cause": "Something was left without a cause", "intermittent": "The answer varies from run to run",
    "source_unhealthy": "Something was wrong with a table", "source_healthy": "The tables were sound", "source_changed": "A table was changed before the answer", "source_unknown": "The state of a table is not known",
    "dual_definition": "More than one certified definition exists", "definition_match": "The figure under another definition", "certified_definition": "What a certified definition is", "rating_split": "Ratings differ by team",
    "stated_expectation": "The person said what they expected", "no_expectation": "The person did not say what they expected",
    "sql_diff": "The SQL compared with the certified route", "sql_part": "One part of the SQL compared", "sql_unavailable": "No SQL could be read",
    "check_conflict": "Two checks disagree", "reconciles": "The figure agrees with its own parts", "does_not_reconcile": "A figure does not agree with its own parts",
    "unit_or_scale_mismatch": "The unit or scale is off", "resolved_request": "What the person asked for", "context_lost": "An earlier setting was lost", "context_overcarried": "An old setting was kept",
    "ambiguous_slot": "The question leaves something open", "visibility_full": "Everybody may see the tables", "visibility_scoped": "A policy limits who sees the tables", "visibility_unknown": "Who may see the tables is not known",
    "minimal_repair": "One change gives the certified figure", "no_single_repair": "No single change gives the certified figure", "gap_part": "A part of the difference explained",
    "sceptic_test": "An attempt to break the explanation", "failure_region": "How far the failure reaches", "impact": "Who relied on the answer", "deep_dive": "A model's suggestion, tested",
    "experiment": "An experiment", "identity_differs": "It came right when asked again under the service identity", "could_not_check": "Something could not be checked", "skipped": "An agent did not run",
    "fix_conflict": "The fix contradicts something certified", "blast_radius": "What the fix would touch"}
CASE_STATE = {"open": "Waiting to be looked at", "enrich": "Collecting the facts", "investigate": "Being investigated", "verdict": "The rules decide", "review": "Waiting for a reviewer", "act": "Drafting the fix",
              "prove": "Testing or waiting for a decision", "close": "Closed", "learn": "Closed and learned from", "settled": "Settled"}
ACTION = {
    "agent.run": "An agent ran", "agent.suspended": "An agent was suspended", "agent.reinstated": "An agent was reinstated", "alerts.seen": "Alerts were marked as seen",
    "approval.mode_set": "The approval mode was changed", "approval.auto_suspended": "Auto mode was suspended for a type of fix", "approval.rollback_rehearsed": "A rollback was rehearsed",
    "assignment.made": "Work was assigned", "assignment.released": "An assignment was taken away", "delegation.made": "Work was delegated", "delegation.ended": "A delegation ended",
    "audit.exported": "The audit trail was exported", "audit.settled": "A difference in the log was explained", "auditor.run": "The Auditor ran", "auth.refused": "A request was refused",
    "backup.made": "A backup was made", "backup.removed": "A backup was removed", "backup.restored": "A backup was restored",
    "benchmark.harvest": "Benchmark questions were collected", "benchmark.reverify": "Benchmark questions were checked again", "breaker.opened": "Calls to a service were paused", "breaker.closed": "Calls to a service were resumed",
    "case.opened": "The case was opened", "case.joined": "Another question joined the case", "case.reopened": "The case was opened again", "case.state": "The case moved on", "case.learned": "The case was learned from",
    "challenger.run": "Another set of rules was tried", "change.requested": "A change was asked for", "change.approved": "A change was approved", "change.applied": "A change was carried out", "change.rejected": "A change was refused",
    "change.failed": "A change could not be carried out", "change.stale": "A change was out of date", "duties.one_person": "One person did both parts of a two-person step",
    "eval.run": "The rules were scored", "eval.skipped": "The rules were not scored", "eval.evidence": "The agents read stored cases again", "eval.evidence_accepted": "A new reading of the evidence was accepted",
    "features.changed": "A switch was changed", "feedback.still_wrong": "A person said the answer is still wrong", "fix.submitted": "A draft was put on the desk", "fix.deciding": "A decision was begun", "fix.not_decided": "A decision came too late",
    "fix.approved": "A fix was approved", "fix.auto_approved": "A fix was approved by policy", "fix.rejected": "A fix was refused", "fix.sent_back": "A draft was sent back", "fix.sent": "A fix is being sent",
    "fix.handed_off": "A fix was sent", "fix.handoff_failed": "A fix could not be sent", "fix.handoff_interrupted": "A send was cut short", "fix.handoff_retried": "A send was tried again", "fix.found_at_target": "A fix was found at its target",
    "fix.not_sent": "A fix was held back", "fix.withdrawn": "A fix was withdrawn", "fix.proved": "A fix was tested", "fix.watched": "The watch on a fix ended", "fix.watch_extended": "The watch on a fix was extended",
    "fix.watch_failed": "The watch on a fix failed", "fix.rolled_back": "A fix was rolled back", "fix.undone_by_hand": "A person undid a fix at its target", "fix.did_not_hold": "An earlier fix did not hold", "fix.cause_without_draft": "A cause has no draft",
    "gate.changed": "The compliance gate was changed", "governance.decided": "Data governance ruled on a definition", "incident.acknowledged": "An incident was acknowledged", "incident.assigned": "An incident was assigned",
    "incident.note": "A note was added to an incident", "incident.remedy": "A remedy was started", "intake.run": "New feedback was read", "intake.skipped": "Some records were not read",
    "investigation.closed": "An investigation ended", "job.started": "A job was started by hand", "known_issue.lookup": "A question was looked up", "ledger.computed": "Trust was computed",
    "librarian.run": "The Librarian ran", "memory.absorbed": "A case was learned from", "memory.withdrawn": "What a case taught was taken back", "memory.rebuilt": "What was learned was computed again", "pipeline.run": "Cases were worked",
    "precedent.recorded": "A precedent was recorded", "precedent.corrected": "A precedent was corrected", "precedent.withdrawn": "A precedent was withdrawn", "precedent.retired": "A precedent was retired",
    "precedent.ruling": "A ruling was proposed", "precedent.in_force": "A ruling came into force", "precedent.refused": "A ruling was refused", "precedent.ended": "A ruling was ended",
    "privacy.erased": "A person's records were erased", "privacy.hold_on": "A legal hold was placed", "privacy.hold_off": "A legal hold was lifted",
    "proposal.made": "A change to the rules was proposed", "proposal.approved": "A proposal was approved", "proposal.rejected": "A proposal was refused",
    "recall.sweep": "Earlier answers were checked", "recall.acknowledged": "A recall notice was read", "reconcile.repaired": "A half-finished step was finished", "restricted.notes_viewed": "The notes of the model were read", "restricted.viewed": "The raw question was read",
    "sentinel.run": "Arbiter's own checks ran", "sentinel.check": "One of Arbiter's own checks", "sentinel.change": "A change was noticed", "setting.changed": "A setting was changed",
    "source.attached": "A source was attached", "source.detached": "A source was detached", "steward.drafted": "The Steward wrote drafts", "steward.follow_up": "The Steward wrote a question",
    "stop_switch.on": "Everything was stopped", "stop_switch.off": "The stop switch was released", "verdict.issued": "A verdict was given", "verdict.confirmed": "A reviewer confirmed the verdict", "verdict.reason_corrected": "A reviewer corrected the reason for a verdict",
    "verdict.overturned": "A reviewer changed the verdict", "verdict.second_look": "A second person looked", "verdict.ruling_unclear": "Two rulings apply and they disagree",
    "work.dead": "A piece of work was given up", "work.lease_expired": "A worker stopped answering", "work.requeued": "A piece of work was put back", "work.retry": "A piece of work is tried again", "work.set_aside": "A piece of work was set aside"}
FEEDBACK = {
    "thanks": "Thank you", "received": "Received", "looking": "Being looked into", "with_person": "With a person", "question_for_you": "A question for you", "fixing": "Being decided", "watching": "Sent, being watched",
    "fix_sent": "Passed on", "fixed": "Fixed", "answer_was_right": "The answer was right", "table_was_wrong": "The data was wrong", "definitions_differ": "The definition is contested", "not_settled": "Not settled",
    "no_action": "Nothing was sent", "wrong_again": "Went wrong again", "known_before": "Was passed on before", "not_fixed": "Not fixed", "looking_again": "Being looked into again"}
STILL_WRONG = {"period": "It covers the wrong period", "filter": "It counts too much or too little", "source": "It comes from the wrong place", "definition": "It means something else to me", "figure": "The figure is wrong", "unanswered": "It still cannot be answered"}

LABELS = {
    "verdict": VERDICT, "cause": {**CAUSE, **{f"ai_wrong:{c}": t for c, t in CAUSE.items()}, **VERDICT}, "claim": CLAIM, "case_state": CASE_STATE, "fix_state": FIX_STATE, "fix_type": FIX_TYPE,
    "proof": {"passed": "Passed", "failed": "Failed", "inconclusive": "Not settled", "skipped": "Not run", "none": "No proof"},
    "watch": {"helped": "It helped", "harmed": "It made things worse", "inconclusive": "Not settled"},
    "sent_back": {"wrong_target": "Goes to the wrong place", "unclear_wording": "The wording is not clear", "figure_not_supported": "A figure is not supported by the evidence", "too_broad": "Reaches further than the problem",
                  "proof_too_weak": "The test shows too little", "verdict_in_doubt": "The verdict is in doubt", "overlaps_another_fix": "Overlaps another fix"},
    "recall_state": {"awaiting_signoff": "Waiting for a decision", "notified": "The person was told", "acknowledged": "Read by the person", "corrected": "Recorded, nobody told", "withdrawn": "Withdrawn"},
    "recall_reason": {"corrected": "The figure was corrected", "source_was_stale": "The table was out of date", "unknown": "No corrected figure is known"},
    "sql_part": SQL_PART, "sql_outcome": {"same": "Same", "different": "Different", "cannot_tell": "Not read"}, "gap_part": GAP_PART, "feedback": FEEDBACK, "still_wrong": STILL_WRONG,
    "rule": {"ai_wrong_failed_turn": "The answer never arrived, so the AI is wrong", "ai_wrong": "The figure is wrong and its cause is known", "data_wrong": "The answer matches a table that was itself wrong", "org_disagrees": "Teams use two definitions", "belief_wrong": "The figure and its table are right, and another was expected", "human_review": "A person decided", "known_pattern": "A pattern confirmed before", "none": "No rule fitted, so a person reads it"},
    "proposal": {"rule_set": "Another set of rules", "metric_ruling": "A ruling on a definition", "threshold": "Another threshold", "rule_review": "A rule whose verdicts a person always reads"},
    "run_kind": {"current": "The rules in use", "what_if": "A trial", "proposal": "A proposed change", "evidence": "The agents, read again"}, "action": ACTION}
