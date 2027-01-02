"""What intake makes of the rows it is given: turns, signals, scores and cases, from small source tables written out here."""
import json
import math
from datetime import timedelta

import pytest

from core import privacy, util
from core.log import set_setting, setting
from intake import extract, pipeline, signals
from tests.behaviour.desk import BASE, START, Board

SOURCES = {k: {"location": f"src.{k}", "mapping": {f: f for f in fields}} for k, fields in {
    "traces": ("trace_id", "time", "conversation_id", "person", "channel", "question", "answer", "cited_assets", "status", "error", "duration_ms", "tool_calls", "agent", "sql"),
    "annotations": ("trace_id", "value", "time"), "audit": ("conversation_id", "action", "time"), "directory": ("person", "team")}.items()}
ON = {"genie_one_tracing": True, "audit_logs": True, "clustering": False, "redaction_model": False}


class Inbox(Board):
    """A board and the four source tables beside it."""
    def __init__(self, over=None, sources=None, **flags):
        super().__init__()
        self.cfg = BASE.with_overrides({"features": {**ON, **flags}, "sources": SOURCES if sources is None else sources}).with_overrides(over or {})
        self.rows = {k: [] for k in SOURCES}
        self.read, real = [], self.store.read_source
        def read_source(location, column=None, since=None, limit=None):
            self.read.append((location, column, since))
            rows = self.rows[location[4:]] if location.startswith("src.") else real(location, column, since, limit)
            if isinstance(rows, Exception):
                raise rows
            return [dict(r) for r in rows if not since or not column or not r.get(column) or util.iso(r[column]) > since]
        self.store.read_source = read_source

    def asks(self, tid, minute=0, conv="c", **kw):
        self.rows["traces"].append({"trace_id": tid, "time": self.at(minute), "conversation_id": conv, "person": "Ann@Example.invalid", "channel": "chat", "question": "What was net revenue?", "answer": "It was 5.", "cited_assets": ["s.fin.orders"], "status": "OK", **kw})

    def at(self, minute):
        return util.iso(START + timedelta(minutes=minute))

    def thumb(self, tid, value, minute=5):
        self.rows["annotations"].append({"trace_id": tid, "value": value, "time": self.at(minute)})

    def run(self):
        util.set_now(START + timedelta(hours=1))
        return pipeline.run(self.store, self.cfg)

    def signal(self, tid):
        return self.store.get("signals", tid)


def test_one_question_becomes_a_turn():
    b = Inbox()
    b.rows["directory"] = [{"person": " ann@example.invalid", "team": "Sales"}, {"person": None, "team": "x"}]
    b.asks("t1", question={"text": "What was revenue for bob@example.com?"}, tool_calls=[{"name": "execute_sql", "type": "fn", "args": "secret"}, "other"], duration_ms="12.7", sql="SELECT 1", agent="agent:a", cited_assets=[{"name": "s.fin.a"}, {"full_name": "s.fin.b"}, "s.fin.c"])
    b.asks("t2", conv=None, person="Zed", answer=None, status=None, duration_ms="", cited_assets=None, question=None), b.asks(None), b.asks("t1", question="again")
    stats = b.run()
    t, two = b.store.get("turns", "t1"), b.store.get("turns", "t2")
    assert (stats["turns"], stats["cases_opened"], stats["skipped"]) == (2, 0, None) and b.store.count("turns") == 2
    assert (t["question"], t["team"], t["cited_assets"], t["tools"], t["duration_ms"], t["status"], t["sql"], t["agent"], t["ingested_at"], t["conversation_id"], t["pattern_key"]) == ("What was revenue for bob@example.com?", "Sales", ["s.fin.a", "s.fin.b", "s.fin.c"], [{"name": "execute_sql", "type": "fn"}, {"name": "other"}], 12, "ok", "SELECT 1", "agent:a", util.iso(), "c", privacy.key(t["question"])) and t["person_hash"] == privacy.hash_person("ann@example.invalid", b.cfg)
    assert (two["conversation_id"], two["team"], two["question"], two["answer"], two["status"], two["duration_ms"], two["cited_assets"], two["sql"], two["error"]) == ("t2", "unknown", "", "", "ok", None, [], None, None)
    r = b.store.get("turns_redacted", "t1")
    assert "bob@example" not in json.dumps(r) and r["domain"] == "fin" and r["pattern_key"] == t["pattern_key"] and r["team"] == "Sales" and "sql" not in r and b.log("intake.run")[0]["detail"]["turns"] == 2
    assert setting(b.store, "intake.watermark.traces") == b.at(0) and b.run()["turns"] == 0 and b.store.count("turns") == 2


