"""A living history for the local demo: an invented company's first weeks with Arbiter, played forward.

Nothing here is a shortcut around the product. The player only does what the workspace and its people would
do: rows arrive in the source tables, the same intake and worker code runs, and invented staff approve,
reject, review, roll back and operate through the same functions the app calls. Time is simulated
(core/util.py set_clock), so the records carry the dates on which they would have been written.

    the first two weeks   outbound is off: fixes are approved and held
    day 14                a second admin turns outbound on; held fixes are sent and watched
    later                 a stop-switch drill, a day of failed sends, two rollbacks, an agent suspended
                          and reinstated, learning proposals decided

Nobody checks their own work: one admin sets the workspace up and another turns outbound on, the stop switch is
pressed by one and released by the other, reviewers never approve, and a fix is rolled back by somebody who did
not approve it.

Invented data only. Used by the app's simulator start-up (app/backend/main.py) and by nothing else.
"""
from __future__ import annotations

import random
from datetime import timedelta

from core import approvals, controls, util
from core.config import effective
from core.log import activity, set_setting, setting
from core.platform import get_platform
from fixtures import world as W
from fixtures.generate import SOURCES, build, stream

ADMIN, ADMIN2 = "priya.admin@example.invalid", "marcus.admin@example.invalid"
APPROVERS = ["dana.approver@example.invalid", "li.approver@example.invalid", "tomas.approver@example.invalid"]
REVIEWERS = ["amara.reviewer@example.invalid", "jon.reviewer@example.invalid"]
APPROVE = ["Proof passed on every failing question and the benchmark held. Approved.",
           "Checked the draft against the certified definition; the wording is right.",
           "Reran two of the failing questions myself in staging; both now match finance's figure.",
           "The owner confirmed the definition by message. Approved as drafted.",
           "Read the proof and the SQL comparison; the fix addresses the cause the rules named."]
REJECT = ["The draft names the wrong owner team; route it to the data platform team instead.",
          "This overlaps with a page already in review. Rejected to avoid two definitions.",
          "The reply promises a date we cannot keep. Reword without the date."]
CONFIRM = {       # what somebody writes who agrees, by the cause or the verdict they agree with: a comment must not speak of another one
    "data_wrong": ["Checked the lineage: the table behind the answer was not sound that day. Verdict stands.", "The owner of the table confirmed the trouble with the load. Verdict stands."],
    "belief_wrong": ["I asked the person; they had the older definition in mind. Verdict stands.", "Worked the figure out again: it is right. The person expected another one."],
    "org_disagrees": ["Both definitions are certified and each team uses its own. Verdict stands.", "Checked with both teams: they mean different things by this metric."],
    "unresolved": ["I could not settle this one either. It stays open until there is more to go on.", "Nothing on the board tells the explanations apart. Verdict stands."],
    "wrong_metric_definition": ["Compared the statement with the certified definition: it added up another measure.", "The definition page and the statement do not match on the measure. Verdict stands."],
    "wrong_time_window": ["Checked the dates in the statement: it is not the period that was asked for.", "The period in the statement is the wrong one. Verdict stands."],
    "wrong_source": ["Checked the statement: it read a table that is not the certified one. Verdict stands.", "The certified table gives another figure than the one that was read."],
    "wrong_agent": ["This question belongs to another agent. Verdict stands.", "Checked the agents' descriptions: the one that answered does not own this metric."],
    "missing_knowledge": ["Looked for a definition page and found none. Verdict stands.", "The metric is not written down anywhere Genie One can read."],
    "should_have_asked": ["The term has two meanings here. Genie One should have asked.", "I read the question both ways: each gives its own figure. Verdict stands."],
    "access_gap": ["The error is a refused permission. Verdict stands.", "Checked the error text: the person's group may not read that table."],
    "tool_error": ["The error comes from the tool and not from the question. Verdict stands.", "Checked the error text: the tool failed before there was an answer."],
    "wrong_filter": ["Compared the conditions with the certified definition: they are not the same.", "The statement keeps rows it should leave out, or the other way round. Verdict stands."],
    "wrong_join_grain": ["The join counts some rows more than once. Verdict stands.", "Checked the join: the rows do not match one to one."],
    "wrong_aggregation": ["Compared the statement with the certified definition: it is added up another way.", "The column is right and the way it is added up is not. Verdict stands."],
    "presentation_error": ["The figure behind the answer is right and its unit is not. Verdict stands.", "Compared the unit in the answer with the certified one: they differ."],
    "lost_context": ["Read the earlier questions: the answer left out what they had set.", "The answer does not follow the conversation. Verdict stands."]}
