"""The case page: every cause, every part of the SQL, what comes next, and the change that would alter the verdict."""
import itertools
import random
import re
from pathlib import Path

import pytest

from board.findings import CLAIMS, Finding
from board.schema import CASE_STATES, FIX_STATES, FIX_TYPES
from core import dossier, replay, truth
from core.config import Config
from rules import engine, precedents
from product import stores

CFG = Config.load()
AT = "2026-12-01T10:00:00.000Z"


def _built(world):
    s, out = world.store, []
    for c in s.select("cases"):
        found, said = s.select("findings", {"case_id": c["case_id"]}, order="created_at asc"), s.select("verdicts", {"case_id": c["case_id"]}, order="created_at asc")
        if said:
            out.append((c, found, said[-1], dossier.build(s, world.cfg, c, found, said)))
    return out


def test_the_change_that_would_alter_the_verdict_does_alter_it(stage2):
    """Run the rules again, by themselves, on the findings with the change made: the verdict must be the one the page promises,
    and no smaller change may do it."""
    s, n, two = stage2.store, 0, 0
    rules, least = engine.active_rules(s), stage2.cfg.threshold("review_confidence", 0.7)
    for case, found, verdict, page in _built(stage2):
        change, why = replay.shortest(found, verdict, rules, precedents.for_case(s, case), least)
        assert (change is None) == bool(why) and page["would_change_note"] == why
        if not change:
            continue
        rows = found
        for e in change["edits"]:
            rows = replay.apply(rows, e)
        then = engine.decide(rows, rules, precedents=precedents.for_case(s, case), review_threshold=least)
        assert (then["verdict"], then["sub_cause"]) == (change["verdict"], change["sub_cause"]) != (verdict["verdict"], verdict["sub_cause"])
        assert page["would_change"]["sentence"].startswith("If ") and "edits" not in page["would_change"]
        n, two = n + 1, two + (len(change["edits"]) == 2)
        if len(change["edits"]) == 2:
            for e in replay._changes(found, []):
                one = engine.decide(replay.apply(found, e), rules, precedents=precedents.for_case(s, case), review_threshold=least)
                assert (one["verdict"], one["sub_cause"]) == (verdict["verdict"], verdict["sub_cause"])
    assert n >= 10
    print(f"\n{n} verdicts, {two} of them only by two changes")


def test_a_ruling_and_a_persons_verdict_are_not_talked_away():
    found = [{"finding_id": "f1", "agent": "verifier", "claim": "answer_incorrect", "value": {"answer_value": 1.0, "verified_value": 2.0}, "confidence": 0.9}]
    rules = engine.load_rules()
    now = engine.decide(found, rules)
    assert replay.shortest(found, {**now, "reviewer": "a@example.invalid", "rule": "human_review"}, rules, [], 0.7)[1].startswith("A person gave")
    assert replay.shortest(found, {**now, "verdict": "belief_wrong", "sub_cause": None}, rules, [], 0.7)[1].startswith("The rules in use today")


def test_every_cause_of_a_verdict_is_on_the_page_with_its_fix(stage3):
    seen = 0
    for case, _, verdict, page in _built(stage3):
        named = {str(x).split(":")[-1] for x in [verdict["sub_cause"] or verdict["verdict"], *(c["cause"] for c in verdict["contributing"] or [])]}
        assert {c["cause"].split(":")[-1] for c in page["causes"]} == named and [c["headline"] for c in page["causes"]] == [True] + [False] * (len(named) - 1)
        fixes = stage3.store.select("fixes", {"case_id": case["case_id"]})
        for c in page["causes"]:
            name = c["cause"].split(":")[-1]
            if case["state"] == "review":           # nothing is drafted until a person has confirmed the verdict
                assert c["fix_id"] is None and not [f for f in fixes if f["type"] not in truth.TELLING]
            elif name not in ("unresolved", "belief_wrong"):
                assert any(f["fix_id"] == c["fix_id"] and (f["cause"] or name) == name for f in fixes), (case["case_id"], c)
            assert c["sentence"].endswith(".") and "_" not in c["sentence"].replace(c["asset"] or "", "")
        seen += len(named) > 1
    print(f"\n{seen} cases with more than one cause")