def test_what_is_switched_off_or_not_attached():
    for b, words in ((Inbox(genie_one_tracing=False), "flag is off"), (Inbox(sources={"traces": {"location": " "}}), "no trace table")):
        assert words in b.run()["skipped"] and len(b.log("intake.skipped")) == 1 and b.log("intake.run") == []
    b = Inbox()
    b.rows["directory"] = OSError("x")
    b.asks("t1")
    assert b.run()["directory_error"] == "OSError" and b.store.get("turns", "t1")["team"] == "unknown"
    b = Inbox(audit_logs=False)
    b.asks("t1"), b.rows["audit"].append({"conversation_id": "c", "action": "share", "time": b.at(1)})
    assert b.run()["shares"] == 0 and not b.signal("t1")["share"]


def test_how_far_back_each_run_reads():
    b = Inbox()
    b.asks("t1", 50)
    b.run()
    assert {x[0]: x for x in b.read}["src.traces"][1:] == ("time", util.ago(days=45))
    real = type(b.cfg)({**b.cfg.data, "deployment": {**b.cfg.data["deployment"], "mode": "databricks"}})
    b.read.clear(), pipeline._read(b.store, real, "audit")
    assert b.read[-1][2] == util.ago(days=3), "a real workspace is not read from its beginning"
    b.read.clear(), b.run()
    assert {x[0]: x for x in b.read}["src.traces"][2] == b.at(20), "half an hour behind the newest row"
    b.cfg = b.cfg.with_overrides({"intake": {"lookback_minutes": 0}})
    b.read.clear(), b.run()
    assert {x[0]: x for x in b.read}["src.traces"][2] == b.at(50)
    b.rows["traces"].clear(), b.asks("t0", 30), set_setting(b.store, "intake.watermark.traces", b.at(55), "x")
    b.cfg = b.cfg.with_overrides({"intake": {"lookback_minutes": 30}})
    assert b.run()["turns"] == 1 and setting(b.store, "intake.watermark.traces") == b.at(55), "the checkpoint never goes back"


def test_a_time_inside_another_column():
    over = {"traces": {**SOURCES["traces"], "mapping": {**SOURCES["traces"]["mapping"], "time": "info.at"}}}
    b = Inbox(sources={**SOURCES, **over})
    for k, when in enumerate((START - timedelta(days=60), START, None)):
        b.asks(f"t{k}", info={"at": util.iso(when) if when else None})
    b.run()
    assert [t["turn_id"] for t in b.store.select("turns")] == ["t1"] and b.read[1][1] is None
    with pytest.raises(RuntimeError, match="top-level time column"):
        pipeline._read(b.store, type(b.cfg)({**b.cfg.data, "deployment": {**b.cfg.data["deployment"], "mode": "databricks"}}), "traces")


