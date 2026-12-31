"""Steward — what should happen now?

Drafts the fix, incident, explanation, decision brief and the reply to the
rater. Writes drafts to the board only. Nothing it writes leaves the system
until the approval desk passes it.
"""
from __future__ import annotations

from agents.base import Ctx
from core import privacy, util
from core.log import activity

NAME, VERSION = "steward", "1"
PROVABLE = ("ontology_page", "agent_instruction", "clarification_rule")
REPLY_TYPES = ("reply", "explanation", "follow_up")

FIX_FOR = {  # sub-cause -> (fix type, target, title)
    "wrong_source": ("ontology_page", "Ontology Manager review queue", "Name the authoritative source"),
    "wrong_metric_definition": ("ontology_page", "Ontology Manager review queue", "State the metric definition"),
    "missing_knowledge": ("ontology_page", "Ontology Manager review queue", "Add the missing definition"),
    "wrong_time_window": ("agent_instruction", "The Genie Agent's owner", "Add a time-window instruction and example"),
    "wrong_agent": ("agent_instruction", "The Genie Agent's owner", "Clarify the agent description"),
    "should_have_asked": ("clarification_rule", "Workspace instructions, by an admin", "Ask before answering an ambiguous question"),
    "access_gap": ("access_request", "The asset's owner", "Request access to the asset"),
    "tool_error": ("data_incident", "The platform team", "Tool error or timeout"),
    "wrong_join_grain": ("agent_instruction", "The Genie Agent's owner", "Join the tables without repeating rows"),
    "wrong_filter": ("agent_instruction", "The Genie Agent's owner", "Apply the certified filters"),
    "wrong_aggregation": ("agent_instruction", "The Genie Agent's owner", "Use the certified calculation"),
    "presentation_error": ("agent_instruction", "The Genie Agent's owner", "Add a unit rule"),
    "lost_context": ("agent_instruction", "The Genie Agent's owner", "Keep what the person already set"),
}


def _num(v) -> str:
    if v is None:
        return "not available"
    return f"{v:,.1f}" if abs(v) < 1000 and v != int(v) else f"{v:,.0f}"


