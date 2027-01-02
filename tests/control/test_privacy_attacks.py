"""Can anybody on staff find out who was told they were mistaken?

The attacker reads every screen, in every role, before and after a case is settled, with every filter and search, and
puts it all together. Instead of listing clever attacks, each small invented organisation is built twice, the same in
everything but one thing, and every answer of the app is compared byte for byte. What is the same in both worlds
cannot be found out by any way of joining or subtracting the answers.

  small group    fewer than five people had asked about the subject: the case has another verdict in the second world.
  large group    five or more had: the verdict may be read, and somebody else of the group asked the question in the
                 second world, from their own team, channel and conversation. Whoever it is, nothing may differ.

One screen may differ in the second kind: a cell of the beliefs screen appears when a fifth mistaken person joins it. That is
what a floor of five is, and whoever knows about the other four can use it. Every cell shown is held against the
invented truth to have five people in it, and how often a pair of worlds is told apart this way is printed.

The reviewer who is working a case may see it, and a person who has to decide on its fix reads the verdict without who
asked. Everybody else is the attacker here.
"""
import json
import random
import re
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from agents.librarian import agent as librarian
from board.cases import priority
from control.people import DEEP, Api, who
from control.test_authorisation import POLICY
from core import evals, util
from core.config import Config
from core.log import _refused
from core.store import SqliteStore

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
ROLES = ("reviewer", "approver", "governance", "admin", "none")
VERDICTS = {"belief_wrong": (None, "explanation", "You were right to ask. The figure was right: the plan had changed."),
            "data_wrong": (None, "data_incident", "The table was late by nine days."),
            "org_disagrees": (None, "decision_brief", "Two teams use two definitions."),
            "ai_wrong": ("wrong_source", "ontology_page", "Use the certified view.")}
FLOOR = 5
CFG = Config.load()


