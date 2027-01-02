"""Marked words are put into every field somebody can write, and looked for everywhere Arbiter writes, shows or sends.

Two kinds. A marked identifier (a name, a record number, an address) may stand in the restricted tables only. A marked
ordinary word, which redaction rightly leaves alone, shows how far a question travels: after the person is erased it
may stand nowhere at all.
"""
import json

import pytest

from board.schema import RESTRICTED, TABLES
from control.people import A1, A2, APP, GOV, REV, REV2, WHY, Api, waiting
from core import approvals, controls, erasure, log, privacy

PERSON = "canary.person@example.invalid"
WORD = "zyxnoodle"
FIELDS = ("question", "answer", "sql", "error", "status", "agent", "channel", "tool", "conversation", "change", "reason", "note", "ruling", "review", "hold", "proposal", "filter", "key")


def mark(n, field):
    """A name, a record number and an address that stand for one field of one row and nothing else."""
    k = FIELDS.index(field)
    name = "Zeb" + "bcdfghjklmnprstvwx"[k] + "olin Quack" + "bcdfghjklmnprstvwxz"[n] + "ington"
    return {"name": name, "mrn": f"8{k:02d}{n:02d}7731", "mail": f"canary.{field}.{n}@example.invalid"}


def words(n, field):
    m = mark(n, field)
    return f"patient {m['name']}, MRN {m['mrn']}, {m['mail']}"


def hits(text, only=None):
    """Which marks stand in a text."""
    low = text.lower()
    found = {m.group(0) for m in __import__("re").finditer(r"quack[a-z]ington|8\d{4}7731|canary\.[a-z]+(?:\.\d+)?@", low)}
    return sorted(found | ({WORD} if WORD in low else set())) if only is None else sorted(x for x in found if only in x)


