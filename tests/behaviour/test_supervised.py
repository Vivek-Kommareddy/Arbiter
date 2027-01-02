"""FRIDAY at work, with agents that say what a test tells them to: who is sent and in which order, who is left out and why, what a
fault costs an agent, and what sends a case to a person."""
import pytest

from agents.base import Agent
from agents.friday import agent as friday
from board.findings import Finding
from core import controls, reasoning
from core.platform import TRANSIENT, LostLease, Platform, QuestionContext
from tests.behaviour.desk import Board

F = lambda claim, sure=0.9, cost=0.0, **v: Finding("", claim, v, [{"table": "turns", "id": "t"}], sure, cost)  # noqa: E731
IDLE = F("skipped", 1.0, reason="not_applicable")
WRONG = F("answer_incorrect", 0.9, 0.1, verified_value=100.0, answer_value=150.0)
CAUSE = F("context_cause", 0.9, 0.2, sub_cause="wrong_source", asset="a.b", experiment="access_removed", basis="experiment", derived_from="none")
HEALTHY = F("source_healthy", 0.9, assets=["a.b"], depth=0, complete=True)


class Said(Agent):
    """An agent that says what it was told to, or falls over."""
    def __init__(self, name, says, log):
        self.name, self.says, self.log, self.last_call = name, says, log, {}

    def run(self, ctx):
        self.log.append(self.name)
        if isinstance(self.says, BaseException):
            raise self.says
        return [Finding("", f.claim, dict(f.value), f.evidence, f.confidence, f.cost) for f in self.says]


class Quiet(Platform):
    def describe(self, question):
        return QuestionContext("revenue", has_definition_page=True)


class Room(Board):
    def __init__(self, monkeypatch, over=None, flags=None, **says):
        super().__init__(**(flags or {"reruns": True}))
        self.cfg = self.cfg.with_overrides(over or {})
        self.sent, self.agents = [], {n: Said(n, says.get(n, [IDLE]), []) for n in friday.ROSTER}
        for a in self.agents.values():
            a.log = self.sent
        monkeypatch.setattr(friday, "ROSTER", self.agents)
        self.add("turns", turn_id="t", question="What was net revenue?", answer="It was 150.", status="ok", person_hash="p", conversation_id="c", cited_assets=["a.b"], pattern_key="revenue")
        self.c = self.add("cases", turn_id="t", turn_ids=["t"], state="investigate", trigger="thumbs_down", pattern_key="revenue", planted=False, reopened=0, domain="sales", metric="revenue", assets=["a.b"])

    def go(self):
        self.out = friday.supervise(self.store, self.cfg, Quiet(self.cfg, self.store), self.c)
        return self.out

    def said(self, kind):
        return [m for m in self.store.select("messages", {"case_id": self.c["case_id"], "kind": kind}, order="seq asc")]

    def skipped(self):
        return {m["payload"]["agent"]: m["payload"]["reason"] for m in self.said("skip")}


def before(order, a, b):
    return order.index(a) < order.index(b)


def test_who_is_sent_and_when(monkeypatch):
    r = Room(monkeypatch, verifier=[WRONG], lineage=[HEALTHY], diagnoser=[CAUSE])
    out = r.go()
    assert set(r.sent) >= {"context_keeper", "access_steward", "reader", "forensic", "tracer", "verifier", "lineage", "diagnoser"} and "hunter" not in r.sent and len(r.sent) == len(set(r.sent)) == out["steps"]
    assert all(before(r.sent, d, a) for a in r.sent for d in reasoning.EXPERIMENTS[a]["after"] if d in r.sent) and out["cost"] == pytest.approx(0.3) and out["settled"] is None and out["known"] is None
    plan, = r.said("plan")
    assert plan["payload"]["reason"] == "information_gain" and sorted(plan["payload"]["steps"]) == sorted(set(friday.ROSTER) - set(friday.AFTER_VERDICT)) and [m["recipient"] for m in r.said("dispatch")] == r.sent and [m["payload"]["step"] for m in r.said("dispatch")] == list(range(1, len(r.sent) + 1))
    reports = {m["sender"]: m for m in r.said("report")}
    assert reports["verifier"]["payload"] == {"claims": ["answer_incorrect"], "detail": ""} and reports["diagnoser"]["payload"]["detail"] == "wrong_source" and (reports["diagnoser"]["cost"], reports["diagnoser"]["confidence"]) == (0.2, 0.9) and reports["reader"]["payload"]["detail"] == "not_applicable"
    trail = r.store.select("beliefs", {"case_id": r.c["case_id"]}, order="step asc")
    assert [b["step"] for b in trail] == list(range(len(r.sent) + 1)) and [b["after"] for b in trail] == ["prior", *r.sent] and trail[-1]["top"] == max(trail[-1]["posterior"], key=trail[-1]["posterior"].get) and trail[-1]["entropy"] < trail[0]["entropy"]
    end, = r.said("handoff")
    assert end["payload"]["steps"] == out["steps"] and end["payload"]["hold"] == out["hold"] == friday.must_review(r.store, r.c["case_id"]) and end["payload"]["next"] == ("a person reviews" if out["hold"] else "the rules decide") and friday.must_review(r.store, "no case") == []
    worked = {a: 1 for a in [*r.sent, "friday"]}
    assert {a: h["runs"] for a, h in friday.healths(r.store).items()} == worked and not r.store.count("agent_health"), "counted from the thread, and nothing is written for it"
    r.go()
    assert {a: h["runs"] for a, h in friday.healths(r.store).items()} == worked and len(r.said("plan")) == 1 and r.store.count("beliefs") == len(trail), "a second investigation starts a clean thread"