class Org:
    """One small organisation: who is in which team, who asks about what, and the cases that came of it."""

    def __init__(self, seed, crowd=False):
        """With `crowd`, one or two teams in which many people were mistaken about one subject: small ones hardly ever fill a cell of beliefs."""
        r = self.r = random.Random(seed)
        self.seed = seed
        self.teams = [f"team_{chr(97 + i)}" for i in range(r.randint(1, 2 if crowd else 4))]
        self.people = [{"hash": f"p_{seed % 4096:03x}{i:013x}", "team": r.choice(self.teams), "channel": r.choice(["web", "slack", "teams"])} for i in range(r.randint(8, 24) if crowd else r.randint(3, 26))]
        self.areas = [f"area_{chr(97 + i)}" for i in range(1 if crowd else r.randint(1, 3))]
        self.asks = {a: r.sample(self.people, len(self.people) if crowd else min(len(self.people), r.choice([1, 2, 3, 4, 5, 6, 8, 12]))) for a in self.areas}
        self.turns, self.cases = [], []
        day = lambda d: util.iso(NOW - timedelta(days=d, minutes=r.randrange(1440)))        # noqa: E731
        # Everybody who asks about an area did so once this month, before the cases: this much the attacker knows. Without it,
        # "five people asked this month" would tell whoever knows exactly when each colleague asked something (docs/security.md).
        for a in self.areas:
            for p in self.asks[a]:
                self.turns.append(self._turn(p, a, day(r.randint(26, 28)), r.choice(["up", None])))
        for n in range(r.randint(5, 18) if crowd else r.randint(1, 7)):
            a = r.choice(self.areas)
            early = not crowd and r.random() < 0.25       # some cases are older than most of the group
            t = self._turn(self.asks[a][n % len(self.asks[a])] if crowd else r.choice(self.asks[a]), a, day(70) if early else day(r.randint(3, 25)), "down")
            self.turns.append(t)
            self.cases.append({"n": n, "turn": t, "area": a, "verdict": r.choice(list(VERDICTS)), "state": r.choice(["learn", "learn", "close", "prove", "act", "review"]),
                               "outcome": r.choice([None, "confirmed", "confirmed"]), "fix": r.choice(["handed_off", "handed_off", "rejected", "awaiting_approval"]), "notice": r.random() < 0.4})
        if len(self.cases) > 1 and (crowd or r.random() < 0.6):
            for c in self.cases:            # a shared belief: the case a cell on the beliefs screen is made of
                c["verdict"], c["state"] = "belief_wrong", "learn"

    def _turn(self, p, area, at, thumb):
        n = len(self.turns)
        return {"id": f"turn_{self.seed:06x}{n:04x}", "p": p, "area": area, "time": at, "thumb": thumb, "conv": f"conv_{p['hash'][-4:]}_{n}", "channel": p["channel"],
                "q": f"what was revenue number {n} in {area}"}

    def shape(self):
        """What makes one organisation another, without names and times: who belongs where, who asked, and what came of each case, in order."""
        n = {p["hash"]: i for i, p in enumerate(self.people)}
        return repr(([(p["team"], p["channel"]) for p in self.people], sorted((a, sorted(n[p["hash"]] for p in who)) for a, who in self.asks.items()),
                     [(c["area"], n[c["turn"]["p"]["hash"]], c["verdict"], c["state"], c["outcome"], c["fix"], c["notice"], self.reached(c)) for c in self.cases]))

    def reached(self, case):
        """How many people had asked about this area when the case was opened."""
        return len({t["p"]["hash"] for t in self.turns if t["area"] == case["area"] and t["time"] <= case["turn"]["time"]})

    def store(self, blob, settled=True, target=None):
        """The organisation as tables. Before `target` is settled, its case is still being looked into."""
        s = SqliteStore(":memory:")
        s._db.deserialize(blob)
        s._db.row_factory = sqlite3.Row
        rows = {k: [] for k in ("turns", "turns_redacted", "signals", "scores", "cases", "verdicts", "fixes", "findings", "recalls", "approvals", "activity_log", "eval_set", "beliefs", "messages", "precedents", "memory", "staff_notes")}
        log = lambda n, at, actor, action, subject, detail: rows["activity_log"].append(                               # noqa: E731
            {"activity_id": f"act_{self.seed:04x}{n:08x}", "time": at, "actor": actor, "action": action, "subject": subject, "detail": detail, "cost": 0.0})
        for t in self.turns:
            base = {"turn_id": t["id"], "time": t["time"], "conversation_id": t["conv"], "channel": t["channel"], "person_hash": t["p"]["hash"], "team": t["p"]["team"], "question": t["q"],
                    "answer": "It was 5.", "agent": "genie", "status": "ok", "pattern_key": t["q"], "cited_assets": ["main.x.y"]}
            rows["turns"].append({**base, "sql": "SELECT 5"})
            rows["turns_redacted"].append({**base, "domain": t["area"]})
            rows["signals"].append({"turn_id": t["id"], "thumb": t["thumb"]})
            rows["scores"].append({"turn_id": t["id"], "satisfaction": 0.2 if t["thumb"] == "down" else 0.9})
        learned = {}
        for c in self.cases:
            t, cid = c["turn"], f"case_{self.seed % 65536:04x}{c['n']:08x}"
            c["id"] = cid
            done = settled or c is not target
            sub, ftype, text = VERDICTS[c["verdict"]]
            at = lambda m, t=t: util.iso(util.parse_ts(t["time"]) + timedelta(minutes=m))                                  # noqa: E731
            state = c["state"] if done else "investigate"
            watched = ftype == "ontology_page" and c["fix"] == "handed_off"         # a change that can be proven is watched for two weeks: its case waits, and nothing else does
            if watched and state in ("learn", "close"):
                state = "prove"
            rows["cases"].append({"case_id": cid, "trigger": "thumbs_down", "state": state, "turn_id": t["id"], "turn_ids": [t["id"]], "pattern_key": t["q"], "domain": c["area"], "assets": ["main.x.y"],
                                  "cause": c["verdict"] if done else None, "sub_cause": sub if done else None, "reach": 2, "impact": 1, "owner": "data team", "planted": False, "reopened": 0,
                                  "priority": priority(c["verdict"], 2, 1, 1) if done else 1.0, "confidence": 0.9 if done else None, "search": t["q"], "opened_at": at(2), "updated_at": at(9),
                                  "closed_at": at(9) if state in ("learn", "close") else None})
            log(c["n"] * 100, at(2), "intake", "case.opened", cid, {"trigger": "thumbs_down", "turn_id": t["id"]})
            rows["findings"].append({"finding_id": f"fnd_{cid[5:]}", "case_id": cid, "agent": "verifier", "claim": "recomputed", "value": {"verdict": c["verdict"]} if done else {}, "created_at": at(3)})
            if not done:
                continue
            log(c["n"] * 100 + 1, at(5), "diagnoser", "verdict.issued", cid, {"verdict": c["verdict"], "sub_cause": sub, "confidence": 0.9})
            rows["verdicts"].append({"verdict_id": f"vrd_{cid[5:]}", "case_id": cid, "verdict": c["verdict"], "sub_cause": sub, "confidence": 0.9, "rule": f"rule_{c['verdict']}", "superseded": False,
                                     "created_at": at(5), "reviewer": "rev.x@example.invalid" if c["outcome"] else None, "review_outcome": c["outcome"], "reviewed_at": at(6) if c["outcome"] else None})
            fid = f"fix_{cid[5:]}"
            decided = c["fix"] != "awaiting_approval"
            # Every kind of verdict but "you were mistaken" has two drafts, the fix and the reply to the person; and each row is as full as the real one.
            for k, (kind, words) in enumerate([(ftype, text)] + ([("reply", "Your answer was wrong: it is mended.")] if ftype != "explanation" else [])):
                fix, note, gone = fid if not k else f"fix_{k}{cid[6:]}", f"note_{k}{self.seed % 65536:04x}{c['n']:07x}", c["fix"] == "handed_off"
                if decided:
                    rows["staff_notes"].append({"note_id": note, "subject": fix, "author": "app.x@example.invalid", "text": f"Read and found right: {words}", "digest": "d", "erased": False, "created_at": at(7)})
                sure = watched and not k
                rows["fixes"].append({"fix_id": fix, "case_id": cid, "type": kind, "target": "main.x.y" if kind != "explanation" and not k else "asker", "title": f"{kind.replace('_', ' ')}: {words[:20]}", "draft": words,
                                      "state": "watching" if sure else c["fix"], "mode": "manual", "approver": "app.x@example.invalid" if decided else None, "reason": note if decided else None,
                                      "decision_token": f"apr_{k}{cid[6:]}" if decided else None, "cause": c["verdict"], "handoff_ref": f"sim:{kind}:{fix}" if gone else None, "undo": {"page": fix} if sure else {},
                                      "watch_until": at(8 + 14 * 1440) if sure else None, "watch_result": {"helped": True} if sure else None,
                                      "created_at": at(6), "decided_at": at(7) if decided else None, "handed_off_at": at(8) if gone else None})
                log(c["n"] * 100 + 20 + 4 * k, at(6), "desk", "fix.submitted", fix, {"type": kind, "mode": "manual"})
                if decided:
                    rows["approvals"].append({"approval_id": f"apr_{k}{cid[6:]}", "fix_id": fix, "case_id": cid, "decision": "approved" if gone else "rejected", "mode": "manual",
                                              "approver": "app.x@example.invalid", "reason": note, "shown": {"type": kind}, "time": at(7)})
                    log(c["n"] * 100 + 21 + 4 * k, at(7), "app.x@example.invalid", "fix.approved" if gone else "fix.rejected", fix, {"type": kind, "reason": note})
                if gone:
                    log(c["n"] * 100 + 22 + 4 * k, at(8), "outbound", "fix.sent", fix, {"ref": f"sim:{kind}:{fix}", "undo": {}})
            rows["eval_set"].append({"item_id": f"evl_{cid[5:]}", "case_id": cid, "label": c["verdict"], "source": "review", "domain": c["area"], "frozen_at": at(9), "findings": [], "precedents": [], "causes": [], "strength": "reviewer"})
            rows["beliefs"].append({"belief_id": f"blf_{cid[5:]}", "case_id": cid, "step": 1, "top": c["verdict"], "posterior": {c["verdict"]: 0.9}, "entropy": 0.3, "time": at(4)})
            rows["messages"].append({"message_id": f"msg_{cid[5:]}", "case_id": cid, "sender": "diagnoser", "recipient": "board", "kind": "claim", "payload": {"verdict": c["verdict"]}, "seq": 1, "time": at(4), "confidence": 0.9, "cost": 0.0})
            rows["precedents"].append({"precedent_id": f"pre_{cid[5:]}", "pattern_key": t["q"], "domain": c["area"], "verdict": c["verdict"], "sub_cause": sub, "cases": [cid], "case_count": 1,
                                       "binding": False, "state": "active", "last_seen": at(9), "decided_at": at(9)})
            truth = {"belief_wrong": "belief_wrong", "data_wrong": "data_wrong", "org_disagrees": "org_disagrees"}.get(c["verdict"], "wrong_source")
            rows["memory"].append({"memory_id": f"mem_{cid[5:]}", "kind": "absorbed", "scope": cid, "value": {"truth": truth, "domain": c["area"], "outcomes": {}, "agents": {}}, "weight": 1.0, "updated_at": at(9)})
            for scope in (c["area"], "*"):
                learned.setdefault(scope, {})
                learned[scope][truth] = learned[scope].get(truth, 0) + 1
            if c["notice"] and c["verdict"] in ("ai_wrong", "data_wrong"):         # only an answer that was wrong is taken back
                rows["recalls"].append({"recall_id": f"rcl_{cid[5:]}", "case_id": cid, "turn_id": t["id"], "person_hash": t["p"]["hash"], "impact_tier": 1, "state": "awaiting_signoff",
                                        "wrong_value": 5.0, "corrected_value": 6.0, "created_at": at(8)})
        for scope, counts in learned.items():
            rows["memory"].append({"memory_id": f"mem_{scope}", "kind": "prior", "scope": scope, "value": counts, "weight": float(sum(counts.values())), "updated_at": util.iso(NOW)})
        for table, new in rows.items():
            if new:
                s.insert(table, new)
        librarian.run(s, CFG)           # the morning digest and the patterns, made by the real job
        evals.nightly(s, CFG)           # and the scores over the labelled cases
        return s


