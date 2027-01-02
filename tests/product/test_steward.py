"""The Steward: one draft for each cause, a change a machine can carry out, and drafts and their log entry in one step."""
import itertools
from collections import Counter

import pytest

from agents.base import Ctx
from agents.steward import agent as steward
from board.schema import SUB_CAUSES
from core import intents, truth
from product import by_hand, stores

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
        broken = {f["value"]["asset"] for f in s.select("findings", {"case_id": case_id, "claim": "source_unhealthy"}) if f["value"].get("material") != "no"} if "data_wrong" in named else set()
        assert Counter(f["cause"] for f in fixes if f["type"] not in truth.TELLING) == Counter([*(named - {"data_wrong"}), *["data_wrong"] * (max(1, len(broken)) if "data_wrong" in named else 0)]), (case_id, named)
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
            assert ("No exact change is attached" in r["draft"] or r["type"] == "data_incident") == (r["patch"] is None and r["cause"] in (*PARTS, "data_wrong", "tool_error")), r["cause"]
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


def test_a_patch_is_typed_and_a_guess_is_never_one(make_world):
    seen = Counter()
    for f in stores.confirmed(make_world(reruns=True, investigate=True)).store.select("fixes"):      # most causes are held for a person first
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


@pytest.mark.parametrize("reruns", [True, False])
def test_two_fixes_that_contradict_each_other_are_named(make_world, reruns):
    """Another case has a change under way that sends the same figure to another table: the approver is told."""
    w = stores.confirmed(make_world(reruns=reruns, investigate=True))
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


GOOD, BAD, AGENT = "main.finance.revenue_certified", "main.finance.bookings_raw", "agent:finance_genie"


def _board(s, case_id, cited, agent=AGENT, *found):
    """One case with nothing on its board but what is handed in."""
    s.delete("findings", {"case_id": case_id})
    s.delete("fixes", {"case_id": case_id})
    turn = s.get("cases", case_id)["turn_id"]
    for t in ("turns", "turns_redacted"):
        s.update(t, {"turn_id": turn}, {"cited_assets": cited, "agent": agent})
    for i, (claim, value) in enumerate(found):
        s.insert("findings", {"finding_id": f"b{i}", "case_id": case_id, "agent": "x", "claim": claim, "value": value, "confidence": 0.9, "created_at": f"2026-12-01T10:00:0{i}.000Z"})


def test_a_definition_page_never_calls_the_certified_table_the_wrong_one(make_world):
    """Whoever decided and whatever is on the board: a page names a wrong table only from evidence, and says so where there is none."""
    w = make_world(investigate=True)
    s, n = w.store, 0
    case = next(c for c, e, v in w.labelled() if v and v["sub_cause"] == "wrong_source")
    base, cid = w.verdict(case["case_id"]), case["case_id"]
    causes = {"none": [], "of this cause": [("context_cause", {"sub_cause": "wrong_source", "asset": BAD})], "the last is another cause": [("context_cause", {"sub_cause": "wrong_source", "asset": BAD}), ("context_cause", {"sub_cause": "wrong_time_window"})],
              "only the SQL": [("sql_part", {"part": "source", "outcome": "different", "expected": GOOD, "found": BAD})], "the certified one": [("context_cause", {"sub_cause": "wrong_source", "asset": GOOD})]}
    for (kind, board), cited in itertools.product(causes.items(), ([GOOD], [BAD], [GOOD, BAD], [AGENT, GOOD], [], ["revenue_certified"], ["main.x.one", "main.x.two"])):
        _board(s, cid, cited, AGENT, *board)
        for others in ([], [{"cause": "ai_wrong:wrong_time_window", "asset": None}], [{"cause": "ai_wrong:wrong_source", "asset": "main.x.second"}]):
            s.delete("fixes", {"case_id": cid})
            row = steward.draft(Ctx(s, w.cfg, w.platform, s.get("cases", cid)), {**base, "contributing": others})[0]
            text, patch = row["draft"], row["patch"]
            known = kind not in ("none", "the certified one") or any(x["asset"] == "main.x.second" for x in others)
            wrong = [t for t in cited if t in (BAD, "main.x.one", "main.x.two")]
            contradicted = not known and not wrong and (bool([t for t in cited if t != AGENT]) or kind == "the certified one")
            assert row["cause"] == "wrong_source" and (row["type"] == "data_incident") == contradicted
            n += 1
            if contradicted:        # a page that names what was read already would change nothing: somebody has to find out why
                assert patch is None and f"came from `{GOOD}` already" in text and "would change nothing" in text and "must be answered from" not in text and row["target"] == "The platform team", text
                continue
            assert f"must be answered from `{GOOD}`" in text and "already" not in text and patch["to"] == GOOD
            rest = text.split(f"must be answered from `{GOOD}`")[1]
            assert f"{GOOD}`, which" not in rest and "`revenue_certified`, which" not in rest and f"and `{GOOD}`" not in rest and AGENT not in text, text
            assert ("The answer read `" in text) == known and ("The answer cites" in text) == (not known and bool(wrong)), (kind, cited, text)
            assert not wrong or known or f"The answer cites {' and '.join(f'`{t}`' for t in wrong)}, which {'is' if len(wrong) == 1 else 'are'} not certified for this metric." in text, (kind, cited, text)
            assert "No exact change is attached" not in text, (kind, cited, text)
    print(f"\n{n} pages from {len(causes)} kinds of evidence")