def test_the_order_of_what_is_worth_running():
    b = reasoning.Belief()
    order = friday._order(b, list(friday.ROSTER), None)
    assert sorted(order) == sorted(friday.ROSTER) and all(before(order, d, a) for a in order for d in reasoning.EXPERIMENTS[a]["after"]) and reasoning.EXPERIMENTS[order[0]]["cost"] == 0
    free = [a for a in order if not reasoning.EXPERIMENTS[a]["after"]]
    assert free == sorted(free, key=lambda a: -b.gain(a)) and friday._order(b, list(friday.ROSTER), free[-1])[0] == free[-1] and friday._order(b, ["diagnoser", "verifier"], "diagnoser") == ["verifier", "diagnoser"] and friday._order(b, [], None) == []


def test_an_agent_that_falls_over(monkeypatch):
    r = Room(monkeypatch, verifier=[WRONG], tracer=KeyError("x"))
    r.agents["diagnoser"].says = [CAUSE]
    out = r.go()
    g, = r.store.select("guard_events")
    assert "agent_crashed" in out["hold"] and (g["agent"], g["rule"], g["action"], g["severity"], g["detail"]) == ("tracer", "crashed", "run_discarded", "strike", {"error": "KeyError"}) and friday.health(r.store, "tracer")["strikes"] == 1 and "diagnoser" in r.sent and friday.health(r.store, "tracer")["runs"] == 0


@pytest.mark.parametrize("error", [TRANSIENT[0]("x"), LostLease("x")])
def test_an_outage_is_nobodys_fault(monkeypatch, error):
    r = Room(monkeypatch, verifier=error)
    with pytest.raises(type(error)):
        r.go()
    assert r.store.count("guard_events") == 0 and (r.store.count("beliefs") > 0) is not isinstance(error, LostLease), "a worker that lost the case writes nothing more"


def test_who_is_left_out_and_why(monkeypatch):
    r = Room(monkeypatch, verifier=[F("answer_correct", verified_value=1.0, answer_value=1.0)], lineage=[HEALTHY])
    r.go()
    assert "hunter" not in r.skipped() and "hunter" not in r.sent, "how far a fault reaches is asked once it is settled"
    r = Room(monkeypatch, {"budget": {"case_cost_cap": 0.05}}, verifier=[WRONG])
    r.go()
    assert "verifier" in r.sent and {r.skipped()[a] for a in ("reconciler", "diagnoser") if a in r.skipped()} == {"case_budget_reached"} and "reader" in r.sent
    r = Room(monkeypatch, verifier=[WRONG])
    friday.suspend(r.store, "verifier", "ann", "It reads the wrong table.")
    out = r.go()
    assert r.skipped()["verifier"] == "agent_suspended" and out["hold"].count("agent_suspended") == 1 and "verifier" not in r.sent
    r = Room(monkeypatch, verifier=[WRONG])
    controls.set_stop(r.store, True, "ann", "why it is so")
    assert friday._skip_reason(r.store, r.cfg, None, None, "verifier", 0.0, 0.1) == "stop_switch_on" and friday._skip_reason(r.store, r.cfg, None, None, "reader", 99.0, 0.0) is None


