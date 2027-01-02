"""Times, small figures and single words: what two moments or two figures have in common, what is told of a difference, what the
installation says, and what the warehouse says of a table."""
import sys
import types
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

from core import answer, health, learning, truth, util
from core.config import Config
from core.store import DatabricksStore, StoreError
from intake import pipeline as intake
from tests.behaviour.desk import Board
from tests.behaviour.test_measured import Watched
from tests.behaviour.test_over_http import door  # noqa: F401
from tests.behaviour.test_troubles import Desk


# ---- moments ------------------------------------------------------------------------------------------------------------------------
def test_one_moment_is_written_one_way():
    at = datetime(2026, 3, 1, 12, 30, tzinfo=timezone.utc)
    abroad = at.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert util.iso(at) == util.iso(abroad) == util.iso(at.replace(tzinfo=None)) == util.iso("2026-03-01T18:00:00+05:30") == util.iso("2026-03-01T12:30:00Z") and util.iso(at).startswith("2026-03-01T12:30:00")
    assert util.parse_ts(util.iso(abroad)) == at


def test_a_nested_time_is_read_from_the_mark_on():
    """A source whose time sits inside another column is filtered here. A row of the very moment of the mark was read before."""
    b = Board()
    rows = [{"info": {"at": util.iso(util.now() + timedelta(minutes=m))}, "n": m} for m in (-31, -30, -29, 0)] + [{"info": {}, "n": 9}]
    b.store.read_source = lambda location, time_col, mark: rows
    from core.log import set_setting
    set_setting(b.store, "intake.watermark.traces", util.iso(), "x")
    cfg = b.cfg.with_overrides({"sources": {"traces": {"location": "a.b.c", "mapping": {"time": "info.at", "turn_id": "n"}}}, "intake": {"lookback_minutes": 30}})
    got = intake._read(b.store, cfg, "traces")
    assert [r["turn_id"] for r in got[0]] == [-29, 0] and got[2] == util.iso()


def test_skipping_since_the_last_run_begins_after_it():
    d = Desk()
    d.act("intake.skipped", "", 5, skipped="a"), d.act("intake.run", "", 10, turns=1), d.act("intake.skipped", "", 10, skipped="b"), d.act("intake.skipped", "", 20, skipped="c")
    assert d.one("intake")["opened_at"] == d.at(20)


def test_what_came_after_the_ruling_was_not_in_front_of_the_person():
    b = Board()
    c = b.case("learn")
    b.add("turns", turn_id=c["turn_id"], question="q", person_hash="p", time=util.iso())
    for n, minutes in enumerate((-5, 0, 5)):
        b.add("findings", finding_id=f"f{n}", case_id=c["case_id"], agent="verifier", claim="answer_correct", value={}, created_at=util.iso(util.now() + timedelta(minutes=minutes)))
    ids = lambda until: [f["finding_id"] for f in learning.posted(b.store, c, until)]  # noqa: E731
    assert ids(util.iso()) == ["f0", "f1"] and ids(None) == ids(util.iso(util.now() + timedelta(hours=1))) == ["f0", "f1", "f2"]


def test_another_fix_sent_in_the_same_moment_leaves_no_days_after():
    w = Watched().talk(-8, 3, 1, key="margin").talk(-2, 2, 1, key="margin").talk(2, 2, 1)
    w.b.fix(w.b.case("learn", pattern_key="margin"), state="watching", handed_off_at=util.iso(w.sent), watch_until="2030-01-01T00:00:00.000Z")
    r = w.watch()
    assert (r["turns_before"], r["turns_after"], r["other_fixes"]) == (5, 0, 1)


# ---- figures ------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("size", [1e-6, 0.004, 0.05, 0.5, 5, 5e9])
def test_two_figures_are_one_within_a_share_of_the_larger_whatever_their_size(size):
    for share, same in ((0.0, True), (0.019, True), (0.021, False), (0.5, False), (-0.5, False)):
        assert util.same_number(size, size * (1 - share), 0.02) is same and util.same_number(-size, -size * (1 - share), 0.02) is same
    assert util.same_number(size, -size, 0.02) is False and util.same_number(size, 0.0, 0.02) is False and util.same_number(0.0, 0.0, 0.02) is True and util.same_number(None, size, 0.02) is None


def test_two_figures_are_told_apart_by_one_digit_and_no_more():
    for v, beside, said in ((1000.44, 1000.2, "1,000.4"), (1000.44, 1000.41, "1,000.44"), (1234.5678, 1234.1, "1,235"), (12.3514, 12.3531, "12.351"), (12.3456, 12.3, "12.35")):
        assert truth.num(v, beside) == said


def test_a_total_that_opens_the_answer_is_the_answer():
    got = answer.read("Total is $12M\n- North: $5M\n- South: $7M")
    assert got.value == 12e6 and got.kind == "list" and len(got.items) == 2
    assert answer.read("Total is $12M\n- Total: $11M\n- South: $7M").ambiguous


@pytest.mark.parametrize("text", ["2026: net revenue was $5M", "2026 - net revenue was $5M"])
def test_a_year_at_the_head_of_an_answer_is_no_figure(text):
    got = answer.read(text, "net_revenue", "usd")
    assert got.value == 5e6 and got.candidates == [5e6] and answer.read("We closed 2026: $5M", "net_revenue", "usd").candidates != [2026.0]