def test_a_part_nobody_could_read_is_shown_as_not_read():
    rows = [{"part": p, "outcome": o, "expected": "a", "found": f, "relation": r} for p, o, f, r in itertools.product(dossier.SQL_PART, ("same", "different", "cannot_tell"), ("b", None), ("none", None, "unknown", "earlier"))]
    out = dossier.sql_parts(rows)
    assert len(out) == len(rows) and [r["outcome"] for r in out] == sorted((r["outcome"] for r in rows), key=["different", "cannot_tell", "same"].index)
    for r in out:
        assert ("not read" in r["sentence"]) == (r["outcome"] == "cannot_tell") and "None" not in r["sentence"] and r["label"] in r["sentence"]
    assert dossier.sql_parts([{"part": "window", "outcome": "a new word"}])[0]["outcome"] == "cannot_tell"


@pytest.mark.parametrize("seed", range(20))
def test_the_split_of_the_gap_adds_up(seed):
    rng = random.Random(seed)
    answer, right = rng.uniform(-1e6, 1e6), rng.uniform(-1e6, 1e6)
    names, share = rng.sample([p for p in dossier.GAP_PART if p != "unexplained"], rng.randint(1, 4)), 1.0
    parts = []
    for n in names:
        x = rng.uniform(-0.2, 0.6)
        share -= x
        parts.append({"part": n, "share": x, **({"value": x * (answer - right)} if rng.random() < 0.5 else {})})
    if rng.random() < 0.5:
        parts.append({"part": "unexplained", "share": share, "value": share * (answer - right)})
    g = dossier.gap({"answer_value": answer, "verified_value": right}, parts)
    assert g["difference"] == answer - right and sum(p["value"] for p in g["parts"]) + g["unexplained"] == pytest.approx(answer - right)
    assert dossier.gap({"answer_value": None, "verified_value": right}, parts) is None and dossier.gap(None, parts) is None


def test_every_state_says_what_happens_next_and_who_acts():
    """Case state x type and state of a fix x reopened x sending on or off. The person named must be able to do it."""
    n = 0
    for state, ftype, fstate, again, on in itertools.product(CASE_STATES, FIX_TYPES, [None, *FIX_STATES], (0, 1), (False, True)):
        class cfg:
            flag = staticmethod(lambda name, _on=on: _on)
        case = {"state": state, "reopened": again, "reopened_at": "2026-12-05T00:00:00Z" if again else None}
        fixes = [{"fix_id": "f1", "type": ftype, "state": fstate, "created_at": "2026-12-06T00:00:00Z", "watch_until": "2026-12-20T00:00:00Z"}] if fstate else []
        out = dossier.what_next(cfg, case, {"reviewer": None}, fixes)
        early = state in ("open", "enrich", "investigate", "verdict")
        assert out["sentence"].endswith(".") and out["who"] in ("arbiter", "reviewer", "approver", "admin", None)
        if early:
            assert out["who"] == "arbiter"
        elif state == "review":
            assert out["who"] == "reviewer"
        elif fstate in ("awaiting_approval", "check_at_target", "failed"):
            assert out["who"] == "approver" and out["to"] == "/desk/f1"
        elif fstate == "approved":
            assert out["who"] == ("arbiter" if on else "admin") and ("switched off" in out["sentence"]) == (not on)
        assert not ("sent" in {s["sentence"].split()[-1] for s in out["steps"] if s["done"]} and fstate not in (*truth.SENT, "reverted"))      # only what was sent can be taken back
        n += 1
    print(f"\n{n} combinations")


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("stopped", [True, False])
def test_a_fix_that_may_still_be_live_hides_nothing_else_that_waits_for_a_person(on, stopped):
    """On a real workspace every fix that is taken back may end as "may still be live". What comes after it is the normal work of the case:
    whatever a person has to do there is said first and linked, and the old fix beside it. Once somebody undid it, nothing is said of it."""
    class cfg:
        flag = staticmethod(lambda name: on)
    made, n = {"type": "ontology_page", "created_at": "2026-12-06T00:00:00Z", "watch_until": "2026-12-20T00:00:00Z"}, 0
    for state, fstate, gone in itertools.product(CASE_STATES, [None, *FIX_STATES], (True, False, None)):
        case, new = {"state": state, "reopened": 0, "reopened_at": None}, [{**made, "fix_id": "new", "state": fstate, "undo": {"undone_at_target": True}}] if fstate else []
        alone = dossier.what_next(cfg, case, None, new, stopped)
        out = dossier.what_next(cfg, case, None, [{**made, "fix_id": "old", "state": "reverted", "undo": {"undone_at_target": gone}}, *new], stopped)
        if gone is True:
            assert out["sentence"] == alone["sentence"] and out["to"] == alone["to"]
            continue
        assert "may still be live at its target" in out["sentence"] and "Nobody has to do anything" not in out["sentence"], (state, fstate)
        if alone["who"] in ("reviewer", "approver", "admin"):
            assert out["sentence"].startswith(alone["sentence"]) and (out["who"], out["to"]) == (alone["who"], alone["to"]), (state, fstate)
            n += 1
        elif state not in ("open", "enrich", "investigate", "verdict"):
            assert (out["who"], out["to"]) == ("approver", "/desk/old")
    assert n > 20