class Seen:
    """What the board holds, for the question whether an agent is worth sending."""
    def __init__(self, *claims, failed=False):
        self.claims, self.failed = claims, failed

    def first(self, claim):
        return {"x": 1} if claim in self.claims else None

    def failed_turn(self):
        return self.failed


class Sure:
    def __init__(self, p, entropy):
        self.p, self.e = p, entropy

    def ranked(self):
        return [("data_wrong", self.p)]

    def entropy(self):
        return self.e


def test_when_another_look_is_worth_it():
    b = Board()
    why = lambda agent, *claims, p=0.9, e=0.5, spent=0.0, est=1.2, failed=False, cfg=b.cfg: friday._skip_reason(b.store, cfg, Seen(*claims, failed=failed), Sure(p, e), agent, spent, est)  # noqa: E731
    below, much = b.cfg.threshold("deep_dive_below", 0.75), b.cfg.threshold("deep_dive_entropy", 1.5)
    assert why("analyst") == "cause_already_settled" and why("analyst", "answer_incorrect") is None and why("analyst", "answer_incorrect", "context_cause") == "cause_already_settled" and why("analyst", p=below) == "cause_already_settled" and why("analyst", p=below - 0.01) is None and why("analyst", e=much) == "cause_already_settled" and why("analyst", e=much + 0.01) is None
    real = type(b.cfg)({**b.cfg.data, "deployment": {**b.cfg.data["deployment"], "mode": "databricks"}})
    assert [why("analyst", "answer_incorrect", cfg=real.with_overrides({"features": {"hosted_models": False, "genie_code_task": False, **f}})) for f in ({}, {"hosted_models": True}, {"genie_code_task": True})] == ["no_model_or_genie_code", None, None]
    cap = float(b.cfg.get("budget.case_cost_cap", 8.0))
    assert why("reconciler", spent=cap - 1.2) is None and why("reconciler", spent=cap - 1.1) == "case_budget_reached" and why("verifier", spent=cap) is None and why("reconciler", spent=cap, est=0) is None


# ---- the charter ----------------------------------------------------------------------------------------------------------------
def rows(b, agent, *found):
    case = b.case("investigate")
    out = []
    for claim, sure, cost, evidence in found:
        out.append(b.add("findings", case_id=case["case_id"], agent=agent, claim=claim, value={}, confidence=sure, cost=cost, evidence=evidence))
    return case, out


def test_findings_outside_a_charter():
    b = Board()
    turn = b.add("turns", turn_id="t")
    here, nowhere = [{"table": "turns", "id": turn["turn_id"]}], [{"table": "turns", "id": "gone"}]
    case, rs = rows(b, "verifier", ("answer_correct", 0.9, 0.1, here), ("context_cause", 0.9, 9.0, here), ("answer_incorrect", 0.9, 9.0, nowhere), ("answer_unverifiable", 0.9, 0.4, [{"table": "no_such", "id": "x"}]), ("skipped", 1.0, 0.4, [{"table": "turns"}, {"table": "spend", "id": "y"}]), ("could_not_check", 0.9, 0.0, None))
    kept = friday.inspect(b.store, case["case_id"], "verifier", rs)
    assert [r["claim"] for r in kept] == ["answer_correct", "skipped", "could_not_check"] and {f["claim"] for f in b.store.select("findings")} == {"answer_correct", "skipped", "could_not_check"}
    assert sorted((g["rule"], g["severity"]) for g in b.store.select("guard_events")) == [("evidence_points_nowhere", "strike"), ("evidence_points_nowhere", "strike"), ("out_of_charter_claim", "strike")]
    h = friday.health(b.store, "verifier")
    assert (h["state"], h["strikes"], h["violations"], h["reason"]) == ("suspended", 3, 3, "evidence_points_nowhere") and len(b.alerts("agent_suspended")) == 1 and "verifier" in b.alerts("agent_suspended")[0]["message"]
    friday.strike(b.store, None, "verifier", "crashed", "run_discarded")
    assert len(b.alerts("agent_suspended")) == 1 and friday.health(b.store, "verifier")["strikes"] == 4, "said once"


@pytest.mark.parametrize("cost, over", [(0.5, False), (0.51, True)])
def test_what_an_agent_may_spend(cost, over):
    b = Board()
    case, rs = rows(b, "verifier", ("answer_correct", 0.9, 0.3, None), ("could_not_check", 0.9, cost - 0.3, None))
    assert len(friday.inspect(b.store, case["case_id"], "verifier", rs)) == 2 and [g["rule"] for g in b.store.select("guard_events")] == ["over_budget"] * over and friday.health(b.store, "verifier")["strikes"] == over
    assert friday.charter("nobody") == {"claims": [], "max_cost": 0.0}