def test_a_table_is_never_called_the_agent(make_world):
    w = stores.confirmed(make_world(investigate=True))
    s = w.store
    case = next(c for c, e, v in w.labelled() if v and v["sub_cause"] == "wrong_agent")
    base, cid = w.verdict(case["case_id"]), case["case_id"]
    right = next(f["patch"]["to"] for f in s.select("fixes", {"case_id": cid, "cause": "wrong_agent"}))
    other = AGENT if right != AGENT else "agent:claims_genie"
    for agent, cited, board, named in ((other, ["main.members.enrollment"], [], [other]), (None, ["main.members.enrollment"], [], []), (right, ["main.members.enrollment"], [], []), (None, ["main.a.b", other], [], [other]),
                                       ("The finance room", ["main.a.b"], [], ["The finance room"]), (None, ["main.a.b"], [("context_cause", {"sub_cause": "wrong_agent", "asset": other})], [other]),
                                       (right, ["main.a.b"], [("context_cause", {"sub_cause": "wrong_agent", "asset": "main.a.b"})], [])):
        _board(s, cid, cited, agent, *board)
        row = steward.draft(Ctx(s, w.cfg, w.platform, s.get("cases", cid)), {**base, "contributing": []})[0]
        text = row["draft"]
        assert row["cause"] == "wrong_agent" and not any(f"`{t}`" in text for t in cited if not t.startswith("agent:")), text
        assert [x for x in (other, "The finance room") if f"They went to `{x}`. Narrow the description of `{x}`" in text] == named and f"went to `{right}`" not in text
        assert (row["patch"] is None) == (agent == right)


def test_each_broken_table_gets_its_own_incident_and_the_person_hears_so_only_then(make_world):
    """Two tables, two owners. The reply says that the owner of the data was told once both incidents have gone out, and not with one."""
    w = make_world(investigate=True)
    s = w.store
    case = next(c for c, e, v in w.labelled() if v and v["verdict"] == "data_wrong")
    base, cid = w.verdict(case["case_id"]), case["case_id"]
    one, two = "main.claims.claims_daily", "main.pharmacy.rx_fills"
    first = {"asset": one, "check": "freshness", "age_hours": 220.0}
    for second, contributing, head in (({"check": "quality", "material": "yes"}, [{"cause": "data_wrong", "asset": two}], {}), ({"check": "quality"}, [], {}),
                                       ({"check": "freshness", "age_hours": 30.0}, [{"cause": "data_wrong", "asset": one}, {"cause": "data_wrong", "asset": two}], {}),
                                       ({"check": "changed_just_before", "age_hours": 2.0}, [{"cause": "data_wrong", "asset": two}], {"verdict": "ai_wrong", "sub_cause": "wrong_time_window"})):
        _board(s, cid, [one, two], AGENT, ("source_unhealthy", first), ("source_unhealthy", {"asset": two, **second}))
        s.update("verdicts", {"verdict_id": base["verdict_id"]}, {"contributing": contributing, "verdict": "data_wrong", "sub_cause": None, **head})
        rows = steward.draft(Ctx(s, w.cfg, w.platform, s.get("cases", cid)), {**base, "contributing": contributing, **head})
        incidents = [r for r in rows if r["type"] == "data_incident"]
        assert [r["title"] for r in incidents] == [f"Data incident: {one}", f"Data incident: {two}"] and [two in r["draft"] for r in incidents] == [False, True] and f"Engineer who owns {two}" == incidents[1]["target"]
        reply = s.get("fixes", rows[-1]["fix_id"])
        assert "The owner of the data has been told." in reply["draft"]
        s.update("fixes", {"case_id": cid, "type": ("!=", "reply")}, {"state": "handed_off", "handed_off_at": AT})
        assert truth.check(reply["draft"], truth.facts(s, reply)) is True and not by_hand.lies(reply["draft"], by_hand.of(s, reply))
        for r in incidents:             # one of the two was not sent
            s.update("fixes", {"fix_id": r["fix_id"]}, {"state": "rejected", "handed_off_at": None})
            assert truth.check(reply["draft"], truth.facts(s, reply)) is False and by_hand.lies(reply["draft"], by_hand.of(s, reply)) == ["The owner of the data has been told."]
            s.update("fixes", {"fix_id": r["fix_id"]}, {"state": "handed_off", "handed_off_at": AT})
    _board(s, cid, [one, two], AGENT, ("source_unhealthy", first), ("source_unhealthy", {"asset": two, "check": "quality", "material": "no"}))
    rows = steward.draft(Ctx(s, w.cfg, w.platform, s.get("cases", cid)), {**base, "contributing": []})
    assert [r["title"] for r in rows if r["type"] == "data_incident"] == [f"Data incident: {one}"]            # shown not to have moved the figure: nobody is sent after it