def draft(ctx: Ctx, verdict: dict, reply_only: bool = False) -> list[dict]:
    """Write the drafts for a verdict to the board. Returns the new fix rows."""
    store, case, turn = ctx.store, ctx.case, ctx.turn
    q = privacy.stored_question(store, turn)
    b = {f["claim"]: f["value"] for f in ctx.findings()}
    wrong, cause, region = b.get("answer_incorrect") or {}, b.get("context_cause") or {}, b.get("failure_region") or {}
    correct, sick, impact = b.get("answer_correct") or {}, b.get("source_unhealthy") or {}, b.get("impact") or {}
    context = ctx.context()
    owner = context.owner or "the asset owner"
    v = verdict["verdict"]
    fixes: list[tuple[str, str, str, str]] = []

    if v == "ai_wrong":
        sub = verdict.get("sub_cause") or "missing_knowledge"
        ftype, target, title = FIX_FOR[sub]
        asset = cause.get("asset") or (turn.get("cited_assets") or ["the cited source"])[0]
        certified = (turn.get("cited_assets") or [asset])[0] if sub != "wrong_source" else "the certified source for this metric"
        scope = f"{region.get('failed', 0)} of {region.get('tested', 0)} question variants failed the same way." if region.get("tested") else "Reach was not measured (reruns are off)."
        bodies = {
            "wrong_source": f"# Authoritative source: {context.metric or 'this metric'}\n\nQuestions like \"{q}\" must be answered from {certified}, not from `{asset}`.\n\n`{asset}` is not certified for this metric. An answer built on it gave {_num(wrong.get('answer_value'))}; the certified figure is {_num(wrong.get('verified_value'))}.",
            "wrong_metric_definition": f"# Definition: {context.metric or 'this metric'}\n\nQuestions like \"{q}\" were answered with a neighbouring metric. State the definition, its numerator and denominator, and how it differs from related metrics.\n\nAnswer given: {_num(wrong.get('answer_value'))}. Certified figure: {_num(wrong.get('verified_value'))}.",
            "missing_knowledge": f"# New page: {context.metric or 'this metric'}\n\nThe ontology holds no definition for the metric behind \"{q}\". Add the definition and name its certified source.\n\nAnswer given: {_num(wrong.get('answer_value'))}. Certified figure: {_num(wrong.get('verified_value'))}.",
            "wrong_time_window": f"Instruction for the agent: when a question names a period, as in \"{q}\", filter to exactly that period.\n\nExample to add:\nQ: {q}\nExpected: {_num(wrong.get('verified_value'))} (the answer given, {_num(wrong.get('answer_value'))}, matches a different period).",
            "wrong_agent": f"Agent description: questions like \"{q}\" belong to the agent that owns {context.domain or 'this domain'}. They were routed to `{asset}`, which answered {_num(wrong.get('answer_value'))} against a certified {_num(wrong.get('verified_value'))}. Narrow that agent's description so it no longer claims this topic.",
            "should_have_asked": f"Clarification rule: when a question such as \"{q}\" fits more than one certified metric, ask which one is meant before answering.",
            "access_gap": f"Access request: a person asking \"{q}\" was refused on `{asset}`. Decide whether their group should be granted read access, or whether Genie One should say who to ask.",
            "tool_error": f"Incident: Genie One failed on \"{q}\" with a tool error or timeout. Asset involved: `{asset}`. {impact.get('similar_turns', 1)} similar turns are on record.",
            "wrong_join_grain": f"Instruction for the agent: when a question like \"{q}\" joins two tables, join on a key that is unique on one side, so that no row is counted twice.\n\nAnswer given: {_num(wrong.get('answer_value'))}. Certified figure: {_num(wrong.get('verified_value'))}.",
            "wrong_filter": f"Instruction for the agent: for questions like \"{q}\", apply the filters of the certified definition, and no others unless the person asks for them.\n\nAnswer given: {_num(wrong.get('answer_value'))}. Certified figure: {_num(wrong.get('verified_value'))}.",
            "wrong_aggregation": f"Instruction for the agent: for questions like \"{q}\", calculate the metric as its certified definition does (a sum, an average or a distinct count are not interchangeable).\n\nAnswer given: {_num(wrong.get('answer_value'))}. Certified figure: {_num(wrong.get('verified_value'))}.",
            "presentation_error": f"Unit rule for the agent: always state the unit and scale of a figure (thousands, millions, percent, currency), and convert before answering. The answer to \"{q}\" gave the figure in the wrong unit or scale.",
            "lost_context": f"Instruction for the agent: in a follow-up such as \"{q}\", keep the metric, period and filters the person set earlier in the conversation, and drop only what they change.\n\nAnswer given: {_num(wrong.get('answer_value'))}. Certified figure: {_num(wrong.get('verified_value'))}.",
        }
        fixes.append((ftype, target if sub not in ("access_gap",) else f"Owner of {asset} ({owner})", f"{title}: {context.metric or case['pattern_key']}", bodies[sub] + f"\n\nReach: {scope}"))
        fixes.append(("reply", "The rater", "Reply to the person who gave the feedback",
                      f"Thank you for flagging the answer to \"{q}\". You were right: the answer was wrong"
                      + (f" (it said {_num(wrong.get('answer_value'))}; the certified figure is {_num(wrong.get('verified_value'))})" if wrong else "")
                      + f". Cause: {sub.replace('_', ' ')}. A fix has been made and checked against the questions that failed."))
    elif v == "data_wrong":
        asset = sick.get("asset") or (turn.get("cited_assets") or ["the cited table"])[0]
        check = {"freshness": f"it has not been updated for {_num(sick.get('age_hours'))} hours", "quality": "it fails a quality check",
                 "changed_just_before": f"it changed {_num(sick.get('age_hours'))} hours before the answer"}.get(sick.get("check"), "it is unhealthy")
        fixes.append(("data_incident", f"Engineer who owns {asset} ({owner})", f"Data incident: {asset}",
                      f"Genie One answered \"{q}\" faithfully from `{asset}`, but {check}.\n\nAnswer given: {_num(correct.get('answer_value'))}. Impact tier: {impact.get('tier', 0)}. Similar turns on record: {impact.get('similar_turns', 1)}.\n\nEvidence is attached to case {case['case_id']}."))
        fixes.append(("reply", "The rater", "Reply to the person who gave the feedback",
                      f"Thank you for flagging the answer to \"{q}\". Genie One read the table correctly, but the table itself was not right: {check}. The table's owner has been told."))
    elif v == "belief_wrong":
        fixes.append(("explanation", "The rater", "Explanation: why the number is right",
                      f"You asked \"{q}\" and the answer looked off to you. We recomputed it independently from the certified source and got the same figure, {_num(correct.get('verified_value'))}, and the source is healthy.\n\nIf you were expecting a different figure, it may come from a different definition or period. Reply here and a person will look at it with you."))
    elif v == "org_disagrees":
        split = b.get("rating_split") or {}
        dual = b.get("dual_definition") or {}
        fixes.append(("decision_brief", "Data governance", f"Decision brief: {context.metric or case['pattern_key']}",
                      f"# Contested definition: {context.metric or 'this metric'}\n\nThe answer to \"{q}\" is rated up by some teams and down by others.\n\n"
                      f"- Teams that accept the answer: {', '.join(_teams(ctx, split.get('teams_up')))}\n"
                      f"- Teams that reject it: {', '.join(_teams(ctx, split.get('teams_down')))}\n"
                      f"- Certified definitions on record: {dual.get('definitions', 1)}\n\n"
                      f"Figure under the definition Genie One used: {_num(correct.get('verified_value') or correct.get('answer_value'))}.\n\n"
                      "Decision needed: which definition is the organisation's. The decision binds later cases."))
        fixes.append(("reply", "The rater", "Reply to the person who gave the feedback",
                      f"Thank you for flagging the answer to \"{q}\". The answer follows one certified definition, and another team uses a different one. Data governance has been asked to settle it."))
    else:
        fixes.append(("reply", "The rater", "Reply to the person who gave the feedback",
                      f"Thank you for flagging the answer to \"{q}\". We reviewed it and could not establish what went wrong. A person has looked at the case and it stays on record."))

    if reply_only:      # the fix already shipped under an earlier case: only the person is owed an answer
        fixes = [f for f in fixes if f[0] in REPLY_TYPES]
    rows = []
    for ftype, target, title, body in fixes:
        rows.append(_row(case, ftype, target, title, body))
    store.insert("fixes", rows)
    activity(store, NAME, "steward.drafted", case["case_id"], {"types": [r["type"] for r in rows], "version": VERSION})
    return rows


