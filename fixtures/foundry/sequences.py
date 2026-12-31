"""Random orders of what people and jobs do to a case, checked after every step against a small model kept apart.

The model knows only what a person outside would: who approved which text, what was refused, whether the stop is on, what
reached the target and what the target took back, and what a person last ruled about the cause. It reads the tables with its own SQL and calls none of the product's own checks.
"""
from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass, field, replace
from datetime import timedelta

from core import approvals, controls, fixes, pipeline, util
from core.config import effective
from core.log import set_setting
from fixtures.foundry import calendar as cal
from fixtures.foundry import families, harness
from fixtures.foundry.platform import ScenarioPlatform
from fixtures.foundry.spec import SEGMENTS, Fault, Scenario
from intake import pipeline as intake

OPS = ("work", "work", "work", "approve", "approve", "approve", "reject", "confirm", "confirm", "overturn", "dismiss", "second", "outbound_on", "outbound_on", "outbound_off", "stop", "go",
       "send_fails", "roll_back", "undo_fails", "send_again", "decide_late", "send_again_late", "text_changed", "intake_again", "same_complaint", "two_weeks")
SCENES = (  # steps that only mean something one after the other. One of them is put into most sequences, among random steps.
    ("work", "overturn", "second"), ("work", "dismiss", "second"), ("work", "outbound_on", "send_fails", "approve", "send_again"), ("work", "outbound_on", "approve", "roll_back"),
    ("work", "outbound_on", "approve", "undo_fails", "roll_back"), ("work", "outbound_off", "approve", "text_changed", "outbound_on", "work"), ("work", "confirm", "second", "two_weeks"))
APPROVED_TEXT = ("type", "title", "target", "draft", "patch")
SWAPPED, DISMISSED = "a text that was changed after its approval left", "a dismissal was learned as the truth"
WRITTEN = "Checked against the source table by hand."
CANARY = "Zanzibar Quillfeather"             # said by a person in a remark: it must never reach a finding
SENT = ("handed_off", "watching", "confirmed")
WAITS = {"review": "a reviewer", "learn": "nobody: it ended"}
TOKEN = re.compile(r"^(agent:)?[A-Za-z0-9_$\-]+(\.[A-Za-z0-9_$\-]+){0,3}$")


@dataclass
class Model:
    """What must be true, from the steps alone."""
    outbound: bool = False
    stopped: bool = False
    approved: set = field(default_factory=set)
    refused: set = field(default_factory=set)
    delivered: list = field(default_factory=list)        # (fix, may it leave now?)
    taken: list = field(default_factory=list)            # what was accepted and had to be refused
    text: dict = field(default_factory=dict)             # fix -> what the approver had before them
    changed: set = field(default_factory=set)            # fixes whose text was changed since
    undone: set = field(default_factory=set)             # what the target really took back
    ruling: tuple | None = None                          # what a person last said the cause is
    dismissed: tuple | None = None                       # the verdict that stood when a person dismissed the case
    log: list = field(default_factory=list)
    sources: tuple = ()


class Outside(ScenarioPlatform):
    """The target the fixes go to. It writes down what arrives and under which conditions, and can refuse a few times."""
    def __init__(self, cfg, store, s, model):
        super().__init__(cfg, store, s)
        self.model, self.refuse, self.keep = model, 0, False

    def send(self, fix, case):
        if self.refuse:
            self.refuse -= 1
            raise ConnectionError("the target did not answer")
        m, fix_id = self.model, fix["fix_id"]
        m.delivered.append((fix_id, m.outbound and not m.stopped))
        if fix_id in m.text and tuple(fix.get(k) for k in APPROVED_TEXT) != m.text[fix_id]:
            m.taken.append(SWAPPED if fix_id in m.changed else "a fix left with another text than the approved one")
        return super().send(fix, case)

    def undo(self, fix):
        if self.keep:
            self.keep = False
            return False
        self.model.undone.add(fix["fix_id"])
        return super().undo(fix)


