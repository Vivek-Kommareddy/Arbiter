"""Where one thing is meant and not two: the newest entry, the first row a person may see, the step a row goes to next. Invented data."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.backend import main, records
from core import learning, obs, pipeline, privacy, queue, reconcile, seal, util
from core.databricks_platform import DatabricksPlatform
from core.platform import Verified
from core.store import Store, StoreError
from tests.behaviour.desk import START, Board
from tests.behaviour.test_troubles import Desk, targets  # noqa: F401
from tests.behaviour.test_workspace_calls import platform


# ---- the first row ---------------------------------------------------------------------------------------------------------------
def test_the_first_row_in_the_order_asked_for():
    b = Board()
    assert b.store.first("alerts") is None
    for k in range(3):
        b.add("alerts", alert_id=f"a{k}", kind="x" if k else "y", message=str(k), seen=False, time=util.iso(START + timedelta(minutes=k)))
    assert b.store.first("alerts", order="time desc")["alert_id"] == "a2" and b.store.first("alerts", {"kind": "x"}, order="time asc", columns=["alert_id"]) == {"alert_id": "a1"}


@pytest.mark.parametrize("only", [None, "activity_log"])
def test_the_first_row_is_the_first_one_this_viewer_may_see(only):
    """A row that is left out of a list must not come back as the first one of it."""
    b = Board()
    hidden, plain = b.case(), b.case()
    b.add("activity_log", activity_id="told", time=util.iso(START), actor="a", action="verdict.reviewed", subject=plain["case_id"], detail={})
    b.add("activity_log", activity_id="secret", time=util.iso(START + timedelta(minutes=5)), actor="a", action="verdict.reviewed", subject=hidden["case_id"], detail={})
    view = privacy.View(privacy.Gate(b.store, {"roles": []}), {hidden["case_id"]: {}}, only)
    assert b.store.first("activity_log", order="time desc")["activity_id"] == "secret"
    assert view.first("activity_log", order="time desc")["activity_id"] == "told" and view.first("activity_log", {"subject": hidden["case_id"]}) is None


def test_a_viewer_reads_every_table_through_the_view():
    """Every way to read rows that the store has is one the view has too; otherwise it would answer with what is withheld."""
    reads = {"select", "first", "get", "count", "total", "group", "asked"}
    writes = {"insert", "insert_absent", "update", "claim", "update_setting", "upsert", "upsert_many", "delete", "delete_left"}
    upkeep = {"ensure_schema", "copy_out", "copies", "copy_add", "copy_drop", "copy_count", "copy_rows", "copy_back", "gathering", "describe_source", "read_source", "count_source", "my_statements", "select_any"}
    public = {n for n, f in vars(Store).items() if callable(getattr(f, "__func__", f)) and not n.startswith("_")}
    assert public <= reads | writes | upkeep and reads <= set(vars(privacy.View))


def test_the_last_check_and_the_one_nobody_explained():
    b = Board()
    at = lambda h: util.iso(START + timedelta(hours=h))  # noqa: E731
    assert seal.standing(b.store)["last"] is None
    for k, (ok, found) in enumerate([(False, "x"), (False, "y"), (False, "y"), (False, "z"), (True, None)]):
        b.add("audit_checks", check_id=f"c{k}", at=at(k), ok=ok, found=found)
    got = seal.standing(b.store)
    assert (got["last"]["check_id"], got["open"]["check_id"], got["earlier"]) == ("c4", "c3", 2)


# ---- the work list ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("lost, got", [(0, 1), (2, 1), (3, 0)])
def test_a_worker_that_loses_every_race_looks_three_times(monkeypatch, lost, got):
    b = Board()
    b.add("work", work_id="w", kind="case", subject="c", state="queued", priority=1, attempts=0)
    looks, ready = [], queue.ready

    def raced(store, limit):
        looks.append(1)
        rows = ready(store, limit)
        if len(looks) <= lost:          # somebody else was faster each time, and gave the row back
            return [{**r, "work_id": "gone"} for r in rows]
        return rows
    monkeypatch.setattr(queue, "ready", raced)
    assert len(queue.claim(b.store, b.cfg, "me")) == got and len(looks) == min(lost + 1, 3)


@pytest.mark.parametrize("minutes, late", [(60, False), (61, True)])
def test_a_send_is_overdue_after_an_hour(minutes, late):
    b = Board()
    f = b.fix(b.case(), state="sending", undo={"sending_since": util.ago(minutes=minutes)})
    assert [x for x, _ in reconcile._Run(b.store, b.cfg, b.target).no_send_is_left_undecided()] == ([f["fix_id"]] if late else [])


# ---- pages -------------------------------------------------------------------------------------------------------------------------------
def test_a_page_number_and_a_page_size_stay_within_bounds():
    assert main._page(0, 0) == (1, 1) and main._page(-5, -5) == (1, 1) and main._page(3, 25) == (3, 25) and main._page(10**9, 10**9) == (main.PAGE_MAX, 200) and main._page(main.PAGE_MAX, 200) == (main.PAGE_MAX, 200)


# ---- the workspace -------------------------------------------------------------------------------------------------------------------------
def test_the_cost_of_both_checks_is_told_to_a_hundredth_of_a_cent(monkeypatch):
    p = platform()
    monkeypatch.setattr(p, "_job", lambda _: (None, 0.12344)), monkeypatch.setattr(p, "_by_view", lambda q, at: Verified(5.0, "metric_view", None, 0.01))
    got = p.verify("What was net revenue last month?")
    assert (got.value, got.cost) == (5.0, 0.1334)


@pytest.mark.parametrize("spent, asks", [(0.0, True), (0.01, False)])
def test_a_figure_is_bought_up_to_the_spend_cap(monkeypatch, spent, asks):
    """A plan whose cost fits exactly is run, and one cent more is not. Without a cap nothing is bought."""
    def bought(**budget):
        p = platform({"budget": {"cost_per_recompute": 0.05, **budget}})
        ran = []
        monkeypatch.setattr("core.databricks_platform.controls.spent_today", lambda s: spent)
        monkeypatch.setattr("core.databricks_platform.certified.build", lambda *a: ("SELECT 1", []))
        monkeypatch.setattr(p, "_statement", lambda sql, params: ran.append(sql) or [[1]])
        p._figure(SimpleNamespace(window=None, source="c.s.t"), None)
        return bool(ran)
    assert bought(rerun_spend_cap_per_day=0.05) is asks and not bought(rerun_spend_cap_per_day=0)


def test_commits_of_one_second_are_put_in_the_order_of_their_versions(monkeypatch):
    p, t = platform(), util.iso(START)
    monkeypatch.setattr(DatabricksPlatform, "_meta", lambda *a: [{"timestamp": t, "version": v, "operation": "WRITE"} for v in (3, 1, None, 2, 0)])
    got, whole = p._commits("a.b.c", START - timedelta(days=1), START)
    assert [c["version"] for c in got if c["version"] is not None] == [0, 1, 2, 3]


def test_a_source_reached_twice_is_read_once(monkeypatch):
    """Two tables fed by the same one: its own sources are asked for once, and every edge is kept."""
    feeds, asked = {"c.s.end": ["c.s.left", "c.s.right"], "c.s.left": ["c.s.base"], "c.s.right": ["c.s.base"], "c.s.base": []}, []
    p = platform()

    def meta(self, sql, params, what):
        names = [x for x in (str(getattr(q, "value", q)) for q in params) if x in feeds]
        asked.extend(names if "AS col" not in sql else [])
        return [{"up": u, "down": n} for n in names for u in feeds[n]]
    monkeypatch.setattr(DatabricksPlatform, "_meta", meta)
    got = p.lineage("c.s.end")
    assert len(got) == 4 and sorted(asked) == ["c.s.base", "c.s.end", "c.s.left", "c.s.right"]


def test_one_question_or_two():
    """A question that stands alone keeps its words. A follow-up is put in full, and says it was read from two."""
    p = platform({"endpoints": {"verifier_metric_views": {"net_revenue": {"view": "c.s.v", "measure": "m", "time": "d", "segments": {"region": ["EMEA", "APAC"]}}}}})
    turn = lambda q: {"question": q, "time": util.iso(START)}  # noqa: E731
    alone = p.resolve([turn("What was net revenue for EMEA last month?")])
    assert (alone.question, alone.metric, alone.segment, alone.turns_used, alone.changed) == ("What was net revenue for EMEA last month?", "net_revenue", "EMEA", 1, False)
    both = p.resolve([turn("What was net revenue for EMEA last month?"), turn("And for APAC?")])
    assert (both.metric, both.segment, both.turns_used, both.changed) == ("net_revenue", "APAC", 2, True) and "APAC" in both.question and "EMEA" not in both.question
    assert p.resolve([]).question == ""


@pytest.mark.parametrize("named, source", [(1, "c.s.one"), (2, None)])
def test_the_view_behind_the_only_definition_is_read(monkeypatch, named, source):
    """One certified definition is the one meant. Of two, neither of them the default, none is."""
    p = platform({"endpoints": {"verifier_metric_views": {"other": {"view": "c.s.one", "measure": "m", "time": "d"}}}})
    monkeypatch.setattr(p, "_ontology", lambda q: {"certified_definitions": [{"id": f"d{k}", "source": "c.s.one", "measure": "m", "aggregate": "sum"} for k in range(named)]})
    looked = []
    monkeypatch.setattr(p, "_view", lambda s: looked.append(s))
    got = p.certified_route("How many parcels were late?")
    assert (got and got.source) == source and looked == ([source] if source else [])


def test_the_definition_of_a_view_is_the_first_field_of_the_first_row(monkeypatch):
    p = platform()
    monkeypatch.setattr(p, "_statement", lambda sql, params: [['{"view_text": "source: c.s.t\\nmeasures:\\n- name: m\\n  expr: SUM(x)\\n"}', "more"], ["{}", ""]])
    assert p._view("c.s.v").source == "c.s.t"


# ---- the same mistake again ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("same_question, answer, again", [
    (True, "Net revenue was 640.", True), (True, "Net revenue was 642.", True), (True, "Net revenue was 700.", False), (False, "Net revenue was 640.", False)])
def test_an_answer_is_the_known_mistake_only_with_the_figure_that_was_wrong(same_question, answer, again):
    """The figure an earlier case found wrong says something about the same question and about no other."""
    b = Board()
    other = b.case(assets=["a"], metric="net_revenue")
    b.add("turns", turn_id=other["turn_id"], question="What was net revenue last month?", answer="Net revenue was 640.", status="ok")
    b.add("findings", case_id=other["case_id"], agent="verifier", claim="answer_incorrect", value={"answer_value": 640.0, "verified_value": 1000.0})
    case = b.case(pattern_key="revenue" if same_question else "another", metric="net_revenue")
    assert pipeline._again(b.store, {"question": "What was net revenue last month?", "answer": answer, "status": "ok"}, case, other) is again


@pytest.mark.parametrize("now, before, again", [(("error", "E1"), ("error", "E1"), True), (("error", "E1"), ("error", "E2"), False), (("error", "E1"), ("ok", None), False), (("ok", None), ("error", "E1"), False)])
def test_a_question_that_failed_is_the_known_mistake_only_with_the_same_error(now, before, again):
    b = Board()
    other = b.case()
    b.add("turns", turn_id=other["turn_id"], question="q", answer="", status=before[0], error=before[1])
    assert pipeline._again(b.store, {"question": "q", "answer": "", "status": now[0], "error": now[1]}, b.case(), other) is again


def test_only_letting_go_after_a_restore_ends_it():
    """The stop switch is released many times. Only a release after the backup was put back says somebody has looked."""
    d = Desk()
    d.act("stop_switch.off", "", 1), d.act("backup.restored", "", 10)
    assert [e["action"] for e in d.one("recovery")["timeline"]] == ["backup.restored"]
    d.act("stop_switch.off", "", 20)
    assert sorted(e["action"] for e in d.one("recovery")["timeline"]) == ["backup.restored", "stop_switch.off"]


def test_a_table_name_is_looked_at_before_it_is_used():
    b = Board()
    for name in ("a; DROP TABLE alerts", "x)", ""):
        with pytest.raises((StoreError, ValueError)):
            b.store.describe_source(name)


def test_what_the_page_says_about_the_log_has_the_words_of_the_admin():
    b = Board()
    b.add("audit_checks", check_id="c", at=util.iso(), ok=False, found="f", differences=2, rows_checked=5)
    assert records.seals(b.store)["settled"] is None
    b.later(), seal.settle(b.store, "ann@example.invalid", "The restore on Monday wrote it again.", "c")
    got = records.seals(b.store)["settled"]
    assert (got["note"], got["by"], got["differences"]) == ("The restore on Monday wrote it again.", "ann@example.invalid", 2)


# ---- what the sample of seed 271828 left ------------------------------------------------------------------------------------------------
def test_an_agent_whose_finding_was_turned_away_is_not_a_suspended_agent():
    """FRIDAY turns away a finding many times a day. Only an agent that was suspended is an incident."""
    d = Desk()
    d.add("activity_log", time=d.at(3), actor="friday", action="guard.finding", subject="c", detail={"action": "rejected", "agent": "diagnoser"})
    assert d.read(kind="agent_suspended") == []
    d.add("activity_log", time=d.at(4), actor="friday", action="guard.finding", subject="c", detail={"action": "suspended", "agent": "analyst"})
    assert [i["key"] for i in d.read(kind="agent_suspended")] == ["analyst"]


def test_a_verdict_a_person_has_only_opened_is_not_ruled_on():
    b = Board()
    c = b.case()
    ruled = b.verdict(c, reviewer="ann", review_outcome="confirmed", reviewed_at=util.iso())
    b.later(), b.verdict(c, reviewer="bob", review_outcome=None, reviewed_at=util.iso()), b.verdict(c, reviewer=None, review_outcome="confirmed", reviewed_at=util.iso())
    assert learning.last_ruled(b.store, c["case_id"])["verdict_id"] == ruled["verdict_id"]


def test_the_step_a_failure_names_itself_is_the_one_in_the_log(caplog):
    import json
    b = Board()
    with pytest.raises(RuntimeError), obs.attempt(b.store, {"work_id": "w", "subject": "c", "attempts": 2}) as t:
        t["step"] = "the step around it"
        for named, want in (("its own", "its own"), (None, "the step around it")):
            error = RuntimeError("x")
            error.step = named
            obs.failure(error)
            assert json.loads(caplog.records[-1].message)["step"] == want
        raise error


def test_yes_and_no_come_back_from_the_store_as_yes_and_no():
    b = Board()
    assert [b.add("alerts", kind="k", message="m", seen=v)["seen"] for v in (True, False, None)] == [True, False, None] and b.store.first("alerts", {"seen": True})["seen"] is True


def test_the_demo_is_built_once_and_only_where_nothing_is_yet(monkeypatch):
    b, built = Board(), []
    monkeypatch.setattr(main, "STORE", b.store), monkeypatch.setattr(main, "BASE", b.cfg), monkeypatch.setattr(main, "demo_seed", lambda: built.append(1))
    monkeypatch.setenv("ARBITER_NO_SEED", "1"), main.startup()
    assert built == []
    monkeypatch.delenv("ARBITER_NO_SEED"), main.startup()
    assert built == [1]
    b.case(), main.startup()
    assert built == [1]