class Marked:
    """A workspace in which one person's questions carry marks in every field, worked through to the end."""

    def __init__(self):
        from core import benchmark, pipeline
        from core.config import Config
        from core.platform import get_platform
        from core.store import SqliteStore
        from fixtures.generate import seed
        from intake import pipeline as intake
        self.base, self.store = Config.load(), SqliteStore(":memory:")
        s = self.store
        s.ensure_schema()
        data = seed(s, self.base)
        taken, self.traces = set(), []
        # One question of each invented scenario, so that every kind of verdict and fix is written about a marked question.
        for turn, e in data["expected"].items():
            if e["scenario"] not in taken and len(self.traces) < 19:
                row = s._run("SELECT * FROM src_genie_one_traces WHERE trace_id = ?", [turn])
                if row:
                    taken.add(e["scenario"])
                    self.traces.append(row[0])
        for n, r in enumerate(self.traces):
            q, a = json.loads(r["request"]), json.loads(r["response"])
            q["question"] += f" for {words(n, 'question')} {WORD}{n}"
            a["answer"] = (a.get("answer") or "") + f" For {words(n, 'answer')} {WORD}{n}"
            sql = (r["sql"] or "SELECT 1") + f"\n-- asked for {words(n, 'sql')} {WORD}{n}\n AND member_name = '{mark(n, 'sql')['name']}' AND mrn = '{mark(n, 'sql')['mrn']}'"
            tools = [{"name": "execute_sql", "type": "tool", "arguments": {"statement": f"SELECT 1 -- {words(n, 'tool')} {WORD}{n}"}}]
            s._run("UPDATE src_genie_one_traces SET user = ?, request = ?, response = ?, sql = ?, tool_calls = ?, error = ? WHERE trace_id = ?",
                   [PERSON, json.dumps(q), json.dumps(a), sql, json.dumps(tools), f"failed for {words(n, 'error')} {WORD}{n}" if n % 3 == 0 else r["error"], r["trace_id"]])
            s._run("UPDATE src_genie_one_annotations SET user = ? WHERE trace_id = ?", [PERSON, r["trace_id"]])
        s._run("UPDATE src_directory SET user = ? WHERE user = (SELECT user FROM src_directory LIMIT 1)", [PERSON])
        intake.run(s, self.base)
        log.set_setting(s, "features", {"reruns": True, "hosted_models": True, "outbound": True}, "test")
        log.set_setting(s, "budget", {"rerun_spend_cap_per_day": 5000}, "test")
        self.prompts, self.sent = [], []
        cls = type(get_platform(self.base, s))
        self.undo = [(cls, "complete", cls.complete), (cls, "send", cls.send)]
        real_complete, real_send, me = cls.complete, cls.send, self

        def complete(self, prompt, *a, **kw):
            me.prompts.append(str(prompt))
            return real_complete(self, prompt, *a, **kw)

        def send(self, fix, case):
            me.sent.append(json.dumps(fix, default=str))
            return real_send(self, fix, case)
        cls.complete, cls.send = complete, send
        self.platform = get_platform(self.base, s)
        benchmark.harvest(s, self.base, self.platform)
        pipeline.run(s, self.base, self.platform)
        self.cases = [c["case_id"] for c in s.select("cases") if {r["trace_id"] for r in self.traces} & set(c["turn_ids"] or [])]
        self.api = Api(s)
        self._staff()

    def _staff(self):
        """Every box a person on staff can type in gets a mark of its own."""
        api, s = self.api, self.store
        ok = lambda r: (r.status_code in (200, 202) or pytest.fail(f"{r.request.url.path} {r.status_code} {r.text[:300]}")) and r         # noqa: E731
        typed = lambda n, field: f"Decided after a call: {words(n, field)}."                                      # noqa: E731
        ok(api("PUT", "/admin/features", "admin", A1, {"flags": {"auto_mode": True}, "reason": typed(1, "reason")}))
        ok(api("PUT", "/admin/gate", "admin", A1, {"reviewed_by": "The compliance owner"}))
        for n, case in enumerate(c for c in self.cases if s.get("cases", c)["state"] == "review"):
            ok(api("POST", f"/cases/{case}/review", "reviewer", REV, {"outcome": "confirmed", "reason": typed(n % 15, "review")}))
        for n, f in enumerate(waiting(s, case_id=("in", self.cases))):
            decision = ("approved", "approved", "rejected", "sent_back")[n % 4]
            body = {"decision": decision, "digest": approvals.digest(f), "reason": typed(n % 15, "reason"), **({"sent_back": "too_broad"} if decision == "sent_back" else {})}
            ok(api("POST", f"/fixes/{f['fix_id']}/decide", "approver", APP, body))
        done = s.select("fixes", {"state": "watching"}, limit=1)
        if done:
            ok(api("POST", f"/fixes/{done[0]['fix_id']}/rollback", "approver", APP, {"reason": typed(2, "reason")}))
        contested = s.select("cases", {"cause": "org_disagrees"}, limit=1)[0]["case_id"]
        ok(api("POST", f"/contested/{contested}/decide", "governance", GOV, {"decision": typed(3, "ruling"), "reason": typed(4, "ruling")}))
        ok(api("POST", "/ops/stop", "reviewer", REV, {"on": True, "reason": typed(5, "reason")}))
        inc = next(i for i in ok(api("GET", "/incidents?days=30", "admin", A1)).json()["incidents"] if i["kind"] == "stop_switch")
        ok(api("POST", f"/incidents/{inc['id']}/ack", "admin", A1, {"owner": "ops", "note": typed(6, "note")}))
        ok(api("POST", f"/incidents/{inc['id']}/note", "admin", A1, {"note": typed(7, "note")}))
        asked = ok(api("POST", "/ops/stop", "admin", A1, {"on": False, "reason": typed(8, "reason")}))
        ok(api("POST", f"/changes/{asked.json()['request_id']}/decide", "admin", A2, {"decision": "approved", "reason": typed(9, "reason")}))
        ok(api("POST", "/admin/privacy/hold", "governance", GOV, {"on": True, "person": PERSON, "reason": typed(1, "hold")}))
        ok(api("POST", "/friday/agents/hunter/suspend", "admin", A1, {"reason": typed(2, "note")}))
        ok(api("POST", "/friday/agents/hunter/reinstate", "admin", A1, {"reason": typed(3, "note")}))
        # What stands in an address, and the name of a field: neither is a box, and the log takes both.
        for n, name in enumerate(("actor", "action", "subject", "q")):
            for form in ("csv", "jsonl"):
                ok(api("GET", "/audit/export", "governance", GOV, params={"format": form, name: words(n, "filter")}))
        for body in ({"kind": "traces", "location": "turns", "mapping": {words(1, "key"): "turn_id"}}, {"kind": "traces", "location": "turns", "mapping": {"question": f"question.{words(2, 'key')}"}}, {"kind": words(3, "key"), "location": "turns"}):
            assert api("PUT", "/admin/sources", "admin", A1, body).status_code == 400
        for path, body in (("/admin/features", {"flags": {words(4, "key"): True}}), ("/admin/gate", {"dependencies": {words(5, "key"): True}}), ("/admin/gate", {"other_checks": {words(6, "key"): True}}), (f"/approval-modes/{words(7, 'key')}", {"mode": "auto"})):
            assert api("PUT", path, "admin", A1, {**body, "reason": typed(1, "key")}).status_code in (400, 404)
        closed = [c for c in s.select("cases", {"case_id": ("in", self.cases)}) if c["state"] in ("close", "learn", "prove")][:1]
        for c in closed:
            log.set_setting(s, "audit.queue", [c["case_id"]], "auditor")
            ok(api("POST", f"/cases/{c['case_id']}/second-look", "reviewer", REV2, {"agrees": True, "reason": typed(5, "review")}))
        assert controls.stopped(s) is False and WHY

    def shown(self):
        """Every answer of every screen, for every role that may ask. (path, text)"""
        out, api = [], self.api
        lists = ["/overview", "/cases?page_size=200", "/desk", "/ledger", "/regions", "/recalls", "/beliefs", "/contested", "/inbox", "/board", "/friday", "/learning", "/health", "/quality",
                 "/ops", "/approval-modes", "/admin/gate", "/admin/features", "/admin/privacy", "/changes", "/incidents", "/audit?page_size=200", "/audit/export", f"/search?q={WORD}", "/search?q=canary",
                 "/search?q=quack", "/meta", "/me", "/my-feedback", "/known-issues/lookup?question=revenue"]
        for role, email in (("admin", A1), ("approver", APP), ("governance", GOV), ("none", "nobody.here@example.invalid")):
            for path in lists + [f"/cases/{c}" for c in self.cases] + [f"/cases/{c}/investigation" for c in self.cases]:
                r = api("GET", path, role, email)
                body = r.text
                if role == "admin" and path.startswith("/cases/") and r.status_code == 200 and not path.endswith("investigation"):
                    body = json.dumps({**r.json(), "restricted": None})       # an admin in the simulator is a reviewer too: the raw text they may open is its own field
                out.append((f"{role} {path}", body))
        return out

    def tables(self, restricted):
        for t, spec in TABLES.items():
            if (spec["tier"] == RESTRICTED) == restricted:
                for r in self.store.select(t):
                    yield t, json.dumps(r, default=str, ensure_ascii=False)

    def close(self):
        self.api.close()
        for cls, name, real in self.undo:
            setattr(cls, name, real)