OVERTURN = {"data_wrong": "This is a data problem, not the AI: the source was stale or had just changed when the answer was given.",
            "belief_wrong": "The figure is right. The person had an older definition in mind; I confirmed it with their team lead.",
            "org_disagrees": "Two teams hold different certified definitions. This is for the owners to settle, not a fault in the answer.",
            "wrong_metric_definition": "The statement aggregated a neighbouring measure. I compared it with the certified definition by hand.",
            "wrong_time_window": "The figure matches the previous period exactly: the time window was wrong, not the measure.",
            "wrong_source": "The answer read a raw table where a certified one exists. Corrected to wrong source.",
            "wrong_agent": "The source was fine. The agent that answered should not have taken this question.",
            "missing_knowledge": "There is no definition page for this metric, so Genie One had nothing to go on.",
            "should_have_asked": "The term has two meanings here and Genie One should have asked which one was meant.",
            "access_gap": "The run failed on a permission error for the person's group, not on the question.",
            "tool_error": "The run timed out in the SQL tool. Nothing is wrong with the definition."}


def _agrees(rng, case: dict) -> str:
    said = CONFIRM.get(case["sub_cause"] or case["cause"]) or ["The evidence on the board supports this verdict."]
    return said[rng.randrange(4) % len(said)]


def _why(truth) -> str:
    return OVERTURN.get(truth[1] or truth[0], "The evidence on the board supports a different verdict; corrected after reading the case file.")


def _feed(store, kind: str, rows: list[dict], created: set) -> None:
    if not rows:
        return
    name = SOURCES[kind]
    if kind in created:
        store.append_source(name, rows)
    else:
        store.create_source(name, rows)
        created.add(kind)


def _traffic(day_start, day_end, d: int, days: int, seed_value: int, rng) -> dict:
    """One day of invented questions: fewer at weekends, growing as more teams adopt Genie One."""
    growth = 0.45 + 0.55 * (d / max(1, days - 1))
    weekend = day_start.weekday() >= 5
    n = int((26 if weekend else 150) * growth * rng.uniform(0.8, 1.25))
    return stream(max(3, n), day_start + timedelta(hours=7), day_end - timedelta(hours=3), seed_value + d, tag=f"h{d:02d}", down_rate=0.5)


def _as_answered_then(batch: dict, fixed: set, team_of: dict, rng, keep=frozenset()) -> dict:
    """Genie One answers with whatever has been fixed by now, and people stop complaining about what was fixed. Some of those
    who would have complained say that the answer is right: with nobody to say so, no fix could ever be shown to have helped."""
    drop, glad = set(), set()
    for t in batch["traces"]:
        q = (t.get("request") or {}).get("question") or ""
        if t["trace_id"].endswith("r") or not q or t["trace_id"] in keep:
            continue
        team = team_of.get(t["user"])
        did = W.defect_for(W.parse(q), team)
        if not did or did not in fixed:
            continue
        a = W.genie_answer(q, team, fixed=fixed)
        t.update(response={"answer": a["text"]}, cited_assets=a.get("cited", []), status=a["status"], error=a.get("error"), agent=a.get("agent"), sql=a.get("sql"))
        if rng.random() > 0.02:
            drop.add(t["trace_id"])
            if rng.random() < 0.5:
                glad.add(t["trace_id"])
    batch["annotations"] = [{**a, "value": "thumbs_up"} if a["trace_id"] in glad else a for a in batch["annotations"] if a["trace_id"] not in drop or a["trace_id"] in glad]
    batch["traces"] = [t for t in batch["traces"] if not (t["trace_id"].endswith("r") and t["trace_id"][:-1] in drop)]
    return batch