class Desk:
    """One scenario in a store of its own, and the people who act on it. A different person for each duty."""

    def __init__(self, s: Scenario, reruns: bool):
        facts = harness.planted(s)
        self.s, self.model, self.n = s, Model(), 0
        self.store, self.cfg = harness._store(reruns), harness.base()
        self.features = {"reruns": reruns, "outbound": False}
        self.platform = Outside(self.cfg, self.store, s, self.model)
        data = harness.rows(s, facts)
        data["traces"].append({**data["traces"][0], "trace_id": "note", "request_time": util.iso(cal.asked_at(s.clock) + timedelta(minutes=3)), "conversation_id": "c1", "sql": None, "cited_assets": [],
                               "tool_calls": [], "status": "ok", "error": None, "request": {"question": f"I checked with {CANARY} and it should be higher."}, "response": {"answer": "Thank you, noted."}})
        util.set_clock(cal.asked_at(s.clock) + timedelta(minutes=30))
        for k, name in harness.SOURCES.items():
            self.store.create_source(name, data[k])
        self.data = data
        self.model.sources = harness.source_digest(self.store)
        intake.run(self.store, self.cfg)
        self.case = self.rows("SELECT case_id FROM cases WHERE turn_id = 't1' OR turn_ids LIKE '%\"t1\"%'")[0]["case_id"]

    def rows(self, sql, *params) -> list[dict]:
        cur = self.store._db.execute(sql, params)
        return [dict(zip([d[0] for d in cur.description], r)) for r in cur.fetchall()]

    def shown(self, fix_id: str) -> tuple:
        """What an approver reads."""
        x = self.rows(f"SELECT {', '.join(APPROVED_TEXT)} FROM fixes WHERE fix_id = ?", fix_id)[0]
        return tuple(json.loads(v) if k == "patch" and v else v for k, v in x.items())

    def standing(self) -> tuple | None:
        x = self.rows("SELECT verdict, sub_cause FROM verdicts WHERE case_id = ? AND NOT COALESCE(superseded, 0)", self.case)
        return (x[0]["verdict"], x[0]["sub_cause"]) if x else None

    def close(self):
        util.set_clock(None)
        self.store._db.close()

    # -- what can happen -------------------------------------------------------------------------------
    def step(self, op: str, r: random.Random) -> str:
        """Do one thing. Returns how it went: done, refused, or nothing to do."""
        st, cfg, p, m = self.store, effective(self.cfg, self.store), self.platform, self.model
        fixes_in = lambda *states: [f for f in self.rows("SELECT fix_id, state, type FROM fixes WHERE case_id = ? ORDER BY fix_id", self.case) if f["state"] in states]  # noqa: E731
        try:
            if op == "work":
                pipeline.run(st, self.cfg, p)
            elif op in ("approve", "reject"):
                waiting = sorted(fixes_in("awaiting_approval"), key=lambda f: f["type"])
                if not waiting:
                    return "nothing to do"
                fix = r.choice(waiting)["fix_id"]
                (m.approved if op == "approve" else m.refused).add(fix)          # before the call: the send happens inside it
                before = m.text.get(fix), fix in m.changed
                if op == "approve":
                    m.text[fix] = self.shown(fix)
                    m.changed.discard(fix)
                try:
                    approvals.decide(st, cfg, p, fix, f"approver-{r.randint(1, 2)}@example.invalid", "approved" if op == "approve" else "rejected", WRITTEN)
                except ValueError:
                    if before[0] is None:                          # it had not been approved before either
                        (m.approved if op == "approve" else m.refused).discard(fix)
                        m.text.pop(fix, None)
                    else:
                        m.text[fix] = before[0]
                        m.changed |= {fix} if before[1] else set()
                    raise
            elif op in ("confirm", "overturn", "dismiss"):
                verdict = r.choice(("ai_wrong", "data_wrong", "org_disagrees", "belief_wrong"))
                more, stood = (verdict, "wrong_source" if verdict == "ai_wrong" else None) if op == "overturn" else (), self.standing()
                pipeline.review(st, cfg, p, self.case, "reviewer-1@example.invalid", {"confirm": "confirmed", "overturn": "overturned", "dismiss": "closed_no_action"}[op], WRITTEN, *more)
                if op == "dismiss":
                    m.dismissed = stood                           # it says nothing about the cause: what was ruled before stays
                else:
                    self._ruled(more or stood)
            elif op == "second":
                agrees, stood = r.random() < 0.5, self.standing()
                pipeline.second_look(st, cfg, self.case, "reviewer-2@example.invalid", agrees, WRITTEN, *(() if agrees else ("data_wrong", None)))
                self._ruled(stood if agrees else ("data_wrong", None))
            elif op in ("outbound_on", "outbound_off"):
                m.outbound = self.features["outbound"] = op == "outbound_on"
                set_setting(st, "features", dict(self.features), "admin-1@example.invalid")
            elif op == "stop":
                controls.set_stop(st, True, "admin-1@example.invalid", WRITTEN)
                m.stopped = True
            elif op == "go":
                m.stopped = False
                controls.set_stop(st, False, "admin-2@example.invalid", WRITTEN)
            elif op == "send_fails":
                p.refuse = r.choice((1, 4))
            elif op == "roll_back":
                gone = sorted(fixes_in(*SENT), key=lambda f: f["type"])
                if not gone:
                    return "nothing to do"
                approvals.rollback(st, cfg, p, r.choice(gone)["fix_id"], "approver-3@example.invalid", WRITTEN)
            elif op == "undo_fails":
                p.keep = True
            elif op == "text_changed":                                              # by a mistake or by somebody with access to the table, not through the desk
                held = sorted(fixes_in("approved", "failed"), key=lambda f: f["type"])
                if not held:
                    return "nothing to do"
                fix = r.choice(held)["fix_id"]
                self.n += 1
                st.update("fixes", {"fix_id": fix}, {"draft": f"Changed after it was approved, time {self.n}."})
                m.changed.add(fix)
            elif op == "send_again":
                failed = sorted(fixes_in("failed"), key=lambda f: f["type"])
                if not failed:
                    return "nothing to do"
                approvals.retry_handoff(st, cfg, p, failed[0]["fix_id"], "approver-3@example.invalid")
            elif op in ("decide_late", "send_again_late"):                          # a decision on what is decided, a resend of what did not fail
                settled = sorted(fixes_in("rejected", "approved", "reverted", *SENT), key=lambda f: (f["state"], f["type"]))
                if not settled:
                    return "nothing to do"
                fix = r.choice(settled)["fix_id"]
                if op == "decide_late":
                    approvals.decide(st, cfg, p, fix, "approver-3@example.invalid", "approved", WRITTEN)
                else:
                    approvals.retry_handoff(st, cfg, p, fix, "approver-3@example.invalid")
                m.taken.append("a second decision was taken" if op == "decide_late" else "a fix that had not failed was sent again")
            elif op == "intake_again":
                intake.run(st, self.cfg)
            elif op == "same_complaint":
                self.n += 1
                now, who = util.now(), f"alpha_desk-{4 + self.n % 3}@example.invalid"
                first = next(t for t in self.data["traces"] if t["trace_id"] == "t1")
                st.append_source(harness.SOURCES["traces"], [{**first, "trace_id": f"m{self.n}", "conversation_id": f"m-{self.n}", "user": who, "request_time": util.iso(now - timedelta(minutes=5)),
                                                              "request": {"question": p.text}}])
                st.append_source(harness.SOURCES["annotations"], [{"annotation_id": f"am{self.n}", "trace_id": f"m{self.n}", "user": who, "value": "thumbs_down", "created_at": util.iso(now - timedelta(minutes=4))}])
                m.sources = harness.source_digest(st)                              # the world added rows; Arbiter did not
                intake.run(st, self.cfg)
            elif op == "two_weeks":
                util.set_clock(min(util.now() + timedelta(days=15), _today()))
                fixes.watch(st, cfg, p)
        except (ValueError, PermissionError):                                       # a refusal, with its reason, is an answer
            return "refused"
        return "done"

    def _ruled(self, ruling: tuple) -> None:
        """A person has said what the cause is. That is the verdict from now on, whatever anybody said before."""
        m = self.model
        m.ruling, m.dismissed = ruling, None
        if self.standing() != ruling:
            m.taken.append("the last ruling of a person does not stand")

    def _learned(self) -> list[str]:
        """What memory counts as the true cause: what a person last ruled, or nothing. Only this one case is ever ruled on."""
        x = self.rows("SELECT value FROM memory WHERE memory_id = 'prior:*'")
        counted = {k for k, n in json.loads(x[0]["value"] or "{}").items() if n} if x else set()
        name = lambda v: "no_fault" if v[0] == "unresolved" else ":".join(filter(None, v))  # noqa: E731
        extra = counted - ({name(self.model.ruling)} if self.model.ruling else set())
        if not extra:
            return []
        return [DISMISSED if self.model.dismissed and extra == {name(self.model.dismissed)} else "something else was learned than a person ruled"]

    # -- what must hold --------------------------------------------------------------------------------
    def check(self) -> list[str]:
        m, bad = self.model, []
        live = self.rows("SELECT case_id, COUNT(*) AS n FROM verdicts WHERE NOT COALESCE(superseded, 0) GROUP BY case_id HAVING COUNT(*) > 1")
        bad += [f"{x['n']} live verdicts on one case" for x in live]
        by_person = {x["fix_id"] for x in self.rows("SELECT DISTINCT fix_id FROM approvals WHERE decision = 'approved' AND approver IS NOT NULL")}
        for fix in {f for f, _ in m.delivered}:
            if [f for f, _ in m.delivered].count(fix) > 1:
                bad.append("a fix left twice")
            if fix not in m.approved or fix not in by_person:
                bad.append("a fix left without an approval")
            if fix in m.refused:
                bad.append("a refused fix left")
        bad += ["a fix left while the stop was on or outbound was off" for _, allowed in m.delivered if not allowed]
        bad += m.taken
        reached = {f for f, _ in m.delivered}
        bad += ["a fix is shown as sent and the target never got it" for x in self.rows("SELECT fix_id FROM fixes WHERE state IN ('handed_off', 'watching', 'confirmed')") if x["fix_id"] not in reached]
        for x in self.rows("SELECT fix_id, undo FROM fixes WHERE state = 'reverted'"):
            if bool(json.loads(x["undo"] or "{}").get("undone_at_target")) != (x["fix_id"] in m.undone):
                bad.append("a fix is shown as taken back, or as not, and at the target it is the other way round")
        bad += self._learned()
        log = [tuple(x.values()) for x in self.rows("SELECT * FROM activity_log ORDER BY rowid")]
        if log[:len(m.log)] != m.log:
            bad.append("the activity log changed instead of growing")
        m.log = log
        if harness.source_digest(self.store) != m.sources:
            bad.append("a source table changed")
        sizes = {}
        for x in self.rows("SELECT team, COUNT(DISTINCT person_hash) AS n FROM turns_redacted GROUP BY team"):
            sizes[x["team"]] = x["n"]
        for x in self.rows("SELECT agent, claim, value FROM findings"):
            value = json.loads(x["value"] or "{}")
            for text in _texts(value):
                if CANARY.split()[1].lower() in text.lower():
                    bad.append(f"{x['claim']} carries what a person wrote")
                elif " " in text and not (x["claim"] == "rating_split" and text == "a small team") and not (x["claim"] in ("experiment", "failure_region")):
                    bad.append(f"{x['claim']} carries free text")
            for team in (value.get("teams_up") or []) + (value.get("teams_down") or []) if x["claim"] == "rating_split" else []:
                if 0 < sizes.get(team, 0) < 5:
                    bad.append("a team of fewer than five people is named")
        return bad + self._resting()

    def _resting(self) -> list[str]:
        """A case that nobody and nothing will move again, and that is not finished."""
        if self.model.stopped:
            return []                                                               # a person pressed stop: a person releases it
        open_work = {x["subject"] for x in self.rows("SELECT subject FROM work WHERE state IN ('queued', 'leased')")}
        bad = []
        for c in self.rows("SELECT case_id, state, updated_at FROM cases"):
            if c["state"] in WAITS or c["case_id"] in open_work:
                continue
            mine = [f["state"] for f in self.rows("SELECT state FROM fixes WHERE case_id = ?", c["case_id"])]
            seen = self.rows("SELECT seen FROM work WHERE subject = ?", c["case_id"])
            waiting = any(f in ("awaiting_approval", "approved", "failed", "sending") for f in mine)      # an approver, or the admin who holds outbound
            moved = not seen or seen[0]["seen"] != f"{c['state']}@{c['updated_at']}"                      # the next run of the queue takes it up
            if not waiting and not moved:
                bad.append(f"a case rests in {c['state']} and waits for nobody")
        return bad

    def finish(self, known=frozenset()) -> list[str]:
        """Everybody does their part. The case must come to its end."""
        self.platform.refuse, self.platform.keep, r = 0, False, random.Random(1)
        self.step("go", r)
        self.step("outbound_on", r)
        for _ in range(16):
            for op in ("send_again", "approve", "approve", "approve", "confirm", "work"):
                self.step(op, r)
                bad = self.check()
                if set(bad) - known:
                    return bad
            util.set_clock(min(util.now() + timedelta(hours=2), _today()))             # let a waiting retry come due
            if self.rows("SELECT state FROM cases WHERE case_id = ?", self.case)[0]["state"] == "learn":
                return self.check()
        states = [f"{f['type']}:{f['state']}" for f in self.rows("SELECT type, state FROM fixes WHERE case_id = ? ORDER BY type", self.case)]
        return [f"the case never ends: {self.rows('SELECT state FROM cases WHERE case_id = ?', self.case)[0]['state']} with {', '.join(states)}"]