def test_thumbs():
    b = Inbox()
    b.asks("t1"), b.asks("t2", 1, "d"), b.asks("t3", 2, "e")
    b.thumb("t1", "thumbs_up" if "thumbs_up" in b.cfg.get("annotation_values.up") else b.cfg.get("annotation_values.up")[0], 9), b.thumb("t1", b.cfg.get("annotation_values.down")[0], 5)
    b.thumb("t2", {"value": str(b.cfg.get("annotation_values.down")[0]).upper()}, 6), b.thumb("t3", "maybe"), b.thumb(None, b.cfg.get("annotation_values.up")[0]), b.thumb("gone", b.cfg.get("annotation_values.up")[0])
    s = b.run()
    assert s["annotations"] == 6 and [b.signal(t)["thumb"] for t in ("t1", "t2", "t3")] == ["up", "down", None] and b.signal("t1")["thumb_time"] == b.at(9) and s["cases_opened"] == 1
    c, = b.store.select("cases")
    assert (c["turn_id"], c["trigger"]) == ("t2", "thumbs_down")
    assert b.run()["cases_opened"] == 0
    b.rows["annotations"] = [{"trace_id": "t1", "value": b.cfg.get("annotation_values.down")[0], "time": b.at(8)}]
    set_setting(b.store, "intake.watermark.annotations", b.at(0), "x")
    b.run()
    assert b.signal("t1")["thumb"] == "up", "an older thumb does not replace a newer one"
    b.thumb("t1", b.cfg.get("annotation_values.down")[0], 9), b.run()
    assert b.signal("t1")["thumb"] == "down" and b.store.count("cases") == 1 and b.store.select("cases")[0]["turn_ids"] == ["t2", "t1"]


def test_a_failure_nobody_reported():
    b = Inbox()
    b.asks("t1", status="error", answer="")
    b.asks("t2", 1, "d")
    s = b.run()
    assert s["cases_opened"] == 1 and b.store.select("cases")[0]["trigger"] == "silent_failure" and b.store.get("scores", "t1")["basis"] == ["error", "abandon"] and b.run()["cases_opened"] == 0


def test_shares_from_the_audit_log():
    b = Inbox()
    b.asks("t1", 0), b.asks("t2", 10)
    for action, minute in (("createShare", 5), ("createShare", 5), ("viewed", 12), (None, 12)):
        b.rows["audit"].append({"conversation_id": "c", "action": action, "time": b.at(minute)})
    b.rows["audit"].append({"conversation_id": None, "action": "share", "time": b.at(1)})
    assert b.run()["shares"] == 2 and b.signal("t1")["share"] and not b.signal("t2")["share"] and b.store.count("intake_shares") == 1
    b.rows["audit"] = []
    b.asks("t3", 20), b.run()
    assert b.signal("t1")["share"], "a later run still knows of it"


def test_a_run_that_died_half_way_is_completed():
    b = Inbox()
    b.asks("t1"), b.asks("t2", 1, "d")
    b.run()
    b.store.delete("turns_redacted", {"turn_id": "t1"}), b.store.delete("signals", {"turn_id": "t2"}), b.store.delete("signals", {"turn_id": "t1"})
    assert b.run()["turns"] == 0 and b.store.count("turns_redacted") == 2 and b.signal("t1") and b.signal("t2")


def test_a_second_look_at_what_was_redacted(monkeypatch):
    b = Inbox(redaction_model=True)
    b.asks("t1", question="What did Alpine owe?", answer=None), b.asks("t2", 1, "d", question="What did Birch owe?"), b.asks("t3", 2, "e")
    def second(texts, cfg, store, platform):
        out = [privacy.WITHHELD if "Alpine" in t else t.replace("Birch", "[NAME]") for t in texts]
        return out, {"withheld": sum(x == privacy.WITHHELD for x in out), "changed": sum(a != x for a, x in zip(texts, out))}
    monkeypatch.setattr(privacy, "second_pass", second)
    s = b.run()
    red, raw = ({r["turn_id"]: r for r in b.store.select(t)} for t in ("turns_redacted", "turns"))
    assert (s["redaction_withheld"], s["redaction_second_pass_changed"]) == (1, 2) and red["t1"]["question"] == privacy.WITHHELD and red["t2"]["question"] == "What did [NAME] owe?" and not red["t1"]["answer"]
    assert red["t1"]["pattern_key"].startswith("zq") and red["t2"]["pattern_key"].startswith("owe zq") and "birch" not in red["t2"]["pattern_key"] and all(raw[t]["pattern_key"] == red[t]["pattern_key"] for t in red) and red["t3"]["pattern_key"] == privacy.key("What was net revenue?")
    b.store.delete("turns_redacted", {"turn_id": ("in", ["t1", "t2", "t3"])}), b.store.update("turns", {}, {"pattern_key": "old"})
    b.run()
    assert b.store.get("turns", "t2")["pattern_key"] == red["t2"]["pattern_key"]


