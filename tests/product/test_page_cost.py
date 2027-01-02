"""What a page costs, in statements sent and rows read, does not grow with the history behind it. On a warehouse every statement is a
round trip and every row is carried over. ARBITER_DEEP=1 tries a hundred thousand closed cases."""
import random
from datetime import timedelta

from app.backend import guard
from control.people import A1, DEEP, Api
from core import util
from product import stores as made

PAGES = ["/overview", "/cases", "/cases?cause=ai_wrong", "/cases?state=learn", "/ledger", "/regions", "/recalls", "/beliefs", "/inbox", "/desk", "/desk/items", "/ops", "/ops/records", "/board", "/friday", "/learning",
         "/health", "/quality", "/incidents", "/audit", "/search?q=rate", "/changes", "/known-issues/lookup?q=rate"]
AGENTS = ["verifier", "sceptic", "tracer", "lineage"]


def history(s, first, n, rng):
    """`n` cases that were closed months ago, with everything that hangs on a case."""
    at = lambda: util.iso(util.now() - timedelta(days=rng.uniform(100, 700)))      # noqa: E731
    ids = [f"case_{i:07d}" for i in range(first, first + n)]
    rows = {"cases": [{"case_id": c, "state": "learn", "turn_id": f"o{c}", "turn_ids": [f"o{c}"], "domain": "finance", "cause": "ai_wrong", "sub_cause": "wrong_filter", "trigger": "thumbs_down", "opened_at": (t := at()), "updated_at": t, "closed_at": t, "planted": False, "priority": 1.0} for c in ids],
            "verdicts": [{"verdict_id": "v" + c, "case_id": c, "verdict": "ai_wrong", "superseded": False, "created_at": at(), "rule": "r", "confidence": 0.9} for c in ids],
            "scores": [{"turn_id": "o" + c, "satisfaction": 0.5, "scored_at": at()} for c in ids], "signals": [{"turn_id": "o" + c, "thumb": "down", "impact_tier": 2} for c in ids],
            "findings": [{"finding_id": a + c, "case_id": c, "agent": a, "claim": "x", "value": {}, "confidence": 0.9, "cost": 0.1, "created_at": at()} for c in ids for a in AGENTS],
            "beliefs": [{"belief_id": f"{k}{c}", "case_id": c, "step": k, "after": AGENTS[k], "entropy": 2.0 - k, "top": "a", "posterior": {"a": 0.5}, "time": at()} for c in ids for k in range(2)],
            "messages": [{"message_id": f"{k}{c}", "seq": n, "case_id": c, "sender": "friday", "recipient": "rules", "kind": k, "payload": {"steps": 2, "cost": 1, "hold": []}, "time": at()} for c in ids for n, k in enumerate(("dispatch", "handoff"))],
            "activity_log": [{"activity_id": "a" + c, "time": at(), "actor": "verifier", "action": "agent.run", "subject": c, "detail": {}, "cost": 0.1} for c in ids]}
    for table, some in rows.items():
        for j in range(0, len(some), 2000):
            s.insert(table, some[j:j + 2000])


def cost(s) -> dict[str, tuple[int, int]]:
    api, real, n = Api(s), s._run, [0, 0]

    def run(sql, params):
        rows = real(sql, params)
        n[0], n[1] = n[0] + 1, n[1] + len(rows)
        return rows
    s._run, out = run, {}
    try:
        for p in PAGES:
            guard.RATES.buckets.clear()
            s.__dict__.pop("_reached_floor", None)
            n[:] = [0, 0]
            r = api("GET", p, "admin", A1)
            assert r.status_code == 200, (p, r.text)
            out[p] = tuple(n)
    finally:
        s._run = real
        api.close()
    return out


def test_a_page_costs_the_same_however_long_the_history_is():
    s, rng = made.empty(), random.Random(3)
    made.fill(s, 200, rng)
    s.insert("turns_redacted", [{"turn_id": "lone", "time": util.iso(), "domain": "lone", "person_hash": "one", "team": "a"}])          # one verdict is withheld, so every page takes the long way
    s.insert("cases", [{"case_id": "case_lone", "domain": "lone", "state": "learn", "cause": "ai_wrong", "turn_id": "lone", "turn_ids": ["lone"], "opened_at": util.iso(), "planted": False}])
    s.insert("turns_redacted", [{"turn_id": f"f{k}", "time": util.ago(days=800), "domain": "finance", "person_hash": f"first{k}", "team": "a"} for k in range(5)])           # enough people had asked before any of it
    s.max_params, s.max_in = 240, 200           # as in a workspace
    history(s, 1000, 100, rng)
    before = cost(s)
    history(s, 10000, 100_000 if DEEP else 4000, rng)
    after = cost(s)
    grown = {p: (before[p], after[p]) for p in PAGES if after[p][0] > before[p][0] + 2 or after[p][1] > before[p][1] * 1.1 + (5000 if p == "/audit" else 400 if p == "/board" else 60)}          # the lists of the audit page look at the newest 5,000 entries, the board at 80 cases
    assert not grown, grown
    assert max(a[0] for a in after.values()) <= 80 and max(a[1] for p, a in after.items() if p != "/audit") < 3000, after