def test_a_shared_column_of_two_tables_joined_inside_belongs_to_neither():
    from core import sqlshape
    inner = lambda inside: sqlshape.read(f"SELECT SUM(amount) FROM s.orders JOIN ({inside}) q USING (id)", "2026-12-10T12:00:00Z").values[0][0]  # noqa: E731
    both = inner("SELECT * FROM s.a JOIN s.b ON a.x = b.x")
    assert both.unknown and not any("id" in side for edge in both.edges for side in edge) and any("id" in side for edge in inner("SELECT * FROM s.a").edges for side in edge)


# ---- what is said of them ---------------------------------------------------------------------------------------------------------------
def test_checks_that_may_wait_have_waited_no_time():
    b = Board()
    snap = health.snapshot(b.store, b.cfg)
    hours = lambda on: next(t for t in health.targets(b.cfg.with_overrides({"queue": {"max_wait_hours": 24}}), {**snap, "checks": {**snap["checks"], "waiting_on": on, "oldest_hours": 30.0}}) if t["name"].startswith("Longest a check"))  # noqa: E731
    assert (hours("reruns are off")["actual"], hours("reruns are off")["ok"]) == (0, True) and (hours(None)["actual"], hours(None)["ok"]) == (30.0, False) and hours(health.NO_CHECKER)["ok"] is False


def test_who_is_told_why_they_are_not_signed_in(door):  # noqa: F811
    from app.backend import auth
    said, _ = door
    told = {}
    for error in (400, 401, 403, 404, 500):
        said["raise"] = urllib.error.HTTPError("u", error, "m", {}, None)
        with pytest.raises(auth.HTTPException) as e:
            auth.identity("u")
        told.setdefault((e.value.status_code, e.value.detail), []).append(error)
    assert sorted(told.values()) == [[400, 401, 403], [404, 500]] and len({d for _, d in told}) == 2


# ---- what the installation says ------------------------------------------------------------------------------------------------------------
def test_each_value_of_the_installation_has_its_place(monkeypatch):
    names = {"ARBITER_VERIFIER_JOB_ID": ("endpoints.verifier_job_id", " 77 ", "77"), "ARBITER_SOURCE_TRACES": ("sources.traces.location", " a.b.c ", "a.b.c"), "ARBITER_ADMINS": ("roles.admins", "ann, bob,,", ["ann", "bob"]),
             "ARBITER_SEAL_SP": ("identities.seal", " sealer ", "sealer"), "ARBITER_MODEL_JUDGE": ("models.judge", " m-judge ", "m-judge")}
    before = {path: Config.load().get(path) for path, _, _ in names.values()}
    for name, (path, given, want) in names.items():
        monkeypatch.setenv(name, given)
        got = Config.load()
        assert got.get(path) == want and all(got.get(p) == v for p, v in before.items() if p != path)
        monkeypatch.delenv(name)


# ---- what the warehouse says ----------------------------------------------------------------------------------------------------------------
@pytest.fixture()
def warehouse(monkeypatch):
    monkeypatch.setenv("ARBITER_CATALOG", "arbiter_test")
    s = DatabricksStore(Config.load(overrides={"deployment": {"mode": "databricks"}}))
    s.sent, s.rows = [], []
    s._run = lambda sql, params: s.sent.append(sql) or s.rows
    return s


def test_a_table_is_protected_once(warehouse):
    s = warehouse
    for rows, set_now in (([], True), ([{"key": "delta.appendOnly", "value": "TRUE"}], False), ([{"key": "delta.appendOnly", "value": "false"}], True), ([{"key": "delta.other", "value": "true"}], True)):
        s.sent, s.rows = [], rows
        assert s._protect("activity_log") is set_now and any("ALTER TABLE" in q for q in s.sent) is set_now


def test_columns_end_where_the_notes_about_partitions_begin(warehouse):
    column = lambda name: {"col_name": name, "data_type": "string"}  # noqa: E731
    for end in ("", None, "# Partition Information"):
        warehouse.rows = [column("a"), column("b"), column(end), column("a")]
        assert [c["name"] for c in warehouse.describe_source("main.s.orders")] == ["a", "b"]


def test_a_warehouse_is_reached_only_by_its_id(warehouse, monkeypatch):
    asked = []
    sql = types.SimpleNamespace(connect=lambda **kw: asked.append(kw) or "open")
    core = types.SimpleNamespace(Config=lambda: types.SimpleNamespace(host="https://example.invalid", authenticate=lambda: {}))
    for name, module in (("databricks", types.SimpleNamespace(sql=sql)), ("databricks.sdk", types.SimpleNamespace(core=core)), ("databricks.sdk.core", core)):
        monkeypatch.setitem(sys.modules, name, module)
    env = warehouse.cfg.get("warehouse_id_env", "DATABRICKS_WAREHOUSE_ID")
    monkeypatch.delenv(env, raising=False)
    with pytest.raises(StoreError, match="no SQL warehouse id"):
        warehouse._connect()
    monkeypatch.setenv(env, "w1")
    assert warehouse._connect() == warehouse._connect() == "open" and len(asked) == 1
    assert (asked[0]["server_hostname"], asked[0]["http_path"]) == ("example.invalid", "/sql/1.0/warehouses/w1") and "access_token" not in asked[0] and callable(asked[0]["credentials_provider"])
    warehouse._conn, warehouse._token = None, "t"
    assert warehouse._connect() == "open" and asked[1]["access_token"] == "t" and "credentials_provider" not in asked[1]