# Every screen that needs no id, from the table of routes. A new one is attacked without anybody adding it here.
SCREENS = sorted(p.removeprefix("/api") for (m, p), _ in POLICY.items() if m == "GET" and "{" not in p and p not in ("/api/known-issues/lookup", "/api/audit/export"))
ASKED = [f"/cases?cause={v}" for v in VERDICTS] + ["/cases?state=learn", "/cases?page_size=1", "/cases?page_size=1&page=2", "/cases?q=revenue", "/recalls?page_size=200", "/audit?page_size=200", "/audit?action=fix.",
                                                   "/audit?action=verdict"] + \
    [f"/search?q={w}&limit=20" for w in ("explanation", "belief", "figure+was+right", "data+incident", "late+by", "revenue", "fix_")] + \
    [f"/audit?q={w}" for w in ("belief_wrong", "explanation", "data_wrong", "ontology_page")] + ["/audit/export?format=jsonl", "/audit/export?format=csv&q=belief_wrong", "/audit/export?format=csv&q=data"]
MOVING = re.compile(r'"(?:as_of|ms|checked_at|generated_at|computed_at|uptime\w*|latency\w*|elapsed\w*)":[^,}]+')


_portal = []


def read_all(store, roles, cases):
    """Everything these roles are shown: {(role, path): text}."""
    from app.backend import guard
    api, out, case_ids = Api(store), {}, [c["id"] for c in cases]
    api.http.portal = _portal[-1]
    try:
        for role in roles:
            guard.RATES.buckets.clear()
            for path in SCREENS + ASKED + [f"/cases/{c}" for c in case_ids] + [f"/cases/{c}/investigation" for c in case_ids] + [f"/search?q={c}" for c in case_ids[:2]] + \
                    [f"/known-issues/lookup?q={c['turn']['q']}" for c in cases]:
                r = api.http.get("/api" + path, headers=who(role))
                assert r.status_code < 500, (role, path)
                if role == "admin" and path in ("/audit", "/ops"):
                    continue                            # the admin's own reading is logged as they read; read through the same screens by governance
                out[(role, path)] = f"{r.status_code} " + MOVING.sub("", r.text)
    finally:
        api.close()
    return out