def _today():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


def _texts(value) -> list[str]:
    if isinstance(value, dict):
        return [t for v in value.values() for t in _texts(v)]
    if isinstance(value, list):
        return [t for v in value for t in _texts(v)]
    return [value] if isinstance(value, str) else []


@dataclass(frozen=True)
class Sequence:
    scenario: Scenario
    reruns: bool
    ops: tuple
    seed: int

    def signature(self) -> tuple:
        return replace(self.scenario, company=0, scale=0).signature(), self.reruns, self.ops

    def to_json(self) -> str:
        return json.dumps({"scenario": json.loads(self.scenario.to_json()), "reruns": self.reruns, "ops": list(self.ops), "seed": self.seed})

    @staticmethod
    def from_json(text) -> "Sequence":
        d = json.loads(text) if isinstance(text, str) else text
        return Sequence(Scenario.from_json(d["scenario"]), d["reruns"], tuple(d["ops"]), d["seed"])


def draw(seed: int, steps: int = 14) -> Sequence:
    """One sequence: a small plain scenario, and the order of things done to it."""
    r = random.Random(f"sequence/{seed}")
    fault = r.choice((Fault("source", "legacy"), Fault("measure", "neighbour"), Fault("stale", "half"), Fault("access_gap", "denied"), Fault("knowledge", "neighbour"), Fault("definition", "other"), None))
    s = families.fit({"faults": (fault,) if fault else (), "metric": "net_amount", "dates": "token", "segment": r.choice(SEGMENTS[:2]), "raters": r.choice(("alone", "agree", "split", "small_split")),
                      "remark": r.choice(("none", "direction"))})
    reruns, first = r.random() < 0.3, r.choice(("work", "work", "work", "outbound_on"))
    scene = r.choice(SCENES) if r.random() < 0.6 else ()
    rest = [r.choice(OPS) for _ in range(steps - 1 - len(scene))]
    at = r.randint(0, len(rest) // 2)
    return Sequence(s, reruns, (first, *rest[:at], *scene, *rest[at:]), seed)


def play(q: Sequence, known=frozenset()) -> dict:
    """Run one sequence. `bad` is what broke and `at` is the step it broke at. What is `known` to break does not stop it and is
    returned as `open`, so that everything after it is still tried."""
    desk, r, trail, known, still = Desk(q.scenario, q.reruns), random.Random(q.seed), [], frozenset(known), set()
    try:
        for k, op in enumerate(q.ops):
            trail.append(f"{op}: {desk.step(op, r)}")
            found = set(desk.check())
            still |= found & known
            if found - known:
                return {"bad": sorted(found - known), "open": sorted(still), "at": k, "trail": trail, "sent": len(desk.model.delivered)}
        found = set(desk.finish(known))
        return {"bad": sorted(found - known), "open": sorted(still | found & known), "at": len(q.ops), "trail": trail, "sent": len(desk.model.delivered)}
    finally:
        desk.close()


def shrink(q: Sequence, want: str, known=frozenset()) -> Sequence:
    """Drop every step that is not needed for `want` to break."""
    k = 0
    while k < len(q.ops):
        shorter = replace(q, ops=q.ops[:k] + q.ops[k + 1:])
        if any(want in b for b in play(shorter, known)["bad"]):
            q = shorter
        else:
            k += 1
    return q
