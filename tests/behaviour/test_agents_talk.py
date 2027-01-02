"""What a person reads of the agents' work: every message in words, who moved the belief and by how much, who gave way, what is being
looked into now, and what each agent was worth."""
import re
from datetime import timedelta

import pytest

from app.backend import agents_view, exchange
from core import util
from tests.behaviour.desk import START, Board



def msg(kind, payload=None, sender="friday", to="friday", **more):
    return {"message_id": more.pop("id", "m1"), "case_id": "case_1", "kind": kind, "sender": sender, "recipient": to, "payload": payload, "reply_to": None, "cost": 0.0, "time": "t", "seq": 1, **more}


def says(kind, payload=None, **more):
    text = exchange.says(msg(kind, payload, **more))
    assert text and (text[0].isupper() or text[0] in '"0123456789') and text[-1] in ".?!" and not re.search(r"\b[a-z]+_[a-z]+", text), text
    return text


# ---- one message -------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind, field, more, values", [
    ("plan", "reason", {"steps": ["verifier"], "top": "data_wrong", "p": 0.3}, ["playbook", "precedent", "known_pattern", None]),
    ("skip", "reason", {"agent": "hunter"}, ["cannot_change_the_outcome", "agent_suspended", "case_budget_reached", "nothing_to_map", "cause_already_settled", "stop_switch_on", "no_model_or_genie_code", "another_reason"]),
    ("guard", "rule", {"agent": "hunter"}, ["confidence_above_record", "out_of_charter_claim", "evidence_points_nowhere", "over_budget", "crashed", "contradiction", "another_rule"]),
    ("rebuttal", "outcome", {"alternative": "data_wrong", "by": "source: healthy", "needs": "lineage"}, ["refuted", "stands", "untestable", "other"]),
    ("learn", "what", {"truth": "data_wrong", "n": 2, "scope": "finance"}, ["proposal", "overturned_verdict", "confirmed_case", "another"])])
def test_every_reason_is_said_in_its_own_words(kind, field, more, values):
    said = [says(kind, {**more, field: v}) for v in values]
    assert len(set(said)) == len(values)


def test_the_figures_a_message_carries():
    assert all(x in says("plan", {"steps": ["verifier", "lineage"], "top": "data_wrong", "p": 0.31}) for x in ("2 agents", "Verifier", "31%")) and "1 agent " in says("plan", {"steps": ["verifier"]}) and says("plan", {}) and "nothing yet" in says("plan", {})
    belief = says("belief", {"top": "data_wrong", "p": 0.6, "runner_up": "belief_wrong", "p2": 0.25})
    assert belief.index("60%") < belief.index("25%") and "Verifier" in says("dispatch", {"gain": 0.3}, to="verifier")
    low, high, none = (says("dispatch", {"gain": g}, to="verifier") for g in (0.0049, 0.005, None))
    assert low == none != high
    assert "3 steps" in says("handoff", {"steps": 3}) and "1 step" in says("handoff", {"steps": 1}) and says("handoff", {"steps": 3, "hold": ["x"]}) != says("handoff", {"steps": 3}) and "0 steps" in says("handoff", None)
    learnt = says("learn", {"what": "confirmed_case", "truth": "data_wrong", "scope": "finance", "n": 2})
    assert "2 confirmed cases" in learnt and "inance" in learnt and all(", in " not in says("learn", {"what": "confirmed_case", "truth": "data_wrong", "scope": s, "n": 1}) for s in (None, "", "*", "all domains"))
    assert "4 past verdicts" in says("learn", {"what": "proposal", "scope": "r1", "n": 4})


def test_who_decides():
    """Agreement, doubt and a case nobody can settle are told apart, and a doubt names both sides."""
    agree, doubt = says("consensus", {"verdict": "data_wrong"}), says("dissent", {"rules": "data_wrong", "belief": "belief_wrong", "p": 0.7})
    none, open_ = says("consensus", {"verdict": "unresolved", "sub_cause": "wrong_source"}), says("dissent", {"rule": "none", "rules": "unresolved", "belief": "belief_wrong", "p": 0.7})
    assert len({agree, doubt, none, open_}) == 4 and "70%" in doubt and "70%" in open_ and exchange.called("data_wrong") in doubt and exchange.called("belief_wrong") in doubt and exchange.called("wrong_source") not in none
    assert exchange.called("wrong_source") in says("consensus", {"verdict": "ai_wrong", "sub_cause": "wrong_source"}) and exchange.called("data_wrong") in says("escalate", {"truth_then": "data_wrong", "reason": "x"}) and says("escalate", {"reason": "low_confidence"}) and says("something_new")
    asked = says("challenge", {"alternative": "data_wrong", "against": "belief_wrong", "would_show": "source: unhealthy"})
    assert exchange.SEEN["source"]["unhealthy"] in asked and "Lineage" in says("rebuttal", {"outcome": "untestable", "alternative": "data_wrong", "needs": "lineage"}) and says("rebuttal", {"outcome": "untestable", "alternative": "data_wrong"})