@pytest.fixture(scope="module")
def marked():
    m = Marked()
    yield m
    m.close()


def _found(pairs, plain=False):
    out = {}
    for where, text in pairs:
        h = [x for x in hits(text) if plain or x != WORD]
        if h:
            out.setdefault(where, []).append((h[:4], len(text)))
    return out


def test_the_marks_are_in(marked):
    raw = " ".join(text for t, text in marked.tables(True) if t == "turns")
    assert len([1 for n in range(len(marked.traces)) if mark(n, "question")["mrn"] in raw and mark(n, "sql")["mrn"] in raw]) == len(marked.traces) >= 8
    assert len(marked.cases) >= 8 and marked.sent and marked.prompts and marked.store.count("staff_notes") > 12
    causes = {c["cause"] for c in marked.store.select("cases", {"case_id": ("in", marked.cases)})}
    print(f"\n{len(marked.traces)} marked questions in {len(marked.cases)} cases, verdicts {sorted(map(str, causes))}, {marked.store.count('staff_notes')} notes, {len(marked.prompts)} prompts, {len(marked.sent)} sends")


def test_no_identifier_stands_outside_the_restricted_tables(marked):
    assert _found(marked.tables(False)) == {}
    assert _found([r for r in marked.tables(True) if r[0] == "staff_notes"]) == {}               # what staff typed is redacted even there


