"""Invented traces, thumbs, audit events and table changes, shaped like real ones.

Every thumbs-down carries, in a separate answer key, the verdict a careful human
would reach. Arbiter never sees that key; the exit tests compare against it.
"""
from __future__ import annotations

import random
from datetime import timedelta

from core import util
from fixtures import world as W

SCENARIOS = [  # (label, metric, window, segment, team, hours ago, follow-up remark)
    ("D1", "net_revenue", "last_quarter", None, "finance", 30, "That is too high, I expected about 13,000,000."),
    ("D1", "net_revenue", "last_year", None, "sales", 52, None),
    ("D1", "net_revenue", "last_quarter", "north", "sales", 75, None),
    ("D2", "denial_rate", "last_month", None, "clinical_ops", 20, None),
    ("D2", "denial_rate", "last_quarter", "hmo", "actuarial", 99, "This should be lower than that."),
    ("D3", "active_members", "ytd", None, "actuarial", 44, None),
    ("D3", "active_members", "ytd", "hmo", "finance", 120, None),
    ("D4", "claims_paid", "last_month", "ppo", "clinical_ops", 26, None),
    ("D4", "claims_paid", "last_quarter", "ppo", "finance", 140, None),
    ("D5", "readmission_rate", "last_month", None, "clinical_ops", 18, "That seems too high."),
    ("D5", "readmission_rate", "last_quarter", "east", "clinical_ops", 80, None),
    ("D6", "?revenue", "last_month", None, "sales", 36, "I meant net revenue, that number is too high."),
    ("D7", "rx_fill_count", "last_month", None, "marketing", 60, None),
    ("D8", "avg_cost_per_claim", "last_year", None, "finance", 15, None),
    ("S1", "claims_paid", "last_month", None, "clinical_ops", 22, "That is too low, yesterday's batch is missing."),
    ("S1", "claims_paid", "last_quarter", "hmo", "finance", 70, None),
    ("S2", "member_churn", "last_month", None, "actuarial", 44, None),
    ("S2", "member_churn", "last_quarter", None, "sales", 50, None),
    ("B1", "avg_length_of_stay", "last_month", None, "clinical_ops", 28, "That seems too low, I expected around 6.2 days."),
    ("B1", "avg_length_of_stay", "last_quarter", "west", "finance", 110, "Should be higher than that, closer to 6."),
    ("B2", "gross_revenue", "last_month", None, "sales", 64, "That looks too high to me."),
    ("U1", "provider_satisfaction", "last_month", None, "clinical_ops", 90, None),
    ("N1", "rx_fill_count", "last_quarter", None, "sales", 33, None),
]
CONTESTED_RUNS = [("last_month", 5, 4, 48), ("last_quarter", 3, 3, 100)]   # window, ups by marketing, downs by finance, hours ago
RECALL_SEEDS = [  # wrong answers nobody rated down: (metric, window, segment, team, days ago, what followed)
    ("net_revenue", "last_quarter", None, "sales", 12, "share"),
    ("net_revenue", "last_quarter", None, "finance", 9, "schedule"),
    ("net_revenue", "last_year", None, "marketing", 16, "notify"),
    ("net_revenue", "last_quarter", "north", "sales", 14, "follow"),
    ("net_revenue", "last_quarter", "south", "finance", 11, "artifact"),
    ("net_revenue", "last_year", None, "sales", 19, None),
]
CHANNELS = ["web", "web", "web", "teams", "slack", "mcp"]
SQL_TOOL = {"name": "execute_sql", "type": "tool"}