def draft_follow_up(ctx: Ctx) -> dict:
    """One question to the rater, asked only when its answer would change the verdict."""
    q = privacy.stored_question(ctx.store, ctx.turn)
    row = _row(ctx.case, "follow_up", "The rater", "One question for the person who gave the feedback",
               f"You marked the answer to \"{q}\" as unhelpful. We checked it against the certified source and it matches. What figure were you expecting, and where does it come from?")
    ctx.store.insert("fixes", row)
    activity(ctx.store, NAME, "steward.follow_up", ctx.case["case_id"], {})
    return row


def draft_recall_notice(store, case: dict, recall: dict, question: str) -> dict:
    question = privacy.stored_question(store, {"turn_id": recall.get("turn_id"), "question": question})
    row = _row(case, "recall_notice", "A person who used the answer", "Recall notice",
               f"An answer you received and used has been found wrong.\n\nQuestion: \"{question}\"\nAnswer you received: {_num(recall.get('wrong_value'))}\n"
               f"Corrected figure: {_num(recall.get('corrected_value'))}\nWhat was wrong: {(case.get('sub_cause') or case.get('cause') or '').replace('_', ' ')}.\n\nPlease check anything you built or shared from this answer.")
    row["handoff_ref"] = recall["recall_id"]
    store.insert("fixes", row)
    return row


def _row(case, ftype, target, title, body) -> dict:
    return {"fix_id": util.new_id("fix"), "case_id": case["case_id"], "type": ftype, "target": target, "title": title,
            "draft": body, "proof": None, "state": "drafted", "mode": None, "created_at": util.iso()}


def _teams(ctx, names) -> list[str]:
    """Team names for a brief that leaves Arbiter: a team too small to hide one person is not named."""
    from core import privacy
    floor = int(ctx.cfg.get("privacy.min_group_size", 5))
    return sorted({privacy.safe_team(ctx.store, n, floor) for n in names or []}) or ["not enough ratings"]