def test_what_an_observation_looks_like():
    """Every outcome the belief can be told of has words of its own."""
    for variable, outcomes in exchange.SEEN.items():
        assert len(set(outcomes.values())) == len(outcomes) and all(exchange.seen(variable, o) == words for o, words in outcomes.items())
    told = [exchange.seen("cause", "cause:x:data_wrong"), exchange.seen("cause", "none"), exchange.seen("deep", "inconclusive"), exchange.seen("deep", "supports:data_wrong"), exchange.seen("other", "thing")]
    assert len(set(told)) == 5 and exchange.called("data_wrong") in told[0] and exchange.called("data_wrong") in told[3] and exchange.called("inconclusive") not in told[2]


# ---- a case as a story --------------------------------------------------------------------------------------------------------------
def b(after, step=0, **p):
    full = {"data_wrong": 0.0, "belief_wrong": 0.0, "org_disagrees": 0.0, **p}
    return {"step": step, "after": after, "posterior": full, "top": max(full, key=full.get), "entropy": 1.0, "case_id": "case_1"}


def f(agent, claim, value=None, **more):
    return {"finding_id": "f", "agent": agent, "claim": claim, "value": value or {}, "case_id": "case_1", "evidence": [], "confidence": 0.9, **more}


def turn(findings, before, after):
    s = exchange.story([msg("report", {}, "lineage", cost=0.03)], [b("prior", **before), b("lineage", 1, **after)], findings)
    assert len(s["turns"]) == 1
    return s["turns"][0], s


def test_what_an_agent_moved():
    sick = f("lineage", "source_unhealthy", {"asset": "a.b", "check": "freshness"})
    t, s = turn([sick], {"data_wrong": 0.3, "belief_wrong": 0.5, "org_disagrees": 0.2}, {"data_wrong": 0.8, "belief_wrong": 0.1, "org_disagrees": 0.1})
    assert (t["before"], t["after"], t["moved"], t["changed"], t["quiet"], t["cost"]) == ({"cause": "belief_wrong", "p": 0.5}, {"cause": "data_wrong", "p": 0.8}, 0.5, True, False, 0.03) and len(t["found"]) == 1
    assert [(x["agent"], x["from"], x["to"], x["evidence"]) for x in s["turning"]] == [("lineage", t["before"], t["after"], t["found"])] and s["quiet"] == [] and all(x in t["sentence"] for x in ("80%", "50%"))
    t, s = turn([], {"data_wrong": 0.5, "belief_wrong": 0.5}, {"data_wrong": 0.52, "belief_wrong": 0.48})
    assert t["quiet"] and s["quiet"] == ["lineage"] and s["turning"] == [] and t["moved"] == 0.02 and "%" not in t["sentence"]
    edge, _ = turn([], {"data_wrong": 0.75, "belief_wrong": 0.25}, {"data_wrong": 0.75 + exchange.STILL, "belief_wrong": 0.25 - exchange.STILL})
    assert not edge["quiet"] and "75%" in edge["sentence"] and "78%" in edge["sentence"]
    down, _ = turn([], {"data_wrong": 0.9, "belief_wrong": 0.1}, {"data_wrong": 0.6, "belief_wrong": 0.4})
    assert down["sentence"].index("90%") < down["sentence"].index("60%") and down["sentence"].replace("less", "more").split(":")[0] == edge["sentence"].split(":")[0]
    behind, _ = turn([], {"data_wrong": 0.6, "belief_wrong": 0.4}, {"data_wrong": 0.6, "org_disagrees": 0.4})
    assert behind["moved"] == 0.4 and behind["sentence"].count("%") == 1 and not behind["quiet"]