def build(seed: int = 7, days: int = 30) -> dict:
    rng = random.Random(seed)
    now = util.now()
    people = W.people()
    by_team: dict[str, list[str]] = {}
    for person, team in people:
        by_team.setdefault(team, []).append(person)
    out = {"traces": [], "annotations": [], "audit": [], "table_changes": [], "expected": {},
           "directory": [{"user": p, "team": t} for p, t in people]}
    n = {"t": 0, "c": 0, "a": 0}

    def turn(person, team, when, question, conv=None, tools=None, canned=None, cancelled=False):
        n["t"] += 1
        a = canned or W.genie_answer(question, team)
        calls = list(tools or [])
        if a.get("cited"):
            calls.insert(0, dict(SQL_TOOL, arguments={"statement": f"SELECT ... FROM {a['cited'][0]}"}))
        if a.get("clarifying"):
            calls.append({"name": "ask_user", "type": "tool", "arguments": {}})
        if conv is None:
            n["c"] += 1
            conv = f"conv-{n['c']:05d}"
        tid = f"tr-{n['t']:06d}"
        out["traces"].append({
            "trace_id": tid, "request_time": util.iso(when), "conversation_id": conv, "user": person,
            "channel": rng.choice(CHANNELS), "request": {"question": question},
            "response": {"answer": "" if cancelled else a["text"]}, "cited_assets": a.get("cited", []),
            "status": "cancelled" if cancelled else a["status"], "error": a.get("error"),
            "duration_ms": int(120000 if a.get("error", "") and "TIMEOUT" in a["error"] else rng.uniform(1800, 14000)),
            "tool_calls": calls, "agent": a.get("agent"),
            "sql": f"SELECT ... FROM {a['cited'][0]}" if a.get("agent") and a.get("cited") else None})
        return tid, conv, a

    def thumb(tid, person, when, value):
        n["a"] += 1
        out["annotations"].append({"annotation_id": f"an-{n['a']:06d}", "trace_id": tid, "user": person,
                                   "value": value, "created_at": util.iso(when)})

    def followed(kind, person, team, when, conv):
        if kind == "share":
            out["audit"].append({"event_time": util.iso(when), "action_name": "genieOneShareConversation",
                                 "user": person, "request_params": {"conversation_id": conv}})
        elif kind in ("schedule", "artifact", "notify"):
            tool = {"schedule": "schedule_task", "artifact": "create_dashboard", "notify": "send_notification"}[kind]
            text = {"schedule": "Send me this every Monday morning", "artifact": "Turn this into a dashboard",
                    "notify": "Post this number to the leadership channel"}[kind]
            turn(person, team, when, text, conv, tools=[{"name": tool, "type": "tool", "arguments": {}}],
                 canned=dict(text="Done.", cited=[], status="ok"))
        elif kind == "follow":
            turn(person, team, when, W.phrase("gross_revenue", "last_month"), conv)
            turn(person, team, when + timedelta(minutes=2), W.phrase("net_revenue", "last_month", "north"), conv)

    # -- background traffic ----------------------------------------------------
    names = [m for m in W.METRICS if m != "provider_satisfaction"]
    weights = [6, 3, 5, 3, 1, 2, 5, 2, 3, 2, 3, 2]
    for day in range(days, -1, -1):
        for _ in range(rng.randint(14, 22)):
            person, team = rng.choice(people)
            when = now - timedelta(days=day, minutes=rng.uniform(0, 1380)) if day else now - timedelta(minutes=rng.uniform(30, 600))
            metric = rng.choices(names, weights)[0]
            window = rng.choice(list(W.WINDOWS))
            segment = rng.choice(W.METRICS[metric]["seg"]) if rng.random() < 0.35 else None
            q = W.phrase(metric, window, segment, rng.randrange(5))
            if rng.random() < 0.03:
                q += " for member MRN 4482913 (jane.roe@example.invalid)"
            if rng.random() < 0.025:
                turn(person, team, when, q, cancelled=True)
                continue
            tid, conv, a = turn(person, team, when, q)
            p = W.parse(q)
            verdict, sub = W.expected_verdict(p, team)
            wrong = verdict == "ai_wrong"
            r = rng.random()
            if wrong and r < 0.22:
                thumb(tid, person, when + timedelta(minutes=1), "thumbs_down")
                out["expected"][tid] = {"verdict": verdict, "sub_cause": sub, "scenario": "background"}
            elif verdict == "unresolved" and r < 0.012:
                thumb(tid, person, when + timedelta(minutes=1), "thumbs_down")
                out["expected"][tid] = {"verdict": "unresolved", "sub_cause": None, "scenario": "noise"}
            elif not wrong and verdict != "data_wrong" and metric != W.CONTESTED and r > 0.7:
                thumb(tid, person, when + timedelta(minutes=1), "thumbs_up")
            if wrong and a["status"] == "ok" and rng.random() < 0.25:
                turn(person, team, when + timedelta(minutes=2), W.phrase(metric, window, segment, rng.randrange(5)), conv)
            r = rng.random()
            if a["status"] == "ok":
                kind = "share" if r < 0.10 else "schedule" if r < 0.15 else "artifact" if r < 0.19 else "notify" if r < 0.22 else "follow" if r < 0.36 else None
                if kind:
                    followed(kind, person, team, when + timedelta(minutes=4), conv)

    # -- labelled thumbs-down of the last week ---------------------------------------
    used: dict[str, int] = {}
    for label, metric, window, segment, team, hours, remark in SCENARIOS:
        i = used.get(team, 0)
        used[team] = i + 1
        person = by_team[team][i % len(by_team[team])]
        when = now - timedelta(hours=hours)
        q = W.phrase(metric, window, segment)
        tid, conv, _ = turn(person, team, when, q)
        if label in ("D1", "B1") and segment is None:
            thumb(tid, person, when + timedelta(seconds=40), "thumbs_up")       # changed their mind: one row per change
        thumb(tid, person, when + timedelta(minutes=1), "thumbs_down")
        verdict, sub = W.expected_verdict(W.parse(q), team)
        out["expected"][tid] = {"verdict": verdict, "sub_cause": sub, "scenario": label}
        if remark:
            turn(person, team, when + timedelta(minutes=2), remark, conv,
                 canned=dict(text="I computed this from the cited source for the period you asked about.", cited=[], status="ok"))

    for window, ups, downs, hours in CONTESTED_RUNS:
        q = W.phrase(W.CONTESTED, window)
        for i in range(ups):
            when = now - timedelta(hours=hours + i * 3)
            tid, _, _ = turn(by_team["marketing"][i], "marketing", when, q)
            thumb(tid, by_team["marketing"][i], when + timedelta(minutes=1), "thumbs_up")
        for i in range(downs):
            when = now - timedelta(hours=hours - 4 - i * 2)
            tid, _, _ = turn(by_team["finance"][i + 3], "finance", when, q)
            thumb(tid, by_team["finance"][i + 3], when + timedelta(minutes=1), "thumbs_down")
            out["expected"][tid] = {"verdict": "org_disagrees", "sub_cause": None, "scenario": "O1"}

    # -- wrong answers nobody complained about, already used ------------------------
    for i, (metric, window, segment, team, days_ago, kind) in enumerate(RECALL_SEEDS):
        person = by_team[team][-1 - (i % 2)]
        when = now - timedelta(days=days_ago, hours=3)
        tid, conv, _ = turn(person, team, when, W.phrase(metric, window, segment, i))
        if kind:
            followed(kind, person, team, when + timedelta(minutes=5), conv)

    # -- table changes the Sentinel can see -----------------------------------------
    out["table_changes"] = [
        {"asset": W.CHANGED_ASSET, "event_time": util.iso(now - timedelta(hours=W.CHANGED_HOURS_AGO)), "change_type": "schema_change", "detail": "column plan_code replaced"},
        {"asset": W.STALE_ASSET, "event_time": util.iso(now - timedelta(hours=W.ASSETS[W.STALE_ASSET]["age_h"])), "change_type": "pipeline_failure", "detail": "daily load failed"},
        {"asset": "main.finance.revenue_certified", "event_time": util.iso(now - timedelta(hours=6)), "change_type": "data_update", "detail": "daily refresh"},
    ]
    out["traces"].sort(key=lambda r: r["request_time"])
    return out


SOURCES = {"traces": "src_genie_one_traces", "annotations": "src_genie_one_annotations",
           "audit": "src_audit_logs", "table_changes": "src_table_changes", "directory": "src_directory"}


def seed(store, cfg, by: str = "fixtures", seed_value: int = 7, attach: bool = True) -> dict:
    """Load the invented source tables into a local store and attach them."""
    from core.log import set_setting
    data = build(seed_value)
    for kind, name in SOURCES.items():
        store.create_source(name, data[kind])
    if attach:
        sources = {k: {"location": SOURCES[k], "mapping": cfg.get(f"sources.{k}.mapping")} for k in SOURCES}
        set_setting(store, "sources", sources, by)
    set_setting(store, "sim.expected", data["expected"], by)
    return data