# ---- signals of one conversation --------------------------------------------------------------------------------------------------------
def talk(*turns, shares=()):
    out = []
    for k, t in enumerate(turns):
        out.append({"turn_id": f"t{k}", "time": util.iso(START + timedelta(minutes=t.pop("at", k))), "person_hash": "p", "question": "What was net revenue last month?", "answer": "It was 5,000.", "status": "ok", "cited_assets": [], "tools": [], **t})
    return list(signals.conversation_signals(out, [util.iso(START + timedelta(minutes=m)) for m in shares], BASE).values())


def test_what_a_conversation_says():
    a, b = talk({}, {"at": 10})
    assert a["rephrase"] and not b["rephrase"] and a["follow_ups"] == 0 and a["impact_tier"] == 0
    a, b = talk({}, {"at": 10.1})
    assert not a["rephrase"] and a["follow_ups"] == 1 and a["impact_tier"] == 1
    assert not talk({}, {"person_hash": "q"})[0]["rephrase"] and not talk({}, {"question": "How many people were hired?"})[0]["rephrase"] and talk({}, {"question": "How many people were hired?"}, {"question": "Which region sold most?"})[0]["follow_ups"] == 2
    note = {"question": "That is too high, I expected 3,000.", "answer": ""}
    a, b = talk({}, note)
    assert a["stated_expectation"] and not b["stated_expectation"] and not talk({}, {**note, "person_hash": "q"})[0]["stated_expectation"] and not talk({}, {"question": "Thanks.", "answer": ""})[0]["stated_expectation"]
    a, _, c = talk({}, {"question": "Thanks.", "answer": ""}, note)
    assert a["stated_expectation"]
    assert talk({"status": "cancelled"})[0]["cancel"] and talk({"status": "error", "answer": ""})[0]["abandon"] and not talk({"status": "error", "answer": ""}, {})[0]["abandon"] and not talk({})[0]["abandon"]


def test_what_was_made_of_an_answer():
    for tool, name in (("create_schedule", "schedule"), ("create_dashboard", "artifact"), ("send_email", "notification")):
        a, b = talk({}, {"question": "Do it", "answer": "", "tools": [{"name": tool}]})
        assert a[name] and not b[name] and a["impact_tier"] == 3 and talk({"tools": [tool]})[0][name] and talk({"question": "Do it", "answer": "", "tools": [{"name": tool}]})[0][name]
    assert talk({"tools": [{"name": "ask_user"}]})[0]["clarifying_question"] and not talk({"tools": None})[0]["clarifying_question"]
    a, b = talk({}, {"at": 5}, shares=(4,))
    assert a["share"] and not b["share"] and a["impact_tier"] == 2
    a, b = talk({}, {"at": 5}, shares=(5,))
    assert b["share"] and not a["share"] and not talk({"at": 5}, shares=(4,))[0]["share"]


@pytest.mark.parametrize("turn, yes", [({"cited_assets": ["a"]}, True), ({"status": "error"}, True), ({"answer": "It was 5,000."}, True), ({"answer": "It was 5,000 or 6,000."}, True), ({"answer": "Which region?"}, False), ({}, False)])
def test_whether_a_turn_gave_an_answer(turn, yes):
    assert signals.is_answering(turn) is yes