@pytest.fixture(scope="module", autouse=True)
def one_event_loop():
    """Starting an event loop for each request takes longer than the request, and there are very many of them."""
    from anyio.from_thread import start_blocking_portal
    with start_blocking_portal() as portal:
        _portal.append(portal)
        yield


@pytest.fixture(scope="module")
def blob():
    s = SqliteStore(":memory:")
    s.ensure_schema()
    return s._db.serialize()


@pytest.fixture(autouse=True)
def still_clock(monkeypatch):
    monkeypatch.setattr(util, "_NOW_OVERRIDE", NOW)
    count = {}

    def new_id(prefix):                 # ids that Arbiter makes while it is read (its own log lines) must not differ by chance
        count[prefix] = count.get(prefix, 0) + 1
        return f"{prefix}_{count[prefix]:012x}"
    monkeypatch.setattr(util, "new_id", new_id)
    return count


def view(org, blob, roles, target, count):
    """Everything seen before the case is settled and after it."""
    out = {}
    for settled in (False, True):
        count.clear()
        _refused.clear()
        s = org.store(blob, settled, target)
        out.update({(settled, *k): v for k, v in read_all(s, roles, org.cases).items()})
        s._db.close()
    return out


def differs(a, b):
    return [k for k in a if a[k] != b.get(k)]