def test_what_counts_as_news():
    same = {"data_wrong": 0.5, "belief_wrong": 0.4}
    quiet, _ = turn([f("lineage", "source_healthy", {"asset": "a.b"}), f("lineage", "skipped", {"reason": "x"})], same, same)
    assert quiet["quiet"] and len(quiet["found"]) == 1, "one routine line stands for all"
    trial = lambda outcome: f("lineage", "experiment", {"kind": "as_it_was", "outcome": outcome, "hypothesis": "data_wrong"})  # noqa: E731
    for outcome, silent in (("supports", False), ("refutes", True)):
        t, _ = turn([trial(outcome)], same, same)
        assert t["quiet"] is silent and [x["outcome"] for x in t["trials"]] == [outcome] and t["found"] == []
    news, _ = turn([f("lineage", "source_unhealthy", {"asset": "a.b", "check": "quality"}), f("lineage", "source_healthy", {"asset": "c.d"}), f("other", "source_unhealthy", {"asset": "x.y", "check": "quality"})], same, same)
    assert not news["quiet"] and len(news["found"]) == 1 and "x.y" not in news["found"][0]
    first = exchange.story([msg("report", {}, "reader")], [], [])["turns"][0]
    assert (first["before"], first["sentence"], first["moved"]) == (None, None, 0.0)


@pytest.mark.parametrize("kind, outcome, gave", [("objection", "conceded", "lineage"), ("objection", "upheld", "sceptic"), ("objection", "open", None), ("challenge", "refuted", "sceptic"), ("challenge", "stands", None), ("challenge", "untestable", None)])
def test_who_gave_way(kind, outcome, gave):
    asked = msg(kind, {"alternative": "data_wrong", "against": "belief_wrong", "would_show": "source: unhealthy", "reason": "x", "claim": "source_healthy"}, "sceptic", "lineage", id="q")
    reply = msg("answer" if kind == "objection" else "rebuttal", {"outcome": outcome, "alternative": "data_wrong"}, "lineage", "sceptic", id="r", reply_to="q")
    other = msg("rebuttal", {"outcome": "stands"}, "reader", id="s", reply_to="elsewhere")
    e, = exchange.story([asked, reply, other], [], [])["exchanges"]
    assert (e["from"], e["to"], e["by"], e["outcome"], e["gave_way"], e["about"]) == ("sceptic", "lineage", "lineage", outcome, gave, "data_wrong") and e["answers"] and e["asks"]
    silent, = exchange.story([asked], [], [])["exchanges"]
    assert (silent["outcome"], silent["by"], silent["answers"], silent["gave_way"]) == ("unanswered", None, None, None) and silent["sentence"] != e["sentence"]


# ---- now -----------------------------------------------------------------------------------------------------------------------------------
def test_what_is_being_looked_into():
    d = Board()
    assert exchange.live(d.store) == {"now": [], "waiting": 0, "held_up": 0, "usual_ms": None}
    a, z = d.case("investigate"), d.case("investigate")
    at = lambda m: util.iso(START + timedelta(minutes=m))  # noqa: E731
    work = lambda subject, state, m, **more: d.add("work", **{"subject": subject, "state": state, "kind": "advance", "attempts": 1, "priority": 1, "updated_at": at(m), "waiting_on": None, **more})  # noqa: E731
    work(z["case_id"], "leased", 1, attempts=2), work(a["case_id"], "leased", 4), work("case_q", "queued", 0), work("case_r", "queued", 0), work("case_w", "queued", 0, waiting_on="warehouse"), work("case_d", "dead", 0), work("bench_1", "leased", 0, kind="bench")
    for k, (agent, claim, value) in enumerate((("reader", "no_expectation", {}), ("lineage", "source_unhealthy", {"asset": "a.b", "check": "quality"}), ("lineage", "sql_part", {"part": "source", "outcome": "same"}), ("reader", "skipped", {"reason": "x"}))):
        d.add("findings", case_id=a["case_id"], agent=agent, claim=claim, value=value, created_at=at(k), evidence=[], confidence=0.9)
    for ms, statements, days, result in ((100, 60, 0, "done"), (300, 51, 1, "done"), (900, 90, 2, "done"), (5, 50, 0, "done"), (7, 99, 8, "done"), (8, 99, 0, "postponed"), (None, 99, 0, "done")):
        d.add("work_runs", duration_ms=ms, statements=statements, finished_at=util.iso(START - timedelta(days=days)), result=result)
    now = exchange.live(d.store)
    assert [r["case_id"] for r in now["now"]] == [z["case_id"], a["case_id"]] and (now["waiting"], now["held_up"], now["usual_ms"]) == (2, 1, 300), "the one that has waited longest stands first"
    first, second = now["now"]
    assert (first["agents"], first["last"], first["attempts"], first["since"]) == ([], None, 2, at(1)) and second["agents"] == ["reader", "lineage"] and "a.b" in second["last"] and (second["state"], second["domain"], second["trigger"]) == ("investigate", "finance", "thumb_down")