def test_the_score_moves_with_each_signal():
    s = lambda status="ok", **kw: signals.satisfaction(kw, status)  # noqa: E731
    base = s()
    assert base == {"satisfaction": 0.72, "low": 0.4, "high": 1.0, "basis": ["base_rate"]}
    good, bad = ("share", "schedule", "artifact", "notification", "follow_ups"), ("rephrase", "cancel", "abandon", "stated_expectation")
    assert all(s(**{k: True})["satisfaction"] > 0.72 and s(**{k: True})["basis"] == [k] for k in good) and all(s(**{k: True})["satisfaction"] < 0.72 for k in bad) and s("error")["basis"] == ["error"] and s("error")["satisfaction"] < s(rephrase=True)["satisfaction"]
    assert s(thumb="up")["satisfaction"] > s(**{k: True for k in good[:2]})["satisfaction"] > 0.9 and s(thumb="down")["satisfaction"] < 0.1 and s(thumb="up")["basis"] == ["thumb_up"]
    width = lambda x: round(x["high"] - x["low"], 2)  # noqa: E731
    half = lambda w: 0.32 / math.sqrt(1 + w)  # noqa: E731
    p = s(rephrase=True)
    assert p["high"] == pytest.approx(p["satisfaction"] + half(1), abs=1e-3) and p["low"] == pytest.approx(p["satisfaction"] - half(1), abs=1e-3) and s(follow_ups=3)["low"] == pytest.approx(s(follow_ups=3)["satisfaction"] - half(0.5), abs=1e-3) and s(thumb="up")["low"] == pytest.approx(s(thumb="up")["satisfaction"] - half(4), abs=1e-3) and s("error")["low"] == pytest.approx(max(0, s("error")["satisfaction"] - half(2)), abs=1e-3) and width(s(thumb="down")) < width(base)
    assert s(thumb="up", rephrase=True)["basis"] == ["thumb_up", "rephrase"]


# ---- reading a row ----------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("row, path, got", [({"a": 1}, "a", 1), ({"a": {"b": 2}}, "a.b", 2), ({"a": '{"b": [3, 4]}'}, "a.b.-1", 4), ({"a": [1, 2]}, "a.0", 1), ({"a": [1, 2]}, "a.2", None), ({"a": [1, 2]}, "a.-2", 1), ({"a": [1, 2]}, "a.-3", None), ({"a": [1]}, "a.x", None), ({"a": 5}, "a.b", None), ({"a": "x"}, "a.b", None), ({}, "a", None), ({"a": 1}, "", None), ({"a": 1}, None, None), ({"a": {"b": None}}, "a.b.c", None), ({"a": 0}, "a", 0)])
def test_picking_a_field(row, path, got):
    assert extract.pick(row, path) == got


@pytest.mark.parametrize("value, got", [(None, []), ("", []), (" null ", []), ("x", ["x"]), ('["a", null]', ["a"]), ('{"a": 1}', [{"a": 1}]), ("5", ["5"]), ([1, None], [1]), ((1, 2), [1, 2]), (7, [7]), ({"a": 1}, [{"a": 1}]), ("[" * 100_000, ["[" * 100_000])])
def test_a_list_however_it_comes(value, got):
    assert extract.as_list(value) == got


@pytest.mark.parametrize("value, got", [(None, None), ("a", "a"), (5, "5"), ({"text": "a", "content": "b"}, "a"), ({"content": "b"}, "b"), ({"answer": "c"}, "c"), ({"message": "d"}, "d"), ({"value": "e"}, "e"), ({"text": 5, "value": "e"}, "e"), ({"x": 1}, '{"x": 1}'), ([1], "[1]")])
def test_a_text_however_it_comes(value, got):
    assert extract.as_text(value) == got


def test_guessing_which_column_is_which():
    cols = [{"name": n} for n in ("Request_Time", "user_email", "request", "trace_id", "State")]
    assert extract.suggest_mapping(cols, {"trace_id": "trace_id", "time": "event", "person": None, "question": "request.question", "status": "", "answer": "zz", "odd": None}) == {"trace_id": "trace_id", "time": "Request_Time", "person": "user_email", "question": "request.question", "status": "State", "answer": "", "odd": ""}