def roles_against(case, small):
    """Everybody but the people whose work it is to know: the reviewer of a case in review, and, for a small group, whoever decides on its waiting fix."""
    out = [r for r in ROLES if not (case["state"] == "review" and r in ("reviewer", "admin"))]           # an admin holds every role in the simulator
    return [r for r in out if not (small and case["fix"] == "awaiting_approval" and r in ("approver", "admin"))]


def cells_hold_five(org, seen, target):
    """Every cell that was shown names five different people who, in the invented truth, were told they were mistaken."""
    for (settled, _role, path), text in seen.items():
        if path == "/beliefs" and text.startswith("200 "):
            for cell in json.loads(text[4:])["cells"]:
                held = {c["turn"]["p"]["hash"] for c in org.cases if c["verdict"] == "belief_wrong" and c["area"] == cell["topic"] and c["turn"]["p"]["team"] == cell["team"]
                        and (settled or c is not target)}
                assert len(held) >= FLOOR and cell["people"] <= len(held), (org.seed, cell, len(held))


def attack(seed, blob, count, crowd=False):
    """One organisation, one target. Returns (kind, what differed). The kind is "crossed" when a cell of five came or went and nothing else did."""
    org = Org(seed, crowd)
    r = random.Random(seed * 7 + 1)
    target = r.choice([c for c in org.cases if c["verdict"] == "belief_wrong"] or org.cases)
    small = org.reached(target) < FLOOR
    other = theirs = None
    if not small:
        # Where the other person also holds a belief of this area, the two change places; else they simply asked instead.
        other = r.choice([p for p in org.asks[target["area"]] if p["hash"] != target["turn"]["p"]["hash"]])
        theirs = next((c for c in org.cases if c is not target and c["area"] == target["area"] and c["turn"]["p"]["hash"] == other["hash"]), None)
    roles = [x for x in roles_against(target, small) if not theirs or x in roles_against(theirs, small)]       # who works on either case may see it
    roles = r.sample(roles, 1) if not DEEP or seed % 10 else roles           # one role for most, all of them together for every tenth
    one = view(org, blob, roles, target, count)
    cells_hold_five(org, one, target)
    if small:
        target["verdict"] = r.choice([v for v in VERDICTS if v != target["verdict"]])
        two = view(org, blob, roles, target, count)
        cells_hold_five(org, two, target)
        return "small", differs(one, two)
    t, asker = target["turn"], target["turn"]["p"]
    mine = [(t, other)] + ([(theirs["turn"], asker)] if theirs else [])
    for turn, p in mine:
        turn.update(p=p, channel=p["channel"], conv=f"conv_{p['hash'][-4:]}_x")
    two = view(org, blob, roles, target, count)
    cells_hold_five(org, two, target)
    diff = differs(one, two)
    return ("crossed", []) if diff and {k[2] for k in diff} == {"/beliefs"} else ("large", diff)