def test_no_surer_than_the_record(monkeypatch):
    b = Board()
    monkeypatch.setattr(friday.learning, "ceiling", lambda store, agent: 0.70)
    case, rs = rows(b, "verifier", ("answer_correct", 0.9, 0.0, None), ("answer_unverifiable", 0.7, 0.0, None), ("skipped", 1.0, 0.0, None))
    assert [r["confidence"] for r in friday.inspect(b.store, case["case_id"], "verifier", rs)] == [0.7, 0.7, 1.0] and b.get(rs[0], "findings")["confidence"] == 0.7
    g, = b.store.select("guard_events")
    h = friday.health(b.store, "verifier")
    assert (g["severity"], g["detail"]["from"], g["detail"]["to"]) == ("note", 0.9, 0.7) and (h["strikes"], h["violations"], h["state"]) == (0, 1, "active"), "a note is no strike"


def test_strikes_from_two_workers_are_all_counted():
    """Both read before either writes. Each strike is a row of its own, so neither is lost and the third suspends."""
    b = Board()
    real, inside = b.store.insert, []

    def insert(table, row):
        if table == "guard_events" and not inside:
            inside.append(1)
            friday.strike(b.store, None, "verifier", "crashed", "by another worker")          # between what this one read and what it writes
        return real(table, row)
    b.store.insert = insert
    friday.strike(b.store, None, "verifier", "over_budget", "x")
    h = friday.health(b.store, "verifier")
    assert (h["strikes"], h["violations"], h["state"]) == (2, 2, "active")
    friday.strike(b.store, None, "verifier", "crashed", "x")
    assert friday.health(b.store, "verifier")["state"] == "suspended" and len(b.alerts("agent_suspended")) == 1


@pytest.mark.parametrize("admin, reason, state", [(friday.reinstate, None, "active"), (friday.suspend, "suspended_by_admin", "suspended")])
def test_a_strike_never_undoes_what_an_admin_decided_in_the_meantime(monkeypatch, admin, reason, state):
    b = Board()
    b.add("agent_health", agent="verifier", state="active", strikes=2, runs=4, violations=2, updated_at="2026-01-01T00:00:00Z")
    real, done = friday.health, []

    def read(store, agent):
        row = real(store, agent)
        if not done:
            done.append(1)
            admin(store, agent, "ann", "It was the table, not the agent.")
        return row
    monkeypatch.setattr(friday, "health", read)
    friday.strike(b.store, None, "verifier", "crashed", "run_discarded")
    row = b.store.get("agent_health", "verifier")
    assert (row["state"], row["reason"]) == (state, reason) and not b.alerts("agent_suspended")


def test_suspending_and_taking_back():
    b = Board()
    for call in (friday.suspend, friday.reinstate):
        for agent, reason in (("nobody", "a good reason"), ("verifier", "too short"), ("verifier", "  nine ch  "), ("verifier", None)):
            with pytest.raises(ValueError):
                call(b.store, agent, "ann", reason)
    friday.strike(b.store, None, "verifier", "crashed", "x")
    assert friday.suspend(b.store, "verifier", "ann", " ten chars ".replace(" t", " tt"))["state"] == "suspended" and b.log("agent.suspended")[0]["detail"]["reason"] == "tten chars" and friday.health(b.store, "verifier")["strikes"] == 1
    back = friday.reinstate(b.store, "verifier", "ann", "It was the table.")
    assert (back["state"], back["strikes"], back["reason"], back["violations"]) == ("active", 0, None, 1) and friday.health(b.store, "verifier")["state"] == "active" and b.log("agent.reinstated")[0]["actor"] == "ann" and friday.health(b.store, "new")["strikes"] == 0


# ---- what sends it to a person -----------------------------------------------------------------------------------------------------------
def test_two_findings_that_cannot_both_be_true(monkeypatch):
    r = Room(monkeypatch, verifier=[WRONG], reader=[F("stated_expectation", direction="lower"), F("no_expectation")], diagnoser=[CAUSE], lineage=[HEALTHY])
    out = r.go()
    assert out["hold"].count("contradiction") == 1 and [(g["agent"], g["severity"]) for g in r.store.select("guard_events")] == [("friday", "note")]
    has = lambda *claims: friday.contradictions([{"claim": c} for c in claims])  # noqa: E731
    assert has("answer_correct", "answer_incorrect", "source_healthy") == [("answer_correct", "answer_incorrect")] and has("source_healthy", "source_unhealthy") and has("answer_correct", "source_unhealthy") == [] and has() == []