# ---- what is too old to keep --------------------------------------------------------------------------------------------------------------------------
def old_rows(b):
    made = {}
    for name, days in (("old", 91), ("new", 89)):
        at = util.ago(days=days)
        b.add("turns", turn_id=name, time=at, person_hash=name), b.add("turns_redacted", turn_id=name, time=at, person_hash=name)
        for t, col, more in (("findings", "created_at", {"case_id": name}), ("reruns", "created_at", {"case_id": name}), ("deliberations", "time", {"case_id": name}), ("spans", "started_at", {}), ("work_runs", "finished_at", {}), ("alerts", "time", {"seen": True}), ("spend", "time", {}), ("messages", "time", {"case_id": name}), ("intents", "updated_at", {"state": "done"}), ("metrics", "at", {}), ("intake_shares", "at", {"turn_id": name})):
            b.add(t, **{col: at, **more})
            made[t] = made.get(t, 0) + 1
    b.add("alerts", time=util.ago(days=91), seen=False), b.add("intents", updated_at=util.ago(days=91), state="open")
    for cid, state, days, search in (("c1", "learn", 91, "q"), ("c2", "close", 91, "q"), ("c3", "act", 91, "q"), ("c4", "learn", 89, "q"), ("old", "learn", 91, "q"), ("c6", "learn", 91, None)):
        b.add("cases", case_id=cid, state=state, opened_at=util.ago(days=days), search=search, turn_ids=[])
    return ["turns", "turns_redacted", *made]


def test_what_retention_removes():
    b = Board()
    tables = old_rows(b)
    out = pipeline.retention(b.store, b.cfg)
    assert {t: out[t] for t in tables} == {t: 1 for t in tables} and out["case_text"] == 3 and [t["turn_id"] for t in b.store.select("turns")] == ["new"] and b.store.count("alerts", {"seen": False}) == 1 and b.store.count("intents", {"state": "open"}) == 1
    assert {c["case_id"]: c["search"] for c in b.store.select("cases")} == {"c1": None, "c2": None, "c3": "q", "c4": "q", "old": None, "c6": None} and b.log("retention.run")[0]["detail"]["cutoff"] == util.ago(days=90) and "held" not in b.log("retention.run")[0]["detail"]
    assert pipeline.retention(b.store, b.cfg)["turns"] == 0


def test_thumbs_scores_and_steps_go_with_what_they_were_about(monkeypatch):
    from core import erasure
    for hold, gone in ((None, {"old"}), ({"all": False, "turns": ["old"], "cases": ["old"]}, set())):
        b = Board()
        old_rows(b)
        b.add("cases", case_id="open", state="review", opened_at=util.ago(days=91), turn_ids=[])
        for name in ("old", "new"):
            b.add("signals", turn_id=name, thumb="down"), b.add("scores", turn_id=name, satisfaction=0.5, scored_at=util.ago(days=91))
        for case_id, days in (("old", 91), ("open", 91), ("c4", 89)):
            b.add("beliefs", case_id=case_id, step=0, time=util.ago(days=days))
        b.add("beliefs", case_id="c1", step=0, time=util.ago(days=91))
        monkeypatch.setattr(erasure, "on_hold", lambda store, hold=hold: hold)
        out = pipeline.retention(b.store, b.cfg)
        left = lambda t, k: {r[k] for r in b.store.select(t)}  # noqa: E731
        assert left("signals", "turn_id") == left("scores", "turn_id") == {"old", "new"} - gone and left("beliefs", "case_id") == {"old", "open", "c4"} - gone and (out["signals"], out["scores"], out["beliefs"]) == (len(gone), len(gone), 1 + len(gone))


def test_what_a_legal_hold_keeps(monkeypatch):
    from core import erasure
    b = Board()
    old_rows(b)
    monkeypatch.setattr(erasure, "on_hold", lambda store: {"all": False, "turns": ["old"], "cases": ["old"]})
    out = pipeline.retention(b.store, b.cfg)
    assert out["turns"] == out["turns_redacted"] == out["findings"] == out["messages"] == out["intake_shares"] == 0 and out["metrics"] == out["spend"] == 1 and out["case_text"] == 2 and b.store.get("cases", "old")["search"] == "q" and b.log("retention.run")[0]["detail"]["held"] == "some people"
    b = Board()
    old_rows(b)
    monkeypatch.setattr(erasure, "on_hold", lambda store: {"all": True, "turns": [], "cases": []})
    assert set(pipeline.retention(b.store, b.cfg)) == {"copies"} and b.store.count("turns") == 2 and b.log("retention.run")[0]["detail"]["held"] == "everything"
