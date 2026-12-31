"""The Steward: one draft for each cause, a change a machine can carry out, and drafts and their log entry in one step."""
import itertools
from collections import Counter

from agents.base import Ctx
from agents.steward import agent as steward
from board.schema import SUB_CAUSES
from core import intents, truth
from product import by_hand

AT = "2026-12-01T10:00:00.000Z"
PARTS = {"wrong_source": "source", "wrong_metric_definition": "measure", "wrong_time_window": "window", "wrong_filter": "filter", "wrong_aggregation": "aggregate", "wrong_join_grain": "join",
         "presentation_error": "unit", "lost_context": "context", "should_have_asked": "ask", "missing_knowledge": "page", "wrong_agent": "agent"}


def _drafted(s):
    out = {}
    for f in s.select("fixes", order="created_at asc"):
        out.setdefault(f["case_id"], []).append(f)
    return out


def test_one_draft_for_each_cause_and_one_text_for_the_person(stage2):
    s = stage2.store
    for case_id, fixes in _drafted(s).items():
        v = stage2.verdict(case_id)
        named = {str(x).split(":")[-1] for x in [v["sub_cause"] or v["verdict"], *(c["cause"] for c in v["contributing"] or [])]} - {"belief_wrong", "unresolved"}
        assert Counter(f["cause"] for f in fixes if f["type"] not in truth.TELLING) == Counter(named), (case_id, named)
        assert sum(f["type"] in ("reply", "explanation") for f in fixes) == (0 if steward._nobody(s.get("cases", case_id)) else 1) or v["verdict"] == "unresolved"


def test_every_pair_of_causes_gets_a_draft_each(make_world):
    """All 13 causes and a wrong table, two at a time, on one real case: a draft for each, a patch only where the right value is known."""
    w, n, unknown = make_world(investigate=True), 0, 0
    s = w.store
    case = next(c for c, e, v in w.labelled() if v and v["sub_cause"] == "wrong_source")
    ctx, base = Ctx(s, w.cfg, w.platform, case), w.verdict(case["case_id"])
    s.insert("findings", {"finding_id": "full", "case_id": case["case_id"], "agent": "access_steward", "claim": "visibility_full", "value": {}, "confidence": 1.0, "created_at": AT})
    for a, b in itertools.product(SUB_CAUSES, [*SUB_CAUSES, "data_wrong"]):
        if a == b:
            continue
        s.delete("fixes", {"case_id": case["case_id"]})
        verdict = {**base, "verdict": "ai_wrong", "sub_cause": a, "contributing": [{"cause": a}, {"cause": b, "asset": None}]}
        rows = steward.draft(ctx, verdict)
        assert [r["cause"] for r in rows] == [a, b, None] and rows[-1]["type"] == "reply" and len({r["draft"] for r in rows}) == 3
        for r in rows[:-1]:
            assert (r["patch"] or {}).get("part") in (PARTS.get(r["cause"]), None) and "None" not in r["draft"]
            assert ("No exact change is attached" in r["draft"]) == (r["patch"] is None and r["cause"] in PARTS), r["cause"]
            unknown += r["patch"] is None and r["cause"] in PARTS
        s.update("verdicts", {"verdict_id": base["verdict_id"]}, {k: verdict[k] for k in ("verdict", "sub_cause", "contributing")})
        s.update("fixes", {"case_id": case["case_id"], "type": ("!=", "reply")}, {"state": "handed_off", "handed_off_at": AT})
        reply = s.get("fixes", rows[-1]["fix_id"])
        assert not by_hand.lies(reply["draft"], by_hand.of(s, reply)) and truth.check(reply["draft"], truth.facts(s, reply)) is True, (a, b, reply["draft"])
        n += 1
    assert unknown
    print(f"\n{n} pairs, {unknown} drafts that say no exact change is attached")


def test_no_metric_no_patch():
    """A change for a figure nobody can name could not be tested, and would be made to the wrong one."""
    class Route:
        asked = type("A", (), {"window": "last month"})
        get = staticmethod(lambda name: "main.a.b")
        def __init__(self, metric): self.context = type("C", (), {"metric": metric, "window": None})
    for cause in SUB_CAUSES:
        assert steward.patch_for(cause, Route(None)) is None
        assert (steward.patch_for(cause, Route("net_revenue")) or {}).get("part") == PARTS.get(cause)


def test_a_patch_is_typed_and_a_guess_is_never_one(stage3):
    seen = Counter()
    for f in stage3.store.select("fixes"):
        p = f["patch"]
        if p is None:
            assert f["type"] in truth.TELLING or f["cause"] not in PARTS or "No exact change is attached" in f["draft"], f["cause"]
            continue
        assert set(p) - {"window"} == {"part", "to", "metric"} and p["part"] == PARTS[f["cause"]] and all(isinstance(x, str) and x for x in p.values())
        assert f["type"] in ("ontology_page", "agent_instruction", "clarification_rule")
        if p["part"] in ("source", "agent"):
            assert f"`{p['to']}`" in f["draft"]           # the text and the patch say the same
        seen[p["part"]] += 1
    assert len(seen) >= 5, seen
    print(f"\n{sum(seen.values())} patches, {dict(seen)}")