def test_what_each_agent_was_worth():
    d = Board()
    x, y, z = d.case("review"), d.case("act"), d.case("act")
    d.verdict(x, "data_wrong", None, support={"for": ["source_unhealthy.material", "answer_correct"], "against": ["no_expectation"]})
    d.verdict(y, "ai_wrong", "wrong_source", support={"for": ["source_unhealthy"], "against": []}), d.verdict(z, "unresolved", None, support=None)
    for c, agent, claim in ((x, "lineage", "source_unhealthy"), (x, "lineage", "lineage_checked"), (x, "verifier", "answer_correct"), (x, "reader", "no_expectation"), (y, "lineage", "source_unhealthy"), (z, "reader", "no_expectation"), ({"case_id": "case_gone"}, "reader", "no_expectation")):
        d.add("findings", case_id=c["case_id"], agent=agent, claim=claim, value={}, evidence=[], confidence=0.9)
    for c, steps in ((x, [("prior", "belief_wrong"), ("lineage", "data_wrong"), ("verifier", "data_wrong")]), (y, [("prior", "data_wrong"), ("lineage", "belief_wrong"), ("verifier", "ai_wrong:wrong_source")]), ({"case_id": "case_gone"}, [("prior", "a"), ("reader", "b")])):
        for n, (after, top) in enumerate(steps):
            d.add("beliefs", case_id=c["case_id"], step=n, after=after, top=top, posterior={top: 1.0}, entropy=1.0)
    got = exchange.contribution(d.store)
    short = {a: (r["cases"], r["used"], r["against"], r["turned"]) for a, r in got.items()}
    assert short == {"lineage": (2, 2, 0, 1), "verifier": (1, 1, 0, 1), "reader": (2, 0, 1, 0)} and got["lineage"]["claims"] == [{"claim": "source_unhealthy", "verdicts": 2}] and got["reader"]["claims"] == []


# ---- the pages -------------------------------------------------------------------------------------------------------------------------------
def post(d, case, kind, minute=0, **more):
    return d.add("messages", **{"case_id": case["case_id"], "kind": kind, "sender": "friday", "recipient": "friday", "payload": {}, "seq": minute, "cost": 0.0, "time": util.iso(START + timedelta(minutes=minute)), **more})


def test_a_report_says_what_was_found():
    d = Board()
    x = d.case("act")
    post(d, x, "report", 2, sender="lineage", payload={"claims": ["source_unhealthy"]}), d.add("findings", case_id=x["case_id"], agent="lineage", claim="source_unhealthy", value={"asset": "a.b", "check": "quality"}, evidence=[], confidence=0.9)
    assert all("a.b" in agents_view.board(d.store, c)["messages"][0]["text"] for c in (None, x["case_id"]))


