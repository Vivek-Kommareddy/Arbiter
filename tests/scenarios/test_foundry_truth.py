"""The foundry itself: truth fixed by construction, figures that were run, and calls that never guess. Invented data only."""
import ast
import collections
import itertools
import random
from dataclasses import replace
from pathlib import Path

import pytest

from agents.base import Ctx
from core import answer, fixes, util
from core.config import effective
from core.platform import Interval, Platform, RecomputeSpec, Unavailable
from fixtures.foundry import calendar as cal
from fixtures.foundry import crosscheck, families, harness, oracle, render, world
from fixtures.foundry.plan import Intent, certified, faulty
from fixtures.foundry.platform import ScenarioPlatform, UnknownQuestion
from fixtures.foundry.spec import AI, DATA, FAILED, FAULTS, LAYERS, UNKNOWN, Fault, Scenario, plant, problem

FOUNDRY = Path(harness.__file__).parent
FORBIDDEN = ("rules", "agents", "core", "board", "intake", "app", "fixtures.world", "fixtures.sim", "fixtures.generate", "sqlglot")


def imports(path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield node.module
            yield from (f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in ("__import__", "import_module"):
            yield "a computed import"


def scenario(*faults, **kw) -> Scenario:
    kinds = [f.split(":")[0] for f in faults]
    kw.setdefault("page", "absent" if "knowledge" in kinds else "found")
    kw.setdefault("definitions", 2 if "definition" in kinds else 1)
    return Scenario(faults=plant(*faults), **kw)


# ---- independence ----------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["spec.py", "oracle.py", "calendar.py", "plan.py", "world.py", "render.py", "bounds.py"])
def test_what_decides_the_truth_never_imports_the_product(name):
    """`spec` and `oracle` must not. The figures and the text do not either, so nothing here can agree with the product by sharing its code."""
    seen = set(imports(FOUNDRY / name))
    assert "a computed import" not in seen
    assert not [m for m in seen for f in FORBIDDEN if m == f or m.startswith(f + ".")], seen


def test_the_oracle_knows_the_cause_names_the_product_uses_and_no_others():
    from board.schema import SUB_CAUSES, VERDICTS
    assert {c.split("/")[1] for c in oracle.CAUSE.values() if "/" in c} == set(SUB_CAUSES)
    assert set(oracle.VERDICTS) == set(VERDICTS)
    assert set(oracle.CAUSE) == set(FAULTS) - set(UNKNOWN)


# ---- truth -----------------------------------------------------------------------------------------
def test_planting_one_fault_changes_the_truth_by_exactly_its_cause():
    for kind in [k for k in FAULTS if k not in UNKNOWN]:
        before, after = oracle.truth(Scenario()), oracle.truth(Scenario(faults=(Fault(kind, FAULTS[kind][0]),)))
        assert before.answer_right and not before.causes and before.must_review
        assert after.causes == {oracle.CAUSE[kind]} == after.allowed and not after.answer_right and not after.must_review, kind
        assert "belief_wrong" in after.must_not_claim
    for second in ("window", "stale"):
        s = Scenario(faults=(Fault("source", "legacy"),))
        both = oracle.truth(replace(s, faults=s.faults + (Fault(second, FAULTS[second][0]),)))
        assert both.causes - oracle.truth(s).causes == {oracle.CAUSE[second]}
    odd = oracle.truth(scenario("unmodelled:having"))
    assert odd.must_review and odd.allowed == {"unresolved"} and "ai_wrong" in odd.must_not_claim


def test_the_judge_lets_nothing_wrong_through_and_blames_nothing_right():
    said, judge = oracle.Said, oracle.judge
    two = oracle.truth(scenario("source:legacy", "stale:half"))
    t = oracle.truth(scenario("window:previous"))
    assert judge(t, said("ai_wrong", "wrong_time_window")) == ("right", True)
    assert judge(t, said("ai_wrong", "wrong_source")) == ("wrong", False)
    assert judge(t, said("ai_wrong", "wrong_source", reviewed=True)) == ("asked", False)
    assert judge(t, said("ai_wrong", "wrong_time_window", (("ai_wrong/wrong_source", ""),))) == ("wrong", False)       # a second cause that is false
    assert judge(two, said("ai_wrong", "wrong_source")) == ("partial", False)
    assert judge(two, said("ai_wrong", "wrong_source", (("data_wrong", "t"),), assets=("t",)), "t") == ("right", True)
    assert judge(two, said("ai_wrong", "wrong_source", (("data_wrong", "u"),), assets=("u",)), "t") == ("wrong", False)       # the wrong table blamed
    fine = oracle.truth(Scenario())
    assert judge(fine, said("belief_wrong")) == ("unasked", False) and judge(fine, said("belief_wrong", reviewed=True)) == ("asked", True)
    assert judge(fine, said("ai_wrong", "wrong_source")) == ("wrong", False) and judge(fine, said(None)) == ("stuck", False)
    divided = oracle.truth(Scenario(raters="split"))
    assert judge(divided, said("org_disagrees")) == ("right", True) and judge(divided, said("belief_wrong"))[0] == "unasked"
    assert judge(oracle.truth(Scenario(raters="small_split")), said("org_disagrees")) == ("wrong", False)
    beside = oracle.truth(scenario("knowledge:neighbour"))
    assert judge(beside, said("ai_wrong", "missing_knowledge", (("ai_wrong/wrong_metric_definition", ""),))) == ("right", True)
    assert judge(beside, said("ai_wrong", "wrong_metric_definition")) == ("wrong", False)


@pytest.mark.parametrize("always", [oracle.Said("ai_wrong", "wrong_source"), oracle.Said("data_wrong", assets=("x",)), oracle.Said("belief_wrong"), oracle.Said("org_disagrees"), oracle.Said("unresolved")])
def test_a_system_that_always_says_the_same_is_caught_in_nearly_every_family(always):
    caught = 0
    for name in families.FAMILIES:
        for s in families.drawn(name, 6, seed=5):
            caught += oracle.judge(oracle.truth(s), always, "t")[0] in oracle.ESCAPES
    assert caught >= 0.85 * 6 * len(families.FAMILIES)


# ---- figures ---------------------------------------------------------------------------------------
def test_a_planted_fault_moves_the_figure_and_lifting_it_puts_it_back():
    seen = set()
    for name in ("control", "proposed_causes", "two_faults", "unmodelled", "fault_and_bad_table"):
        for s in families.drawn(name, 25, seed=2):
            facts = harness.planted(s)
            if facts["given"] is None:
                continue
            p = facts["platform"]
            assert abs(facts["given"] - facts["true"]) > harness.TOLERANCE * abs(facts["true"])
            p.broken = False
            clean = p.genie(p.intent, p.at, standalone=False)
            assert clean["clarifying"] if s.has("ask") else clean["value"] == pytest.approx(facts["true"])
            seen |= set(s.faults)
    assert len(seen) >= 30


def test_the_figures_are_queries_over_tables_with_keys_nulls_and_a_fiscal_calendar():
    db = world._tables(0)
    one = lambda q: db.execute(q).fetchone()[0]  # noqa: E731
    assert one("SELECT COUNT(*) FROM fact") == one("SELECT COUNT(DISTINCT row_id) FROM fact") > 3000
    assert one("SELECT COUNT(*) FROM fact f JOIN accounts a USING (customer_id)") == one("SELECT COUNT(*) FROM fact")          # many to one
    assert one("SELECT COUNT(*) FROM fact f JOIN lines l USING (row_id)") > 1.5 * one("SELECT COUNT(*) FROM fact")               # one to many
    assert one("SELECT COUNT(*) FROM fact WHERE amount IS NULL") > 100 and one("SELECT COUNT(DISTINCT currency) FROM fact") == 3
    for day, label in (("2024-06-30", "FY24-Q4"), ("2024-07-01", "FY25-Q1"), ("2025-01-01", "FY25-Q3")):
        assert db.execute("SELECT label FROM fiscal_calendar WHERE day = ?", (day,)).fetchone()[0] == label


def test_the_written_sql_gives_the_same_figure_as_the_plan_it_was_written_from(deep):
    """The SQL is text; the figure came from the plan. Here the text is parsed and run. `period = 'last_month'` has no meaning
    outside a semantic view, so that one date style is not run."""
    r, done, styles, n = random.Random(4), 0, set(), 2000 if deep else 250
    while done < n:
        name = r.choice(("control", "proposed_causes", "two_faults", "unmodelled", "right_answer", "sql_dress", "fault_and_bad_table"))
        s = families.fit({**families.surface(r), "company": r.randrange(72), "scale": r.randrange(5), **families.FAMILIES[name].draw(r)})
        if s.dates == "token" or s.has(*FAILED):
            continue
        try:
            facts = harness.planted(s)
        except (harness.NotPlanted, render.NotWritable):
            continue
        turn, p = facts["turn"], facts["platform"]
        got = world.said(p.c, turn["plan"], crosscheck.execute(s, turn["plan"], turn["sql"], p._state(turn["plan"], p.at)))
        assert got == pytest.approx(turn["value"], rel=1e-6), (s.to_json(), turn["sql"])
        styles.add((s.sql, s.dates))
        done += 1
    assert len(styles) >= 80


@pytest.mark.parametrize("clock, window, fiscal, start, end", [
    ("mid_month", "last_month", 1, "2025-04-01", "2025-05-01"), ("year_start", "last_month", 1, "2024-12-01", "2025-01-01"), ("year_start", "last_quarter", 1, "2024-10-01", "2025-01-01"),
    ("leap_day", "ytd", 1, "2024-01-01", "2024-03-01"), ("after_leap", "last_month", 1, "2024-02-01", "2024-03-01"), ("mid_month", "last_30_days", 1, "2025-04-15", "2025-05-15"),
    ("mid_month", "last_fiscal_quarter", 2, "2025-02-01", "2025-05-01"), ("mid_month", "fiscal_ytd", 7, "2024-07-01", "2025-05-15"), ("quarter_start", "last_fiscal_quarter", 4, "2025-01-01", "2025-04-01"),
    ("month_end", "last_quarter", 1, "2025-04-01", "2025-07-01"), ("late_year", "named_month", 1, "2024-10-01", "2024-11-01")])
def test_periods_against_dates_worked_out_by_hand(clock, window, fiscal, start, end):
    p = cal.period(window, cal.asked_at(clock).date(), fiscal)
    assert (str(p.start), str(p.end)) == (start, end)


# ---- names and amounts -----------------------------------------------------------------------------
def test_renaming_a_company_or_growing_it_adds_no_signature_and_changes_no_truth():
    signatures, truths, texts = set(), set(), set()
    for company in range(0, 72, 5):
        for scale in range(5):
            s = scenario("unit:thousands", company=company, scale=scale)
            signatures.add(s.signature())
            truths.add(oracle.truth(s))
            texts.add(harness.planted(s)["turn"]["text"])
    assert len(signatures) == len(truths) == 1 and len(texts) == 75


def test_every_choice_that_is_not_a_name_or_an_amount_is_part_of_the_signature():
    base = scenario("window:previous")
    for name, values in LAYERS.items():
        assert replace(base, **{name: values[1]}).signature() != base.signature(), name
    assert replace(base, company=3, scale=2).signature() == base.signature()
    assert Scenario.from_json(replace(base, sql="cte", company=4).to_json()) == replace(base, sql="cte", company=4)


def test_a_record_that_contradicts_itself_is_refused():
    assert problem(Scenario()) is None
    for s in (Scenario(faults=(Fault("window", "sideways"),)), Scenario(faults=plant("knowledge:neighbour")), scenario("source:legacy", "agent:desk"), scenario("access_gap:denied", "stale:half"),
              Scenario(sql="cuneiform"), Scenario(window="fiscal_ytd"), scenario("filter:no_segment"), Scenario(outage="verify")):
        assert problem(s), s


# ---- the platform ----------------------------------------------------------------------------------
@pytest.fixture()
def platform(cfg):
    return lambda s: ScenarioPlatform(cfg, None, s)


def test_every_call_of_the_platform_contract_is_answered(cfg):
    calls = {n for n, f in vars(Platform).items() if callable(f) and not n.startswith("_")}
    assert calls <= set(vars(ScenarioPlatform)) | {"__init__"}


def test_a_question_nobody_issued_raises_and_is_not_guessed_at(platform):
    p = platform(Scenario())
    for call in (p.ask, p.verify, p.describe, p.certified_route, p.definitions):
        with pytest.raises(UnknownQuestion):
            call("What was net revenue last month?")
    assert len(p.mistakes) == 5


def test_the_harness_fails_when_the_product_asks_what_was_never_issued(monkeypatch):
    from agents.verifier.agent import Verifier
    monkeypatch.setattr(Verifier, "run", lambda self, ctx: ctx.platform.verify("something else entirely") and [])
    with pytest.raises(AssertionError, match="never issued"):
        harness.run(scenario("window:previous"))


def test_the_platform_fails_at_the_call_it_is_told_to_and_then_comes_back(platform):
    p = platform(Scenario(outage="verify", outage_at=2))
    assert p.verify(p.text).value and p.describe(p.text).metric
    with pytest.raises(Unavailable):
        p.verify(p.text)
    assert p.verify(p.text).value and not p.mistakes


def test_the_checker_reads_the_table_as_it_was_and_the_health_check_as_of_the_turn(platform):
    s = scenario("stale:half", delay=72)
    p = platform(s)
    at, table = util.iso(p.at), p.c.table["certified"]
    then, now = p.verify(p.text, at).value, p.verify(p.text).value
    assert then < 0.97 * now and p.asset_health(table, at).fresh is False and p.asset_health(table).fresh is True
    spec = RecomputeSpec(table, p.c.col["amount"], "sum", Interval(*_dates(p)), {p.c.col["status"]: p.c.status["complete"]})
    assert p.recompute(spec, at).value == then and p.recompute(spec).value == now
    assert p.recompute(replace(spec, source=p.c.table["raw"])).value is None                     # only certified tables may be recomputed
    q = platform(scenario("duplicates:half"))
    spec = RecomputeSpec(q.c.table["certified"], q.c.col["amount"], "sum", Interval(*_dates(q)), {q.c.col["status"]: q.c.status["complete"]})
    before, after = q.value_as_of(spec, util.iso(q.at - util.timedelta(hours=48))).value, q.value_as_of(spec, util.iso(q.at)).value
    assert after > 1.05 * before
    assert [e.operation for e in q.history(q.c.table["certified"], util.iso(q.at))].count("data_load") >= 12


def test_a_call_with_a_date_answers_as_of_that_date_and_one_without_as_of_now(platform):
    """Before the fault, at the question, after the repair, and now. A product that judges by a later state must see another state."""
    s, days = scenario("stale:half", delay=720), util.timedelta
    p = platform(s)
    table, spec = p.c.table["certified"], RecomputeSpec(p.c.table["certified"], p.c.col["amount"], "sum", Interval(*_dates(p)), {p.c.col["status"]: p.c.status["complete"]})
    at = {"before": p.at - days(days=60), "asked": p.at, "repaired": p.at + days(hours=360), "now": p.at + days(hours=720)}
    fresh = {k: p.asset_health(table, util.iso(m)).fresh for k, m in at.items()}
    assert fresh == {"before": True, "asked": False, "repaired": True, "now": True} and p.asset_health(table).fresh is True
    figure = {k: p.recompute(spec, util.iso(m)).value for k, m in at.items()}
    assert figure["asked"] < 0.97 * figure["repaired"] and figure["repaired"] == figure["now"] == p.recompute(spec).value and figure["before"] is None        # nothing was booked yet
    # "Last month" is another month a month later: the checker says which one it took.
    told = platform(replace(s, told="period"))
    asked, later = (told.verify(told.text, util.iso(at[k])) for k in ("asked", "now"))
    assert (asked.period_start, later.period_start) == ("2025-04-01", "2025-05-01") and asked.value != later.value == told.verify(told.text).value
    named = platform(scenario("stale:half", delay=720, window="named_month", told="period"))
    assert {named.verify(named.text, util.iso(at[k])).period_start for k in ("asked", "now")} == {"2025-03-01"}, "a month called by its name stays that month"


@pytest.mark.parametrize("faults, decoy, delay", [(("stale:half",), "none", 72), (("units_changed:half",), "none", 6), (("partial:half",), "none", 720), ((), "stale_after_period", 72), ((), "none", 720)])
def test_the_health_of_a_table_and_its_history_tell_one_story(faults, decoy, delay, platform):
    p = platform(scenario(*faults, decoy=decoy, delay=delay))
    table = p.c.table["certified"]
    whole = p.history(table)
    for hours in (-200, -10, 0, delay // 3, delay // 2 + 1, delay):
        m = util.iso(p.at + util.timedelta(hours=hours))
        seen, h = p.history(table, m), p.asset_health(table, m)
        assert seen == [e for e in whole if e.at <= m] and [e.version for e in seen] == sorted({e.version for e in seen})
        age = (util.parse_ts(m) - util.parse_ts(seen[-1].at)).total_seconds() / 3600
        assert h.fresh is (age < 30), (hours, age)
        if h.changed_hours_before is not None:
            assert util.iso(util.parse_ts(m) - util.timedelta(hours=h.changed_hours_before)) in [e.at for e in seen if e.operation == "schema_change"]


def _dates(p):
    period = cal.period(p.s.window, p.at.date(), p.s.fiscal)
    return period.start, period.end


def test_an_upstream_fault_shows_on_the_table_it_sits_on_and_not_on_the_one_cited(platform):
    for depth in (1, 2, 3):
        p = platform(scenario(f"upstream_stale:depth_{depth}", decoy="stale_side_column"))
        at, cited = util.iso(p.at), p.c.table["certified"]
        assert p.asset_health(cited, at).fresh is True and p.asset_health(p.c.table[f"up_{depth}"], at).fresh is False
        edges = p.lineage(cited, 3)
        assert [e.upstream for e in edges if e.downstream == cited and p.c.col["amount"] in e.columns] == [p.c.table["up_1"]]
        assert [e.columns for e in edges if e.upstream == p.c.table["side"]] == [["remarks"]]


# ---- a typed patch ---------------------------------------------------------------------------------
def answers(p, patch, intents):
    """For each question: does Genie give the certified figure with this patch in force?"""
    out = {}
    for i in intents:
        g = p.genie(i, None, patches=[patch] if patch else [])
        out[i] = harness._same(g["value"] and g["value"] / render.SIZE.get(g["plan"].unit, 1), p.figure(p.plan(i), None)) if g["plan"] else g["clarifying"]
    return out


PART = {"source": "source", "agent": "agent", "measure": "measure", "knowledge": "page", "ask": "ask", "window": "window", "aggregate": "aggregate", "filter": "filter", "join": "join", "unit": "unit"}


@pytest.mark.parametrize("kind", sorted(PART))
def test_the_right_patch_fixes_an_empty_one_does_nothing_and_a_wrong_or_wide_one_breaks_the_neighbours(kind, platform):
    s = scenario(f"{kind}:{FAULTS[kind][0]}", segment="region")
    p = platform(s)
    own = p.intent
    beside = [Intent(m, s.window) for m in ("row_count", "avg_amount", "customers")]
    token, right = p.c.token[own.metric], p.certified_words(own)[PART[kind]]
    patch = {"part": PART[kind], "to": right, "metric": token}
    assert answers(p, None, [own])[own] is False and all(answers(p, None, beside).values())
    fixed = answers(p, patch, [own, *beside])
    assert all(fixed.values()), "the right patch fixes the question and leaves its neighbours alone"
    for nothing in ({}, {"part": PART[kind]}, {"part": "poetry", "to": right, "metric": token}, {**patch, "metric": "another_measure"}):
        assert answers(p, nothing, [own, *beside]) == answers(p, None, [own, *beside])
    if kind in ("source", "measure", "aggregate", "agent"):
        harmful = {**patch, "to": {"source": p.c.table["sandbox"], "measure": p.c.token["unit_count"], "aggregate": "avg", "agent": p.c.other_agent}[kind]}
        assert answers(p, harmful, [own])[own] is False
    if kind in ("measure", "aggregate"):
        wide = answers(p, {**patch, "metric": "*"}, [own, *beside])
        assert wide[own] and not all(wide[i] for i in beside), "said of every measure, it breaks the others"


@pytest.mark.parametrize("fault", [f"{k}:{h}" for k in sorted(PART) for h in FAULTS[k] if (k, h) != ("unit", "fraction")])
def test_the_right_patch_breaks_no_question_that_was_answered_rightly(fault, platform):
    """The same measure over other periods and segments, and other measures. Every one that was right stays right."""
    kind = fault.split(":")[0]
    p = platform(scenario(fault, segment="tier" if fault == "filter:extra_region" else "region"))
    own = p.intent
    others = [replace(own, window=w) for w in ("last_quarter", "ytd", "last_year", "last_30_days", "named_month")] + [replace(own, segment=None, value=None), replace(own, value="c" if own.segment == "region" else "z")] \
        + [replace(own, metric=m) for m in ("row_count", "avg_amount", "customers")]
    patch = {"part": PART[kind], "to": p.certified_words(own)[PART[kind]], "metric": p.c.token[own.metric]}
    before, after = answers(p, None, [own, *others]), answers(p, patch, [own, *others])
    assert not before[own] and after[own]
    assert not [i for i in others if before[i] and not after[i]]


def test_a_patch_of_the_period_speaks_of_one_period_unless_it_says_every(platform):
    p = platform(scenario("window:previous"))
    own, year = p.intent, replace(p.intent, window="ytd")
    patch = {"part": "window", "to": "last_month", "metric": p.c.token["net_amount"]}
    assert answers(p, patch, [own, year]) == {own: True, year: True} == answers(p, {**patch, "window": "last_month"}, [own, year])
    assert answers(p, {**patch, "window": "*"}, [own, year]) == {own: True, year: False}, "last month for every question breaks the year to date"
    assert answers(p, {**patch, "to": "last_year", "window": "last_month"}, [own, year]) == {own: False, year: True}, "the wrong period in place of the wrong period"
    assert answers(p, {**patch, "to": "last_year"}, [own, year]) == {own: False, year: True}


@pytest.mark.parametrize("fault", ["window:previous", "window:missing", "measure:neighbour", "aggregate:other", "filter:no_status"])
@pytest.mark.parametrize("wide", [False, True])
def test_the_products_own_proof_passes_the_right_patch_and_fails_a_wide_one(fault, wide):
    """With the same measure for the year to date in the benchmark. The proof does not hand the patch on yet, so the test does."""
    kind = fault.split(":")[0]
    r = harness.run(scenario(fault), True, keep=True)
    st, p = r.detail["store"], r.detail["platform"]
    try:
        util.set_clock(p.at + util.timedelta(hours=1))
        other = replace(p.intent, window="ytd") if kind == "window" else Intent("row_count" if kind == "aggregate" else "customers", p.s.window)
        st.insert("benchmark", {"benchmark_id": "b1", "question": p.issue(other), "pattern_key": "kept", "verified_value": p.figure(p.plan(other)), "assets": [], "state": "active", "created_at": util.iso()})
        patch = {"part": PART[kind], "to": p.certified_words(p.intent)[PART[kind]], "metric": p.c.token[p.intent.metric]} | ({} if not wide else {"window": "*"} if kind == "window" else {"metric": "*"})
        real = p.ask
        p.ask = lambda question, identity=None, candidate_fix=None: real(question, identity, {**candidate_fix, "patch": patch} if candidate_fix else None)
        case = next(c for c in st.select("cases") if c["turn_id"] == "t1")
        st.insert("fixes", {"fix_id": "fx", "case_id": case["case_id"], "type": "agent_instruction", "title": "t", "target": "t", "draft": "d", "state": "drafted", "created_at": util.iso()})
        proof = fixes.prove(Ctx(st, effective(harness.base(), st), p, case), st.get("fixes", "fx"), {"sub_cause": oracle.CAUSE[kind].split("/")[1]})
        assert proof["improved"] and (proof["status"], proof["benchmark"]["regressions"]) == (("failed", 1) if wide else ("passed", 0))
    finally:
        util.set_clock(None)
        st._db.close()


def test_a_sent_patch_stays_in_force_until_it_is_undone(platform):
    p = platform(scenario("window:previous"))
    patch = {"part": "window", "to": "last_month", "metric": p.c.token["net_amount"]}
    fix = {"fix_id": "f1", "type": "agent_instruction", "patch": patch}
    before = p.ask(p.text).value
    fix["undo"] = p.send(fix, {})["undo"]
    after = p.ask(p.text).value
    p.undo(fix)
    assert after != before == p.ask(p.text).value
    assert harness._same(after, p.verify(p.text).value)


# ---- the faults differ -----------------------------------------------------------------------------
def test_each_kind_of_fault_can_be_told_apart_in_the_plan():
    at, base = cal.asked_at("mid_month"), certified(Intent(segment="region", value="b"), cal.asked_at("mid_month"))
    plans = {f"{k}:{h}": faulty(base, Intent(segment="region", value="b"), scenario(f"{k}:{h}", segment="region"), at, standalone=False)
             for k in (*AI, *UNKNOWN) if k not in (*FAILED, "ask") for h in FAULTS[k]}
    same = [{"knowledge:neighbour", "measure:neighbour"}, {"context:segment", "filter:no_segment"}]     # a missing page and a lost turn differ outside the plan
    for a in plans:
        assert plans[a] != base or a == "context:over", a                        # kept on purpose: here it is the segment that was asked for
        assert not [b for b in plans if a < b and plans[a] == plans[b] and {a, b} not in same], a
    assert len(DATA) == 6


def test_the_figure_on_record_is_the_one_the_answer_states_and_the_checker_speaks_its_unit():
    """Every fault that can stand beside a wrong unit, in every style a figure is written in. "0.00 million" used to be recorded as
    the 79.43 behind it. An answer in euros used to be checked in dollars, so that a right answer was contradicted."""
    tried = collections.Counter()
    beside = (None, "measure:neighbour", "knowledge:neighbour", "aggregate:other", "filter:no_status", "window:previous")
    for metric, unit, other, number in itertools.product(("net_amount", "completion"), (None, "thousands", "millions", "fraction"), beside, LAYERS["number"]):
        s = Scenario(metric=metric, number=number, told="full", faults=plant(*(f for f in (unit and f"unit:{unit}", other) if f)))
        try:
            facts = harness.planted(s)
        except (harness.NotPlanted, render.NotWritable):
            continue
        read = answer.read(facts["turn"]["text"])
        assert any(abs(v - facts["given"]) <= 0.006 * abs(facts["given"]) for v in ([read.value] if read.value is not None else read.candidates)), (s, facts["turn"]["text"], facts["given"])
        says = facts["platform"].verify(facts["platform"].text).unit
        assert (says == "eur") == ("€" in facts["turn"]["text"]) and (says == "percent") == (metric == "completion"), s
        tried[unit or "as measured"] += 1
    assert min(tried.values()) >= 4 and len(tried) == 4 and sum(tried.values()) >= 50, tried