def test_an_old_fix_does_not_decide_what_happens_now():
    case = {"state": "prove", "reopened": 1, "reopened_at": "2026-12-05T00:00:00Z"}
    old = {"fix_id": "f1", "type": "ontology_page", "state": "check_at_target", "created_at": "2026-12-01T00:00:00Z", "watch_until": None}
    assert dossier.what_next(CFG, case, None, [old])["who"] == "arbiter"


def test_every_claim_an_agent_can_make_has_a_full_sentence():
    """With every field filled in, and with every field left out in turn where the board accepts that: never a blank, a code or a None."""
    fill, n = {"num": 2.0, "int": 2, "bool": True, "ids": ["a"], "id": "a.b", "name": "a b", "token": "net_revenue", "date": "2026-12-01", "table": "a.b.c"}, 0
    for claim, fields in CLAIMS.items():
        options = {k: t.split(":")[1].split("|") if str(t).startswith("enum:") else [fill.get(t, "x")] for k, t in fields.items()}
        full = {k: v[0] for k, v in options.items()}
        tries = [full, *({**full, k: x} for k, v in options.items() for x in v[1:]), *({**full, k: None} for k in full), *({k: v for k, v in full.items() if k != gone} for gone in full)]
        for value in tries:
            try:
                Finding("verifier", claim, value, [{"table": "cases", "id": "c"}], 0.9).validate()
            except ValueError:
                continue
            said, n = dossier.describe({"claim": claim, "value": value, "agent": "x"}), n + 1
            assert len(said) > 12 and "None" not in said and "  " not in said and not re.search(r"\bnan\b|\{|\}|^ | \.|^[a-z ]*$", said), (claim, value, said)
    print(f"\n{n} different values of {len(CLAIMS)} claims")


def test_the_page_of_a_case_with_nothing_known_yet():
    s = stores.empty()
    case = {"case_id": "c", "state": "open", "reopened": 0, "reopened_at": None, "pattern_key": None, "domain": None, "metric": None}
    page = dossier.build(s, CFG, case, [], [])
    assert page["causes"] == page["sql_parts"] == [] and page["gap"] is None and page["would_change"] is None and page["next"]["who"] == "arbiter" and page["visibility"]["state"] == "unknown"


@pytest.mark.parametrize("name", ["rules", "challenger"])
def test_two_changes_are_shown_only_where_no_single_one_would_do(name):
    """Every board of up to three findings out of thirteen, under both rule sets, searched again by hand: one finding taken away or put there."""
    rules = engine.load_rules(Path(__file__).resolve().parents[2] / "rules" / f"{name}.yaml")
    f = lambda claim, **v: {"finding_id": claim, "agent": "x", "claim": claim, "value": v, "confidence": 0.95}      # noqa: E731
    pool = [f("answer_incorrect", answer_value=1.0, verified_value=2.0), f("answer_correct", answer_value=1.0, verified_value=1.0), f("context_cause", sub_cause="wrong_source", basis="experiment"), f("context_cause", sub_cause="tool_error", basis="experiment"),
            f("source_unhealthy", asset="a", check="freshness", material="yes"), f("source_healthy", assets=["a"]), f("stated_expectation", direction="higher"), f("unit_or_scale_mismatch", factor=100, stated="wrong"),
            f("definition_match", definition="d2", matches=True, is_default=False, value=1.0), f("dual_definition", metric="m", definitions=2), f("visibility_scoped", asset="a", affects_measure="yes"),
            f("rating_split", teams_up=["a"], teams_down=["b"], follows_team_lines=True), f("answer_unverifiable", reason="no_route")]
    decide, n, two = lambda rows: engine.decide(rows, rules, precedents=[], review_threshold=0.8), 0, 0       # noqa: E731
    key = lambda v: (v["verdict"], v["sub_cause"])      # noqa: E731
    for size in (1, 2, 3):
        for board in map(list, itertools.combinations(pool, size)):
            now = decide(board)
            got, _ = replay.shortest(board, now, rules, [], 0.8)
            near = [[y for y in board if y is not x] for x in board] + [board + [x] for x in pool if x not in board]
            if any(key(decide(rows)) != key(now) for rows in near):
                assert got and len(got["changes"]) == 1, ([x["claim"] for x in board], now["verdict"], got and got["sentence"])
            n, two = n + 1, two + bool(got and len(got["changes"]) == 2)
    print(f"\n{n} boards, two changes shown for {two}")