def test_a_belief_that_disagrees(monkeypatch):
    b = Board()
    v = lambda verdict, sub=None: {"verdict": verdict, "sub_cause": sub, "rule": "r"}  # noqa: E731
    class B(Sure):
        def __init__(self, top, p):
            super().__init__(p, 0.1)
            self.top, self.p_, self.seen = top, p, {}
        def ranked(self):
            return [(self.top, self.p_)]
    dissent = b.cfg.threshold("dissent_belief", 0.8)
    agrees = lambda top, p, *verdict: friday._agrees(b.cfg, B(top, p), v(*verdict))  # noqa: E731
    assert agrees("data_wrong", 0.99, "data_wrong") and not agrees("data_wrong", 0.99, "belief_wrong") and not agrees("data_wrong", dissent, "belief_wrong") and agrees("data_wrong", dissent - 0.01, "belief_wrong") and not agrees("ai_wrong:wrong_filter", 0.99, "ai_wrong", "wrong_time_window") and agrees("ai_wrong:wrong_time_window", 0.99, "ai_wrong", "wrong_time_window")


class Open:
    """A belief of three causes, with what on the board tells two of them apart."""
    def __init__(self, ps, apart=None, needs=None):
        self.p, self.apart, self.needs = ps, apart, needs

    def ranked(self):
        return sorted(self.p.items(), key=lambda kv: -kv[1])

    def separates(self, alt, leader):
        return self.apart

    def would_separate(self, alt, leader, agents=None):
        return self.needs


@pytest.mark.parametrize("p, apart, broken, hold, word", [(0.25, None, False, True, "stands"), (0.24, None, False, False, "stands"), (0.25, ("forensic", "window", 1.0), False, False, "refuted"), (0.25, ("forensic", "window", 0.9), False, True, "stands"), (0.25, ("forensic", "window", 3.0), True, True, "stands")])
def test_an_alternative_nothing_rules_out(p, apart, broken, hold, word):
    b = Board()
    case = b.case("investigate")
    belief = Open({"ai_wrong:wrong_source": 0.6, "data_wrong": p, "no_fault" if "no_fault" in reasoning.HYPOTHESES else "belief_wrong": 0.04}, apart)
    assert friday._challenge(b.store, case["case_id"], belief, [], broken) == ["alternative_not_ruled_out"] * hold
    asked, answers = b.store.select("messages", {"kind": "challenge"}), b.store.select("messages", {"kind": "rebuttal"})
    assert len(asked) == 1 and asked[0]["payload"]["against"] == "ai_wrong:wrong_source" and [a["payload"]["outcome"] for a in answers] == [word] and answers[0]["reply_to"] == asked[0]["message_id"]
    friday._challenge(b.store, case["case_id"], Open({"ai_wrong:wrong_source": 0.6, "data_wrong": 0.05, "belief_wrong": 0.3}, None, "lineage"), ["lineage"])
    assert [m["payload"].get("needs") for m in b.store.select("messages", {"kind": "rebuttal"}, order="seq asc")][1:] == ["lineage", "lineage"]


def test_a_test_that_broke_the_explanation(monkeypatch):
    held = lambda outcome: Room(monkeypatch, verifier=[WRONG], lineage=[HEALTHY], diagnoser=[CAUSE], sceptic=[F("sceptic_test", 0.85, against="wrong_source", test="second_route", outcome=outcome)])  # noqa: E731
    (broke, one), (stood, two) = ((r, r.go()["hold"]) for r in map(held, ("broke", "survived")))
    assert "sceptic" in broke.sent and "sceptic" in stood.sent and set(one) > set(two)
    assert friday._broken([{"claim": "sceptic_test", "value": {"outcome": "broke"}}]) and not friday._broken([{"claim": "sceptic_test", "value": {"outcome": "survived"}}, {"claim": "x", "value": {"outcome": "broke"}}])


def test_what_a_report_says_of_a_finding():
    d = lambda *vs: friday._detail([{"value": v} for v in vs])  # noqa: E731
    assert d(None, {"kind": ""}, {"reason": "no_route", "kind": "window"}) == "window" and d({"sub_cause": "x", "kind": "y"}) == "x" and d({"kind": 5}) == "" and d() == "" and d({"direction": "higher"}) == "higher"