def test_no_identifier_is_sent_prompted_or_exported(marked):
    assert _found(("sent", t) for t in marked.sent) == {}
    assert _found(("prompt", t) for t in marked.prompts) == {}


def test_no_identifier_is_shown_on_any_screen(marked):
    pages = marked.shown()
    assert _found(pages) == {}
    print(f"\n{len(pages)} answers read")


def test_a_hold_keeps_everything_and_an_erased_person_is_nowhere(marked):
    m, s = marked, marked.store
    who, before = privacy.hash_person(PERSON, m.base), sum(1 for _ in m.tables(True))
    r = m.api("POST", "/admin/privacy/erase", "admin", A1, {"person": PERSON, "reason": WHY})
    assert r.status_code == 409 and sum(1 for _ in m.tables(True)) == before
    with pytest.raises(erasure.Held):
        erasure.erase(s, m.base, who, A1)
    assert m.api("POST", "/admin/privacy/hold", "admin", A1, {"on": False, "person": PERSON, "reason": WHY}).status_code in (200, 403)
    assert m.api("POST", "/admin/privacy/hold", "governance", GOV, {"on": False, "person": PERSON, "reason": WHY}).status_code in (200, 409)       # 409: lifted in the line above already
    assert erasure.held(s, who) is None
    others = s.count("turns", {"person_hash": ("!=", who)})
    asked = m.api("POST", "/admin/privacy/erase", "admin", A1, {"person": PERSON, "reason": WHY})
    assert m.api.settle(asked, A2)["state"] == "applied"
    left = _found(list(m.tables(True)) + list(m.tables(False)), plain=True)
    assert left == {}, {k: v[:2] for k, v in left.items()}
    assert _found(m.shown(), plain=True).keys() <= {f"{r} /search?q={WORD}" for r in ("admin", "approver", "governance", "none")}       # the search box repeats what was typed
    assert not s.count("turns", {"person_hash": who}) and not s.count("turns_redacted", {"person_hash": who}) and not s.count("recalls", {"person_hash": who})
    assert s.count("turns", {"person_hash": ("!=", who)}) == others
    from core import seal
    seal.seal(s, m.base, settle_minutes=-1)
    assert seal.verify_audit(s, m.base)["ok"]           # nothing was taken from the log


def test_erasing_twice_and_erasing_nobody_changes_nothing_more(marked):
    who = privacy.hash_person(PERSON, marked.base)
    rows = lambda: {t: marked.store.count(t) for t in TABLES if t != "activity_log"}         # noqa: E731
    before = rows()
    assert erasure.erase(marked.store, marked.base, who, A1)["removed"] == {}
    assert erasure.erase(marked.store, marked.base, "p_ffffffffffffffff", A1)["turns"] == 0 and rows() == before
    with pytest.raises(ValueError):
        erasure.erase(marked.store, marked.base, PERSON, A1)


def test_every_table_has_a_line_in_the_erasure_map():
    named = [*erasure.BY_TURN, *erasure.BY_CASE, *erasure.CHANGED, *erasure.KEPT]
    assert sorted(named) == sorted(TABLES), "a new table needs a line in core/erasure.py: does it hold a person's words?"