def test_every_filter_is_named_by_its_column():
    """A statement has several filters, and one may be right while another is missing. Each is said by its column, so no two say the
    opposite of each other about the same thing. 3 filters in every pair of states: 27 inputs."""
    import itertools
    how = {"same": "the same as in", "missing": "the certified route has it and the SQL does not.", "other": "it keeps other rows than the certified route."}
    for states in itertools.product(how, repeat=3):
        rows = [{"part": "filter", "outcome": "same" if h == "same" else "different", "relation": "none" if h == "same" else h, "expected": col, "found": None if h == "missing" else col} for col, h in zip(("region", "plan", "other_value"), states)]
        got = sorted(r["sentence"] for r in dossier.sql_parts(rows))
        want = sorted(f"{name}: " + (how[h] + " the certified route." if h == "same" else how[h]) for name, h in zip(("Filter on region", "Filter on plan", "One of the filters"), states))
        assert got == want
    assert dossier.sql_parts([{"part": "filter", "outcome": "same", "relation": "none", "expected": None, "found": None}])[0]["sentence"] == "Filters: the same as in the certified route."


@pytest.mark.parametrize("name", ["sceptic", "reconciler", "repairer", "diagnoser"])
def test_an_agent_with_nothing_to_do_gives_the_reason_of_this_case(name):
    """"Nothing to do" has two reasons, and only one is true of a case: there was no answer at all, or there was nothing wrong with it."""
    idle = {"claim": "skipped", "agent": name, "value": {"reason": "not_applicable"}}
    failed = {"claim": "experiment", "agent": "diagnoser", "value": {"name": "status", "outcome": "supports"}}
    wrong = {"claim": "experiment", "agent": "hunter", "value": {"name": "baseline", "outcome": "supports"}}
    early, late = dossier.describe(idle, [failed, idle]), dossier.describe(idle, [wrong, idle])
    assert ("failed before it gave an answer" in early) == (name != "diagnoser") and "failed before" not in late
    assert late == dossier.NO_WORK[name]


@pytest.mark.parametrize("share, said", [(1.0, "100% of the gap"), (0.25, "25% of the gap"), (0.004, "less than 1% of the gap"), (-0.004, "less than 1% of the gap"), (0.0, "less than 1% of the gap"), (-0.3, "30% of the gap, in the other direction"), (1.3, "130% of the gap")])
def test_a_share_of_the_gap_says_its_direction(share, said):
    assert dossier.told_share(share) == said


@pytest.mark.parametrize("about", ["period", "breakdown", "source", "format"])
def test_a_remark_that_was_not_about_the_figure_is_not_said_to_expect_one(about):
    said = dossier.describe({"claim": "stated_expectation", "value": {"direction": "none", "expected_value": None, "about": about}})
    assert about in said and "another figure" not in said


def test_an_experiment_that_hints_is_not_said_to_have_shown_it():
    asked = {"point": "sql_shows_another_cause", "kind": "measure", "cause": "should_have_asked", "outcome": "upheld", "because": "an_experiment_showed_it"}
    found = lambda basis: [{"claim": "context_cause", "agent": "diagnoser", "value": {"sub_cause": "should_have_asked", "basis": basis}}]      # noqa: E731
    assert "showed it directly" in dossier.reply(asked, found("experiment"))
    for basis in ("coincidence", "elimination"):
        assert dossier.reply(asked, found(basis)) == "I stand by it. An experiment points to it as well. It is a hint and no proof."