def test_the_board_of_messages():
    d = Board()
    x, y = d.case("review", sub_cause="wrong_source", cause="ai_wrong"), d.case("act")
    post(d, x, "dispatch", 1, recipient="analyst"), post(d, x, "report", 2, sender="lineage", payload={"claims": ["source_unhealthy"]}), post(d, x, "handoff", 3, payload={"steps": 2, "cost": 0.4, "hold": ["low"]}), post(d, y, "handoff", 4, payload={"steps": 1}), post(d, y, "handoff", 5, payload={"steps": 7})
    d.add("findings", case_id=x["case_id"], agent="lineage", claim="source_unhealthy", value={"asset": "a.b", "check": "quality"}, evidence=[], confidence=0.9), d.add("findings", case_id=x["case_id"], agent="lineage", claim="lineage_checked", value={"asset": "q.q"}, evidence=[], confidence=0.9)
    page = agents_view.board(d.store)
    assert [m["kind"] for m in page["messages"]] == ["dispatch", "report", "handoff", "handoff", "handoff"] and "a.b" in page["messages"][1]["text"] and "q.q" not in page["messages"][1]["text"] and page["messages"][1]["trials"] == [] and page["totals"] == {"messages": 5, "investigations": 2}
    threads = {t["case_id"]: t for t in page["threads"]}
    assert (threads[x["case_id"]]["messages"], threads[x["case_id"]]["steps"], threads[x["case_id"]]["cost"], threads[x["case_id"]]["hold"], threads[x["case_id"]]["deep"], threads[x["case_id"]]["sub_cause"]) == (3, 2, 0.4, ["low"], True, "wrong_source") and (threads[y["case_id"]]["steps"], threads[y["case_id"]]["hold"], threads[y["case_id"]]["deep"]) == (7, [], False)
    assert [m["case_id"] for m in agents_view.board(d.store, y["case_id"])["messages"]] == [y["case_id"]] * 2 and len(agents_view.board(d.store, limit=2)["messages"]) == 2 and agents_view.board(d.store, limit=2)["messages"][-1]["seq"] == 5 and set(page["cases"]) == {x["case_id"], y["case_id"]} and page["cases"][x["case_id"]]["cause"] == "ai_wrong"
    assert agents_view.board(d.store, limit=1)["threads"][-1]["domain"] == "finance", "a thread whose messages are not on the page still says what its case is"


def test_one_investigation():
    d = Board()
    x = d.case("review")
    for n, p in enumerate(({"data_wrong": 0.5, "belief_wrong": 0.3, "org_disagrees": 0.2}, {"data_wrong": 0.1, "belief_wrong": 0.2, "org_disagrees": 0.3, "a": 0.25, "b": 0.15})):
        d.add("beliefs", case_id=x["case_id"], step=n, after="reader", top=max(p, key=p.get), posterior=p, entropy=1.0)
    d.add("findings", case_id=x["case_id"], agent="analyst", claim="deep_dive", value={"outcome": "inconclusive"}, evidence=[], confidence=0.9)
    d.add("findings", case_id=x["case_id"], agent="lineage", claim="experiment", value={"kind": "as_it_was", "outcome": "supports"}, evidence=[], confidence=0.9), post(d, x, "report", 1, sender="lineage", payload={"claims": ["experiment"]})
    got = agents_view.investigation(d.store, x["case_id"])
    assert got["lead"] == ["org_disagrees", "a", "belief_wrong", "b"] and [s["step"] for s in got["beliefs"]] == [0, 1] and got["deep_dive"] == [{"outcome": "inconclusive"}] and got["notes"] is None and got["messages"][0]["text"].startswith("1 trial") and len(got["messages"][0]["trials"]) == 1
    empty = agents_view.investigation(d.store, "case_none", d.store)
    assert (empty["lead"], empty["messages"], empty["notes"], empty["beliefs"]) == ([], [], [], [])
    d.add("deliberations", case_id=x["case_id"], agent="analyst", model="m", purpose="p", narrative="Why.", screened=None, cost=0.1)
    assert agents_view.investigation(d.store, x["case_id"], d.store)["notes"][0]["narrative"] == "Why."