def _staff(store, cfg, platform, rng, day: int, away: float = 0.0) -> dict:
    """Invented reviewers and approvers work their queues the way people do: most of it, not all of it, and not at once."""
    from core import pipeline
    out = {"reviewed": 0, "decided": 0}
    now = util.now()
    for c in store.select("cases", {"state": "review"}, order="opened_at asc"):
        age_h = (now - util.parse_ts(c["updated_at"] or c["opened_at"])).total_seconds() / 3600
        if age_h < rng.uniform(1.5, 30) or rng.random() < max(0.12, away):
            continue
        turn = store.get("turns", c["turn_id"]) or {}
        team = (store.get("turns_redacted", c["turn_id"]) or {}).get("team")
        truth = W.expected_verdict(W.parse(turn.get("question") or ""), team)
        who = rng.choice(REVIEWERS)
        try:
            if truth[0] != "unresolved" and (c["cause"], c["sub_cause"]) != truth and rng.random() < 0.85:
                pipeline.review(store, cfg, platform, c["case_id"], who, "overturned", _why(truth), truth[0], truth[1])
            elif rng.random() < 0.06:
                pipeline.review(store, cfg, platform, c["case_id"], who, "closed_no_action", "A one-off: the person has what they need and nothing in the system should change.")
            else:
                pipeline.review(store, cfg, platform, c["case_id"], who, "confirmed", _agrees(rng, c))
            out["reviewed"] += 1
        except ValueError:
            continue
        util.advance(rng.uniform(120, 900))
    for f in store.select("fixes", {"state": "awaiting_approval"}, order="created_at asc"):
        age_h = (util.now() - util.parse_ts(f["created_at"])).total_seconds() / 3600
        if age_h < rng.uniform(0.5, 26) or rng.random() < max(0.10, away):
            continue
        who = rng.choice(APPROVERS)
        try:
            if rng.random() < 0.07:
                approvals.decide(store, cfg, platform, f["fix_id"], who, "rejected", rng.choice(REJECT))
            else:
                approvals.decide(store, cfg, platform, f["fix_id"], who, "approved", rng.choice(APPROVE))
            out["decided"] += 1
        except (ValueError, RuntimeError):
            continue
        util.advance(rng.uniform(60, 600))
    return out


def _features(store, by: str, **flags) -> None:
    over = setting(store, "features", {}) or {}
    over.update(flags)
    set_setting(store, "features", over, by)
    activity(store, by, "features.changed", "", {k: bool(v) for k, v in flags.items()})


class _FailingSends:
    """The target system is down for a day: every hand-off fails the way a real one would."""

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def send(self, fix, case):
        util.advance(30)
        raise ConnectionError("503 Service Unavailable from the ontology review queue (simulated outage)")