def test_no_verified_figure_in_a_reply_unless_everybody_may_see_it(stage3):
    """A draft for the owners may give the figure. A text for one person gives it only when visibility is known to be full."""
    s, given, kept = stage3.store, 0, 0
    for f in s.select("fixes", {"type": ("in", ["reply", "explanation"])}):
        rows = s.select("findings", {"case_id": f["case_id"]})
        right = [r["value"].get("verified_value") for r in rows if r["claim"] == "answer_incorrect"]
        full = [r for r in rows if r["claim"] == "visibility_full"] and not [r for r in rows if r["claim"] in ("visibility_scoped", "visibility_unknown")]
        said = [float(x.replace(",", "")) for x in by_hand.FIGURE.findall(f["draft"].split('"')[-1]) if x.replace(",", "").replace("-", "")]
        shown = any(r is not None and any(abs(r - x) <= 0.006 * max(1, abs(r)) for x in said) for r in right)
        assert not shown or full, f["draft"]
        given, kept = given + shown, kept + (bool(right) and not shown)
    assert given + kept >= 5
    print(f"\n{given} replies give the certified figure, {kept} leave it out")


def test_drafts_and_their_log_entry_are_one_step(make_world, monkeypatch):
    """The step is cut short after its intent is written: finishing it leaves each draft once and the entry once."""
    w = make_world()
    s, real, cut = w.store, intents.run, []

    def broken(store, kind, *a, **k):
        if kind == "steward.draft" and not cut:
            cut.append(a[0])
            store_insert = store.insert
            def once(table, rows):
                if table == "fixes":
                    raise RuntimeError("the machine stopped")
                return store_insert(table, rows)
            monkeypatch.setattr(store, "insert", once)
            try:
                return real(store, kind, *a, **k)
            finally:
                monkeypatch.setattr(store, "insert", store_insert)
        return real(store, kind, *a, **k)
    monkeypatch.setattr(intents, "run", broken)
    try:
        w.investigate()
    except RuntimeError:
        pass
    monkeypatch.setattr(intents, "run", real)
    w.investigate()
    assert cut
    log = [a for a in s.select("activity_log", {"action": "steward.drafted"}) if a["subject"] == cut[0]]
    fixes = s.select("fixes", {"case_id": cut[0]})
    assert fixes and len(log) >= 1 and len({f["fix_id"] for f in fixes}) == len(fixes)
    for case_id, rows in _drafted(s).items():
        entries = [a for a in s.select("activity_log", {"action": "steward.drafted", "subject": case_id})]
        assert sum(len(a["detail"]["types"]) for a in entries) == sum(r["type"] not in ("follow_up", "recall_notice") for r in rows), case_id


def test_nobody_is_written_to_about_arbiters_own_check():
    assert steward._nobody({"turn_id": "sentinel_1"}) and steward._nobody({"turn_id": "planted_1"}) and not steward._nobody({"turn_id": "tr-1"}) and not steward._nobody({"turn_id": None})


def test_two_fixes_that_contradict_each_other_are_named(make_world):
    """Another case has a change under way that sends the same figure to another table: the approver is told."""
    w = make_world(investigate=True)
    s = w.store
    mine = next(f for f in s.select("fixes") if (f["patch"] or {}).get("part") == "source")
    case = s.get("cases", mine["case_id"])
    s.insert("cases", {"case_id": "other", "state": "prove", "turn_id": "x", "turn_ids": ["x"], "opened_at": AT})
    s.insert("fixes", {"fix_id": "fix_other", "case_id": "other", "type": "ontology_page", "state": "awaiting_approval", "title": "t", "draft": "d", "target": "x", "created_at": AT, "patch": {**mine["patch"], "to": "main.other.table"}})
    s.delete("fixes", {"case_id": case["case_id"]})
    steward.draft(Ctx(s, w.cfg, w.platform, case), w.verdict(case["case_id"]))
    said = [f["value"] for f in s.select("findings", {"case_id": case["case_id"], "claim": "fix_conflict"})]
    assert "fix_other" in {v["with_definition"] for v in said}
    s.update("fixes", {"fix_id": "fix_other"}, {"patch": mine["patch"]})
    s.delete("fixes", {"case_id": case["case_id"]})
    steward.draft(Ctx(s, w.cfg, w.platform, case), w.verdict(case["case_id"]))
    assert "fix_other" not in {f["value"]["with_definition"] for f in s.select("findings", {"case_id": case["case_id"], "claim": "fix_conflict"})}


def test_a_draft_that_was_delayed_says_the_same(make_world, monkeypatch):
    """An outage of three weeks between the verdict and the drafts: how many questions the change would touch is counted from the case, not from the day."""
    from datetime import timedelta
    from core import util
    w = make_world(investigate=True)
    s, seen = w.store, []
    case = s.get("cases", next(f["case_id"] for f in s.select("fixes") if f["patch"]))
    for later in (0, 21):
        monkeypatch.setattr(util, "_NOW_OVERRIDE", util.now() + timedelta(days=later))
        s.delete("fixes", {"case_id": case["case_id"]})
        steward.draft(Ctx(s, w.cfg, w.platform, case), w.verdict(case["case_id"]))
        seen.append([f["value"] for f in s.select("findings", {"case_id": case["case_id"], "agent": "steward"}, order="claim asc")])
    assert seen[0] == seen[1] and any("questions" in v for v in seen[0])