def test_the_console():
    d = Board()
    zero = agents_view.console(d.store, d.cfg)
    assert zero["stats"]["investigations"] == 0 == zero["stats"]["avg_steps"] == zero["stats"]["avg_bits_removed"] and zero["stats"]["certainty"] == [] and [r["agent"] for r in zero["roster"]] == agents_view.AGENT_ORDER and all(r["spent"] == 0 and r["calibration"] is None and r["contribution"] is None and r["model"] is None for r in zero["roster"])
    x, y = d.case("review"), d.case("act")
    post(d, x, "handoff", 1, payload={"steps": 2, "cost": 0.4, "hold": ["low", "novel"]}), post(d, y, "handoff", 2, payload={"steps": 5, "cost": 0.11, "hold": ["low"]}), post(d, y, "handoff", 3, payload={"steps": 1}), post(d, x, "skip", 1, payload={"reason": "r1"}), post(d, x, "skip", 2, payload={"reason": "r1"}), post(d, y, "skip", 2, payload={"reason": "r2"})
    for kind, n in (("consensus", 1), ("dissent", 2), ("challenge", 3), ("objection", 4)):
        for _ in range(n):
            post(d, x, kind)
    for c, steps in ((x, [(2.0, 0.5), (1.5, 0.6), (0.5, 0.9)]), (y, [(2.0, 0.4), (1.75, 0.7)])):
        for n, (bits, p) in enumerate(steps):
            d.add("beliefs", case_id=c["case_id"], step=n, after=["prior", "verifier", "lineage"][n], top="a", posterior={"a": p, "b": 1 - p}, entropy=bits)
    for cost in (0.1, 0.25, None):
        d.add("findings", case_id=x["case_id"], agent="verifier", claim="answer_correct", value={}, evidence=[], confidence=0.9, cost=cost)
    d.add("memory", kind="calibration", scope="verifier", value={"n": 8, "hits": 6, "brier": 1.0, "bins": {"0.9": [5, 6], "0.7": [1, 2], "0.5": [0, 0]}}, weight=1.0)
    d.add("deliberations", agent="analyst", model="m", screened="left out", cost=0.1), d.add("deliberations", agent="analyst", model="m", screened=None, cost=0.1)
    got = agents_view.console(d.store, d.cfg)
    s = got["stats"]
    assert (s["investigations"], s["held"], s["avg_steps"], s["avg_cost"], s["avg_bits_removed"], s["consensus"], s["dissent"], s["challenges"], s["objections"], s["model_calls"], s["model_rejected"], s["certainty"]) == (3, 2, 2.7, 0.17, 0.88, 1, 2, 3, 4, 2, 1, [0.7, 0.9])
    assert got["holds"] == [{"reason": "low", "count": 2}, {"reason": "novel", "count": 1}] and got["skips"] == [{"reason": "r1", "count": 2}, {"reason": "r2", "count": 1}] and {g["agent"]: (g["bits"], g["runs"]) for g in got["gain"]} == {"verifier": (0.375, 2), "lineage": (1.0, 1)}
    v = next(r for r in got["roster"] if r["agent"] == "verifier")
    assert v["spent"] == 0.35
    assert (v["calibration"]["n"], v["calibration"]["hit_rate"], v["calibration"]["brier"], v["calibration"]["bins"]) == (8, 0.75, 0.125, [{"confidence": 0.7, "n": 2, "hit_rate": 0.5}, {"confidence": 0.9, "n": 6, "hit_rate": 0.833}])


def test_what_was_learnt():
    d = Board()
    mem = lambda kind, scope, value, weight=1.0: d.add("memory", kind=kind, scope=scope, value=value, weight=weight)  # noqa: E731
    mem("prior", "finance", {"data_wrong": 30, "belief_wrong": 1}), mem("likelihood", "verifier", {"data_wrong": {"correct": 2, "incorrect": 1}, "belief_wrong": {"correct": 4}}), mem("playbook", "k", {"n": 4, "decisive": {"lineage": 3, "verifier": 1}, "truth": {"data_wrong": 3, "belief_wrong": 1}})
    for k, truth in enumerate(("data_wrong", "data_wrong", "belief_wrong")):
        mem("absorbed", f"case_{k}", {"truth": truth})
    mem("lesson", "s", {"note": "n"}), mem("calibration", "verifier", {"n": 0, "hits": 0, "brier": 0, "bins": {}})
    d.add("proposals", kind="threshold", target="t", change={"from": 0.7, "to": 0.8}, state="proposed", replay={}), d.add("proposals", kind="threshold", target="t", change={"from": 0.7, "to": 0.9}, state="approved", replay={})
    for k in range(42):
        d.add("eval_runs", subject="current", time=util.iso(START + timedelta(days=k)), metrics={"n": 0 if k == 41 else 9, "accuracy": k / 100}, passed=True)
    d.add("activity_log", actor="ann", action="proposal.approved", subject="p", detail={"from": 1, "secret": 2})
    got = agents_view.learning(d.store, d.cfg)
    assert got["counts"] == {"cases_learned_from": 3, "observations": 7, "playbooks": 1, "lessons": 1, "proposals_waiting": 1} and got["truths"] == [{"hypothesis": "data_wrong", "count": 2}, {"hypothesis": "belief_wrong", "count": 1}]
    p, = got["priors"]
    assert (p["domain"], p["cases"], len(p["shift"])) == ("finance", 31, 5) and p["shift"][0]["hypothesis"] == "data_wrong" and p["shift"][0]["learned"] > p["shift"][0]["design"] and p["sentence"]
    assert got["playbooks"] == [{"key": "k", "cases": 4, "decisive": "lineage", "share": 0.75, "truth": "data_wrong"}] and got["calibration"][0]["hit_rate"] is None is got["calibration"][0]["brier"] and [t["accuracy"] for t in got["trend"]] == [k / 100 for k in range(1, 41)] and got["changes"][0]["detail"] == {"from": 1} and len(got["proposals"]) == 2