def play(store, cfg, days: int = 60, seed_value: int = 21, log=None) -> dict:
    """Play `days` of history into an empty simulator store. Returns counts. Leaves the clock on real time."""
    from agents.friday import agent as friday
    from core import fixes, health, learning, pipeline
    from intake import pipeline as intake
    from jobs.run import job

    if store.count("turns") or store.count("cases"):
        raise ValueError("the demo history is played into an empty store only")
    say = log or (lambda *_: None)
    rng = random.Random(seed_value)
    real_now = util.now()
    start = (real_now - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    labelled = build()                                   # the labelled scenarios of the last days, as at the real now
    team_of = {p["user"]: p["team"] for p in labelled["directory"]}
    created: set = set()
    _feed(store, "directory", labelled["directory"], created)
    set_setting(store, "sources", {k: {"location": SOURCES[k], "mapping": cfg.get(f"sources.{k}.mapping")} for k in SOURCES}, ADMIN)
    set_setting(store, "sim.expected", labelled["expected"], "fixtures")
    set_setting(store, "budget", {"rerun_spend_cap_per_day": 5000}, ADMIN)
    util.set_clock(start + timedelta(hours=6))
    _features(store, ADMIN, reruns=True, hosted_models=True)

    time_of = {"traces": "request_time", "annotations": "created_at", "audit": "event_time", "table_changes": "event_time"}
    pending = {k: sorted(labelled[k], key=lambda r: r[time_of[k]]) for k in time_of}
    for kind in time_of:        # every source table exists from the first day, as it would in a workspace
        first = pending[kind][:1]
        if first:
            store.create_source(SOURCES[kind], first)
            store._run(f"DELETE FROM {SOURCES[kind]}", [])
            created.add(kind)
    # The labelled scenarios of the last days stay as written: they are the cases the demo is known by.
    recent = {t["trace_id"] for t in labelled["traces"] if t["request_time"] >= util.iso(real_now - timedelta(days=7))}
    drift_days = {int(days * 0.62): 2, int(days * 0.9): 3}      # a Genie One model update undoes some shipped instructions
    stats = {"days": days, "ticks": 0, "reviewed": 0, "decided": 0, "rolled_back": 0, "events": []}
    outage_day, stop_day, outbound_day, strike_day = int(days * 0.72), int(days * 0.48), min(14, days // 4), int(days * 0.8)
    rollback_days = {int(days * 0.55), int(days * 0.86)}
    platform = get_platform(effective(cfg, store), store)

    def tick(at, plat):
        if at > util.now():
            util.set_clock(at)
        upto = util.iso()
        due = {kind: [r for r in pending[kind] if r[col] <= upto] for kind, col in time_of.items()}
        for kind in time_of:
            pending[kind] = pending[kind][len(due[kind]):]
        # Genie One answers with whatever has been fixed by this moment, in the labelled scenarios as in the stream.
        late = _as_answered_then({"traces": [t for t in due["traces"] if t["trace_id"].startswith("tr-")],
                                  "annotations": [a for a in due["annotations"] if a["trace_id"].startswith("tr-")]},
                                 set(setting(store, "sim.fixed", []) or []), team_of, rng, keep=recent)
        kept_t, kept_a = {t["trace_id"] for t in late["traces"]}, {a["annotation_id"] for a in late["annotations"]}
        due["traces"] = [t for t in due["traces"] if not t["trace_id"].startswith("tr-") or t["trace_id"] in kept_t]
        due["annotations"] = [a for a in due["annotations"] if not a["trace_id"].startswith("tr-") or a["annotation_id"] in kept_a]
        for kind in time_of:
            _feed(store, kind, due[kind], created)
        intake.run(store, cfg)
        pipeline.run(store, cfg, plat, workers=1)
        stats["ticks"] += 1

    for d in range(days):
        day_start = start + timedelta(days=d)
        day_end = min(day_start + timedelta(days=1), real_now - timedelta(minutes=20))
        if day_end <= day_start + timedelta(hours=8):
            break
        fixed = set(setting(store, "sim.fixed", []) or [])
        batch = _as_answered_then(_traffic(day_start, day_end, d, days, seed_value, rng), fixed, team_of, rng)
        for kind in ("traces", "annotations"):
            pending[kind] = sorted(pending[kind] + batch[kind], key=lambda r: r[time_of[kind]])
        plat = _FailingSends(platform) if d == outage_day else platform

        if d == outbound_day:
            util.set_clock(max(util.now(), day_start + timedelta(hours=8, minutes=40)))
            _features(store, ADMIN2, outbound=True)
            approvals.release_held(store, cfg, platform)
            for c in store.select("cases", {"state": "prove"}):
                pipeline.carry_on(store, cfg, platform, c["case_id"])
            stats["events"].append(f"day {d}: outbound turned on")

        # Work follows complaints: a worker picks a case up within a quarter of an hour of the thumbs-down.
        marks = sorted({util.parse_ts(a["created_at"]) for a in pending["annotations"] if util.parse_ts(a["created_at"]) < day_end})
        slots, last = [], None
        for m in marks:
            at = m.replace(minute=(m.minute // 15) * 15, second=0, microsecond=0) + timedelta(minutes=15 + rng.uniform(0, 4))
            if last is None or at - last > timedelta(minutes=14):
                slots.append(at)
                last = at
        desk_hours = sorted(rng.sample([9.5, 11, 13.5, 15, 16.5, 18], 3 if day_start.weekday() < 5 else 1))
        desk = [day_start + timedelta(hours=h, minutes=rng.uniform(0, 25)) for h in desk_hours]
        for at in sorted(slots + desk):
            if at >= day_end:
                continue
            tick(at, plat)
            if at in desk:
                if d == stop_day and at == desk[0]:
                    controls.set_stop(store, True, ADMIN2, "Quarterly drill of the stop switch, announced in the operations channel.")
                    stats["events"].append(f"day {d}: stop switch drill")
                done = _staff(store, cfg, plat, rng, d, away=0.8 if d >= days - 4 else 0.0)      # the last days: half the desk is on leave, so queues are open
                stats["reviewed"] += done["reviewed"]
                stats["decided"] += done["decided"]
                if d == stop_day and at == desk[-1] and controls.stopped(store):
                    controls.set_stop(store, False, ADMIN, "Drill complete: nothing left Arbiter while the switch was on.")
                    approvals.release_held(store, cfg, plat)
                pipeline.run(store, cfg, plat, workers=1)
        if d == stop_day and controls.stopped(store):
            controls.set_stop(store, False, ADMIN, "Drill complete: nothing left Arbiter while the switch was on.")

        if d == outage_day + 1:                           # the morning after the outage an admin sends the failed fixes again
            util.set_clock(max(util.now(), day_start + timedelta(hours=8, minutes=5)))
            for f in store.select("fixes", {"state": "failed"}):
                try:
                    approvals.retry_handoff(store, cfg, platform, f["fix_id"], ADMIN)
                except (ValueError, RuntimeError):
                    pass
            pipeline.run(store, cfg, platform, workers=1)
            approvals.alerts_seen(store, ADMIN)
            stats["events"].append(f"day {d}: failed sends retried")
        if d in drift_days:
            util.set_clock(max(util.now(), day_start + timedelta(hours=6, minutes=30)))
            was = sorted(setting(store, "sim.fixed", []) or [])
            lost = rng.sample(was, min(drift_days[d], len(was)))
            if lost:
                set_setting(store, "sim.fixed", [x for x in was if x not in lost], "sim")
                activity(store, "sim", "sim.genie_one_updated", "", {"note": "invented event: a Genie One model update; some shipped instructions no longer take effect", "defects_back": len(lost)})
                stats["events"].append(f"day {d}: Genie One update, {len(lost)} fixed problems came back")
        if d in rollback_days:
            sent = [f for f in store.select("fixes", {"state": ("in", list(approvals.DONE))}, order="created_at asc")
                    if approvals.type_policy(effective(cfg, store), f["type"]).get("undoable") and f["type"] in ("agent_instruction", "ontology_page", "clarification_rule")]
            if sent:
                f = sent[len(sent) // 2]
                util.set_clock(max(util.now(), day_start + timedelta(hours=15, minutes=10)))
                said_yes = {a["approver"] for a in store.select("approvals", {"fix_id": f["fix_id"]})}
                try:
                    approvals.rollback(store, cfg, platform, f["fix_id"], rng.choice([a for a in APPROVERS if a not in said_yes]),
                                       "Two teams reported the new wording changed answers for neighbouring metrics. Rolling back while we look.")
                    stats["rolled_back"] += 1
                except (ValueError, RuntimeError):
                    pass
        if d == strike_day:
            util.set_clock(max(util.now(), day_start + timedelta(hours=10, minutes=30)))
            for n in range(int(friday.CHARTERS.get("strikes_to_suspend", 3))):
                friday.strike(store, None, "hunter", "over_budget", "flagged", {"spent": round(4.6 + n * 0.3, 2), "cap": friday.charter("hunter").get("max_cost")})
            stats["events"].append(f"day {d}: hunter suspended")
        if d == strike_day + 1 and friday.health(store, "hunter")["state"] == "suspended":
            util.set_clock(max(util.now(), day_start + timedelta(hours=9, minutes=15)))
            friday.reinstate(store, "hunter", ADMIN, "The variant set was too wide after the new segments were added. Cap raised in the charter review; reinstated.")

        # The evening and the night: the scheduled jobs, in the order of the bundle.
        night = min(day_start + timedelta(hours=20, minutes=7), day_end)
        util.set_clock(max(util.now(), night))
        tick(util.now(), plat)
        for name in ("watch", "sentinel", "health"):
            job(name, store, cfg)
        if d % 2 == 1 or d >= days - 3:
            for name in ("benchmark", "ledger", "librarian"):
                job(name, store, cfg)
        if d % 7 == 6:
            job("auditor", store, cfg)
        learning.sweep(store, cfg)
        if d >= 6 and d % 3 == 0:
            from core import evals
            evals.nightly(store, effective(cfg, store))
        if d in (int(days * 0.5), int(days * 0.75), days - 4):
            waiting = [p for p in store.select("proposals", {"state": "proposed"}, order="created_at asc")] if _has(store, "proposals") else []
            for i, p in enumerate(waiting[:3]):
                try:
                    learning.decide_proposal(store, cfg, p["proposal_id"], ADMIN if i % 2 == 0 else ADMIN2, i % 3 != 2,
                                             "Scorecard reviewed case by case; no right verdict is lost." if i % 3 != 2 else "The gain rests on four cases from one team. Not enough to change a rule.")
                except (ValueError, RuntimeError, KeyError):
                    pass
        if d % 10 == 0:
            say(f"demo history: day {d + 1} of {days}, {store.count('cases')} cases")
    util.set_clock(None)
    stats.update(cases=store.count("cases"), fixes=store.count("fixes"), turns=store.count("turns"))
    activity(store, "fixtures", "demo.history_played", "", {k: v for k, v in stats.items() if k != "events"})
    return stats


def _has(store, table: str) -> bool:
    try:
        store.count(table)
        return True
    except Exception:
        return False