def test_each_refused_table_gets_a_request_to_its_own_owner(make_world):
    w = make_world(investigate=True)
    s = w.store
    case = next(c for c, e, v in w.labelled() if v and v["sub_cause"] == "access_gap")
    _board(s, case["case_id"], [], AGENT, *[("context_cause", {"sub_cause": "access_gap", "asset": t}) for t in ("main.pharmacy.rx_fills", "main.hr.salaries")])
    rows = steward.draft(Ctx(s, w.cfg, w.platform, s.get("cases", case["case_id"])), {**w.verdict(case["case_id"]), "contributing": []})
    asked = [r for r in rows if r["type"] == "access_request"]
    assert [[t for t in ("main.pharmacy.rx_fills", "main.hr.salaries") if f"`{t}`" in r["draft"] and t in r["target"]] for r in asked] == [["main.pharmacy.rx_fills"], ["main.hr.salaries"]]


def test_a_table_a_reviewer_did_not_name_is_not_picked_for_them(make_world):
    w = make_world(investigate=True)
    s = w.store
    case = next(c for c, e, v in w.labelled() if v and v["verdict"] == "data_wrong")
    for cited, named in ((["main.a.b"], "main.a.b"), (["main.a.b", "main.c.d"], None), ([], None), ([AGENT, "main.a.b"], "main.a.b")):
        _board(s, case["case_id"], cited)
        r = steward.draft(Ctx(s, w.cfg, w.platform, s.get("cases", case["case_id"])), {**w.verdict(case["case_id"]), "contributing": []})[0]
        assert r["type"] == "data_incident" and ("a reviewer found it was not right" in r["draft"]) == bool(named) and r["title"] == f"Data incident: {named or 'the tables behind the answer'}"
        assert ("is not on record" in r["draft"]) == (named is None) and all(f"`{t}`" in r["draft"] for t in cited if t != AGENT), r["draft"]


def test_the_owners_draft_leaves_the_figure_out_where_a_policy_limits_who_may_see_it(make_world):
    w = make_world(investigate=True)
    s = w.store
    case = next(c for c, e, v in w.labelled() if v and v["sub_cause"] == "wrong_source")
    wrong = ("answer_incorrect", {"answer_value": 0.042, "verified_value": 0.031})
    for scoped in (False, True):
        for cause in [c for c in SUB_CAUSES if c not in ("access_gap", "tool_error", "should_have_asked", "presentation_error")]:
            _board(s, case["case_id"], [BAD], AGENT, wrong, *([("visibility_scoped", {"asset": GOOD, "mechanism": "row_filter", "affects_measure": "unknown"})] if scoped else []))
            text = steward.draft(Ctx(s, w.cfg, w.platform, s.get("cases", case["case_id"])), {**w.verdict(case["case_id"]), "sub_cause": cause, "contributing": []})[0]["draft"]
            assert "Answer given: 0.042." in text and ("0.031" in text) is (not scoped) and ("a policy limits who may see it" in text) is scoped, (cause, text)


@pytest.mark.parametrize("reruns", [True, False])
def test_the_reach_covers_the_month_before_the_case(make_world, reruns):
    """Questions on the same table from 29 days before the case count, from 31 days before they do not."""
    from datetime import timedelta
    from core import util
    w = stores.confirmed(make_world(reruns=reruns, investigate=True))
    s = w.store
    case = s.get("cases", next(f["case_id"] for f in s.select("fixes") if (f["patch"] or {}).get("part") == "source"))
    reach = lambda: steward.draft(Ctx(s, w.cfg, w.platform, case), w.verdict(case["case_id"])) and next(f["value"]["questions"] for f in s.select("findings", {"case_id": case["case_id"], "claim": "blast_radius"}))      # noqa: E731
    opened, like = util.parse_ts(case["opened_at"]), s.get("turns_redacted", case["turn_id"])
    before = reach()
    for days, more in ((31, 0), (29, 1), (12, 2)):
        s.insert("turns_redacted", {**like, "turn_id": f"old{days}", "pattern_key": f"a question of {days} days ago", "time": util.iso(opened - timedelta(days=days)), "domain": case["domain"], "cited_assets": case["assets"]})
        assert reach() == before + more, days


def test_the_period_of_a_patch_is_the_one_the_conversation_asks_for():
    """In a follow-up, the words alone ("and by region?") name no period, or another one. What the person had set before counts."""
    class Route:
        get = staticmethod(lambda name: None)
        def __init__(self, asked, alone):
            self.asked, self.context = type("A", (), {"window": asked}), type("C", (), {"metric": "net_revenue", "window": alone})
    for asked, alone, right in (("last_quarter", "last_month", "last_quarter"), ("last_quarter", None, "last_quarter"), (None, "last_month", "last_month")):
        assert steward.patch_for("wrong_time_window", Route(asked, alone)) == {"part": "window", "to": right, "metric": "net_revenue", "window": right}
    assert steward.patch_for("wrong_time_window", Route(None, None)) is None