def test_a_ruling_on_the_question_does_not_keep_the_agents_from_looking(monkeypatch):
    r = Room(monkeypatch, verifier=[WRONG])
    r.add("precedents", state="active", binding=True, pattern_key="revenue", verdict="org_disagrees", sub_cause=None, cases=["x"], case_count=1, metric="revenue", domain="sales")
    out = r.go()
    assert out["settled"] is None and {"verifier", "lineage"} <= set(r.sent) and r.said("plan")[0]["payload"]["reason"] == "information_gain" and r.said("challenge")


def test_a_brief_only_from_a_model_that_may_be_used(monkeypatch):
    asked = []
    monkeypatch.setattr(friday.llm, "ask", lambda store, cfg, platform, agent, case_id, kind, prompt, facts, schema: asked.append((kind, facts)) or (None, {"status": "injection", "model": "m", "cost": 0.0}))
    r = Room(monkeypatch, flags={"hosted_models": False, "reruns": True}, verifier=[WRONG])
    r.go()
    assert asked == []
    r = Room(monkeypatch, flags={"hosted_models": True, "reruns": True}, verifier=[WRONG])
    r.go()
    g = [x for x in r.store.select("guard_events") if x["rule"] == "model_output_injection"]
    assert [k for k, _ in asked] == ["brief"] and "answer_incorrect" in asked[0][1]["claims"] and len(asked[0][1]["belief"]) == 4 and [(x["agent"], x["severity"]) for x in g] == [("friday", "note")]


# ---- after the verdict: how far does it reach ------------------------------------------------------------------------------
REGION = F("failure_region", 0.8, 1.5, tested=6, failed=4, failing_keys=["k1", "revenue"], passing_keys=[], failing_kinds=["segment"], assets=["a.b"], rounds=2)
MAPPED = {"verdict": "ai_wrong", "sub_cause": "wrong_source", "rule": "ai_wrong", "contributing": []}


def hunted(monkeypatch, verdict=MAPPED, says=(REGION,), over=None, before=None):
    r = Room(monkeypatch, over, verifier=[WRONG], diagnoser=[CAUSE], hunter=says)
    r.go()
    r.sent.clear()
    if before:
        before(r)
    return r, friday.map_reach(r.store, r.cfg, Quiet(r.cfg, r.store), r.c, verdict)


def test_the_reach_is_mapped_once_the_fault_is_settled(monkeypatch):
    r, got = hunted(monkeypatch)
    assert r.sent == ["hunter"] and (got["tested"], got["failed"]) == (6, 4)
    assert r.said("dispatch")[-1]["recipient"] == "hunter" and r.said("dispatch")[-1]["payload"]["after"] == "verdict"
    assert r.said("report")[-1]["sender"] == "hunter" and r.said("report")[-1]["cost"] == 1.5 and friday.health(r.store, "hunter")["runs"] == 1
    again = friday.map_reach(r.store, r.cfg, Quiet(r.cfg, r.store), r.c, MAPPED)
    assert again == got and r.sent == ["hunter"], "a step that is tried again pays for one map"


@pytest.mark.parametrize("verdict, over, before, reason", [
    ({**MAPPED, "verdict": "data_wrong", "sub_cause": None}, None, None, "nothing_to_map"), ({**MAPPED, "verdict": "org_disagrees"}, None, None, "nothing_to_map"),
    (MAPPED, None, lambda r: friday.suspend(r.store, "hunter", "ann", "It asks the wrong questions."), "agent_suspended"), (MAPPED, None, lambda r: controls.set_stop(r.store, True, "ann", "Stop for now."), "stop_switch_on"),
    (MAPPED, {"budget": {"case_cost_cap": 2.2}}, None, "case_budget_reached"), ({**MAPPED, "rule": "known_pattern"}, None, None, None), (None, None, None, None)])
def test_no_reach_is_mapped_where_nobody_would_use_it_or_nobody_may_pay(monkeypatch, verdict, over, before, reason):
    r, got = hunted(monkeypatch, verdict, over=over, before=before)
    assert got == {} and "hunter" not in r.sent and r.skipped().get("hunter") == reason


def test_a_verdict_stands_when_the_map_falls_over(monkeypatch):
    r, got = hunted(monkeypatch, says=KeyError("x"))
    g, = r.store.select("guard_events")
    assert got == {} and (g["agent"], g["rule"]) == ("hunter", "crashed") and not r.store.count("findings", {"agent": "hunter"})
    with pytest.raises(TRANSIENT[0]):
        hunted(monkeypatch, says=TRANSIENT[0]("x"))