def test_two_worlds_that_differ_in_who_was_mistaken_look_the_same(blob, still_clock):
    n = 2000 if DEEP else 40
    kinds, found = {"small": 0, "large": 0, "crossed": 0}, []
    for seed in range(1, n + 1):
        kind, diff = attack(seed, blob, still_clock)
        kinds[kind] += 1
        if diff:
            found.append((seed, kind, sorted({(k[1], k[2]) for k in diff})[:6]))
    print(f"\n{n} organisations: {kinds['small']} small groups, {kinds['large'] + kinds['crossed']} large; {len(SCREENS) + len(ASKED)} questions and three per case, before and after; {len(found)} told apart; {kinds['crossed']} by a cell of five that came or went; {len({Org(seed).shape() for seed in range(1, n + 1)})} different organisations")
    assert not found, found[:12]


def test_a_crowd_gives_away_no_more_than_a_cell_of_five(blob, still_clock):
    """Where cells of beliefs are shown, another asker may bring one or take one away. No other screen says so."""
    n = 200 if DEEP else 10
    ends = [attack(seed, blob, still_clock, crowd=True) for seed in range(1, n + 1)]
    crossed = sum(kind == "crossed" for kind, _ in ends)
    print(f"\n{n} crowded organisations: {crossed} told apart by the beliefs screen, {sum(bool(d) for _, d in ends)} by any other; {len({Org(s, True).shape() for s in range(1, n + 1)})} different organisations")
    assert not [d for _, d in ends if d]
    assert 0 < crossed < n          # the screen was full enough to change, and mostly did not


def test_the_comparison_finds_a_leak_that_is_there(blob, still_clock, monkeypatch):
    """With the gate taken away the same comparison tells most worlds apart: it can see what it is looking for."""
    from core import privacy
    monkeypatch.setattr(privacy.Gate, "apply", lambda self, answer, notes=True: answer)
    monkeypatch.setattr(privacy.Gate, "small", lambda self, case_id: False)
    told = [s for s in range(1, 13) if attack(s, blob, still_clock)[1]]
    assert len(told) >= 9, told


def test_a_cell_of_beliefs_never_shows_a_change_of_one(blob, still_clock):
    """Counting before and after one case closes: the numbers on the beliefs screen move by whole groups or not at all."""
    from app.backend import guard
    n, seen = 200 if DEEP else 25, 0
    for seed in range(1, n):
        org = Org(seed, crowd=True)
        for settled in (False, True):
            guard.RATES.buckets.clear()
            s = org.store(blob, settled, org.cases[0])
            api = Api(s)
            try:
                got = api("GET", "/beliefs", "governance")
            finally:
                api.close()
            assert got.status_code == 200, got.text
            out = got.json()
            assert out["hidden_small_groups"] is None
            for cell in out["cells"]:
                seen += 1
                assert cell["people"] >= FLOOR and all(cell[k] % FLOOR == 0 for k in ("people", "count", "confirmed"))
    print(f"\n{n - 1} crowded organisations, before and after: {seen} cells shown")
    assert seen >= n                # full enough to show something