@pytest.mark.parametrize("change, replay, holds, lacks", [({"from": "1", "to": "2"}, {"cases": 70, "extra_reviews": 3}, ("70", "3 more", "2 instead of 1"), ("fewer",)), ({"from": "1", "to": "2"}, {"cases": 70, "extra_reviews": -3}, ("70", "3 fewer"), ("more", "-3")), ({"from": "1", "to": "2"}, {"cases": 70, "extra_reviews": 0}, ("70", "as many"), ()),
                                                          ({"from": "1", "to": "2"}, {}, ("2 instead of 1",), ("labelled",)), ({"from": "1", "to": "2"}, {"extra_reviews": 3}, ("2 instead of 1",), ("3 more",))])
def test_a_set_of_rules_that_is_proposed(change, replay, holds, lacks):
    text = agents_view.proposal_sentence({"kind": "rule_set", "target": "2", "change": change, "replay": replay})
    assert all(x in text for x in holds) and not any(x in text for x in lacks) and agents_view.proposal_sentence({"kind": "rule_set", "target": "2", "change": {**change, "back": True}, "replay": replay}) != text


def test_other_proposals():
    say = lambda kind, change, target="r1": agents_view.proposal_sentence({"kind": kind, "target": target, "change": change, "replay": None})  # noqa: E731
    full = say("metric_ruling", {"metric": "net_revenue", "domain": "finance", "effective_from": "2026-11-02T00:00:00Z", "expires_at": "2027-01-31T00:00:00Z"})
    assert full.index("2026-11-02") < full.index("2027-01-31") and "T00" not in full and "inance" in full and "20" not in say("metric_ruling", {"metric": "net_revenue"}) and "every subject area" in say("metric_ruling", {"metric": "net_revenue"})
    text = say("threshold", {"from": 0.7, "to": 0.8})
    assert text.index("0.8") < text.index("0.7") and len({say("rule_review", {}), say("something", {}), text}) == 3 and say("rule_review", None)


def test_the_quality_page(monkeypatch):
    from core import evals
    d = Board()
    monkeypatch.setattr("app.backend.product.rule_sets", lambda store: [])
    empty = agents_view.quality(d.store, d.cfg)
    assert empty["current"] is None and empty["sweep"] == [] and empty["set"] == {"size": 0, "min_items": evals.MIN_ITEMS, "labels": [], "sources": [], "newest": None} and empty["may_go_back"] is False
    for k, (label, source) in enumerate((("data_wrong", "reviewer"), ("data_wrong", "proof"), ("belief_wrong", "reviewer"))):
        d.add("eval_set", label=label, source=source, frozen_at=util.iso(START + timedelta(days=k)))
    monkeypatch.setattr(evals, "score", lambda items, rules, t, always: {"review_rate": t, "escaped": 0.1, "accuracy": 0.9} if t != 0.5 else None)
    for k, subject in enumerate(("current", "what_if", "current", "evidence", "prop_1")):
        d.add("eval_runs", subject=subject, time=util.iso(START + timedelta(hours=k)), metrics={"n": k, "ids": ["x"], "was_right": ["x"]}, passed=bool(k), reasons=[], label="l", by="ann", candidate={})
    got = agents_view.quality(d.store, d.cfg)
    assert got["set"]["labels"][0] == {"label": "data_wrong", "n": 2} and got["set"]["sources"][0] == {"source": "reviewer", "n": 2} and got["set"]["newest"] == util.iso(START + timedelta(days=2)) and {k: v for k, v in got["current"]["metrics"].items() if v} == {"n": 2} and "needs_labels" in got["current"]["metrics"] and [h["kind"] for h in got["history"]] == ["proposal", "evidence", "current", "what_if", "current"]
    assert len(got["sweep"]) == 9 and [s["threshold"] for s in got["sweep"] if s["current"]] == [d.cfg.threshold("review_confidence", 0.7)]
