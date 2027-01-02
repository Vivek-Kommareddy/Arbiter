"""What the watch says about a shipped fix, against worlds where the truth is known (criterion 10)."""
import pytest

from core import approvals, effect, fixes, util
from tests.decision.worlds import Shop, at_most, note, size


def _play(cfg, mp, n, seed, **kw):
    return [Shop(seed + i, **kw).watch(cfg, mp) for i in range(n)]


def test_a_useless_fix_is_rarely_called_helped(cfg, monkeypatch):
    out = _play(cfg, monkeypatch, size(120, 10_000), 1_000_000, effect_of_fix=lambda p: p)
    at_most("watch: useless fix called helped", sum(o["helped"] is True for o in out), len(out), 0.05)
    at_most("watch: useless fix called harmful", sum(o["verdict"] == "harmed" for o in out), len(out), 0.05)
    note("watch: useless fix sent back as no use", sum(o["helped"] is False and o["verdict"] != "harmed" for o in out), len(out))


def test_a_harmful_fix_is_almost_never_called_helped(cfg, monkeypatch):
    out = _play(cfg, monkeypatch, size(120, 10_000), 2_000_000, effect_of_fix=lambda p: p + 0.5 * (1 - p))
    at_most("watch: harmful fix called helped", sum(o["helped"] is True for o in out), len(out), 0.01)
    note("watch: harmful fix sent back", sum(o["helped"] is False for o in out), len(out))


@pytest.mark.parametrize("same_case", [False, True])
def test_the_work_of_another_fix_is_not_credited_to_a_useless_one(cfg, monkeypatch, same_case):
    """This fix does nothing. Another one to the same questions, shipped up to nine days away, takes most failures off."""
    n, out = size(60, 2_000), []
    for i in range(n):
        out.append(Shop(6_000_000 + i, lambda p: 0.15 * p, volume=8, react=0.4, failing=0.7, other_fix=[-9, -5, -2, 0, 2, 5, 9][i % 7], same_case=same_case).watch(cfg, monkeypatch))
    at_most(f"watch: useless fix called helped while another fix to the same questions works, {'same' if same_case else 'another'} case", sum(o["helped"] is True for o in out), n, 0.05)
    assert all(o["other_fixes"] == 1 for o in out) and any("another fix" in o["note"] for o in out)
    alone = Shop(6_000_000, lambda p: 0.15 * p, volume=8, react=0.4, failing=0.7, other_fix=-40).watch(cfg, monkeypatch)
    assert alone["other_fixes"] == 0            # long before the time looked at: both sides contain it


@pytest.mark.parametrize("same_case", [False, True])
def test_one_change_that_is_sent_twice_is_judged_as_one(cfg, monkeypatch, same_case):
    """After sixty days no fix had ever been shown to help: each send of a change hid what the others did."""
    play = lambda n, seed, effect: [Shop(seed + i, effect, volume=8, react=0.4, failing=0.7, other_fix=[-9, -5, -2, 0, 2, 5, 9][i % 7], same_case=same_case, same_change=True).watch(cfg, monkeypatch) for i in range(n)]      # noqa: E731
    good = play(size(28, 1_000), 8_500_000, lambda p: 0.15 * p)
    note("watch: power, a good change that was sent twice", sum(o["helped"] is True for o in good), len(good))
    assert sum(o["helped"] is True for o in good) / len(good) >= 0.75 and all(o["sent_together"] == 2 and o["other_fixes"] == 0 for o in good)
    useless = play(size(56, 2_000), 8_700_000, lambda p: p)
    at_most("watch: useless change sent twice called helped", sum(o["helped"] is True for o in useless), len(useless), 0.05)


def test_the_same_change_for_several_questions_is_judged_over_all_of_them(store, cfg):
    """Ten questions with four people each tell nothing one by one. A change that was taken back is not counted with them."""
    keys = [f"k{i}" for i in range(10)]
    for i, k in enumerate(keys):
        _case(store, k, k)
        store.update("fixes", {"fix_id": "fix-" + k}, {"title": "Name the source: revenue"})
        store.insert("findings", {"finding_id": "f" + k, "case_id": k, "agent": "hunter", "claim": "failure_region", "value": {"failing_keys": [keys[(i + 1) % 10]]}, "confidence": 0.9})
        _answers(store, k, 20, 4, 4), _answers(store, k, 5, 0, 4)
    _answers(store, "other", 20, 30, 100), _answers(store, "other", 5, 30, 100)
    out = fixes.watch(store, cfg, None)
    assert len(out) == 10 and all(o["helped"] is True and (o["turns_before"], o["turns_after"], o["sent_together"]) == (40, 40, 10) for o in out)


def test_a_fix_that_ends_rare_failures_is_not_sent_back(cfg, monkeypatch):
    """A question that fails in 2% to 9% of answers cannot gain ten points. Every failure goes, and nothing else moves."""
    n = size(40, 1_500)
    out = [Shop(7_000_000 + i, lambda p: 0.0, volume=[10, 20][i % 2], react=0.5, failing=[0.02, 0.04, 0.06, 0.09][i % 4], others=0.2).watch(cfg, monkeypatch) for i in range(n)]
    at_most("watch: a fix that ends rare failures is sent back", sum(o["helped"] is False for o in out), n, 0.05)
    note("watch: power, failures 2% to 9% that all end, 140 or 280 reactions a fortnight", sum(o["helped"] is True for o in out), n)


@pytest.mark.parametrize("each", [1, 4])
def test_one_person_who_reacts_often_counts_once(cfg, monkeypatch, each):
    """A dozen people for each question make up their mind once and say so again and again. The fix does nothing."""
    n = size(60, 2_000)
    out = [Shop(8_000_000 + 10_000 * each + i, lambda p: p, volume=8, crowd=(12, each)).watch(cfg, monkeypatch) for i in range(n)]
    at_most(f"watch: useless fix called helped, 12 people a question who react {each} times alike", sum(o["helped"] is True for o in out), n, 0.05)
    assert max(o["turns_after"] for o in out) <= 24          # two questions with twelve people each


def test_silence_after_a_fix_is_always_inconclusive(cfg, monkeypatch):
    out = _play(cfg, monkeypatch, size(60, 2_000), 3_000_000, effect_of_fix=lambda p: 0.02, silent_after=True)
    assert all(o["helped"] is None and o["verdict"] == "inconclusive" and o["turns_after"] == 0 and o["look"] == fixes.WATCH_LOOKS for o in out)


def test_without_a_comparison_group_nothing_is_claimed(cfg, monkeypatch):
    out = _play(cfg, monkeypatch, 10, 4_000_000, effect_of_fix=lambda p: 0.02, control=False)
    assert all(o["helped"] is None and o["compared_with"] is None for o in out)


def test_people_who_only_complain_do_not_make_a_fix_useless(monkeypatch, cfg):
    """300 complaints and no approval on both sides: the share that failed cannot show what the fix did."""
    monkeypatch.setattr(fixes, "_counts", lambda store, turns, sent: next(sides))
    monkeypatch.setattr(fixes, "_region", lambda store, case: {"own"})
    sides = iter([((300, 300), (300, 300), 0), ((300, 900), (300, 900), 0)] * 2)
    nothing = type("Empty", (), {"select": lambda *a, **k: []})()
    fix, case = {"handed_off_at": util.ago(days=14)}, {"case_id": "c", "turn_id": "t", "turn_ids": ["t"], "pattern_key": "own", "domain": "claims"}
    out = fixes._measure(nothing, cfg, fix, case, [], look=2)
    assert effect.fix_effect((300, 300), (300, 300), (300, 900), (300, 900))["no_use"] and out["helped"] is None and "only complained" in out["note"]


@pytest.mark.parametrize("volume,react,least", [(1, 0.3, 0.0), (3, 0.3, 0.4), (8, 0.5, 0.9)])
def test_a_good_fix_is_found_when_enough_people_react(cfg, monkeypatch, volume, react, least):
    out = _play(cfg, monkeypatch, size(25, 1_000), 5_000_000, effect_of_fix=lambda p: 0.15 * p, volume=volume, react=react, failing=0.7)
    found = sum(o["helped"] is True for o in out)
    note(f"watch: power, failures 70% to 10%, {volume * 2} answers a day, {react:.0%} react", found, len(out))
    assert found / len(out) >= least and not any(o["helped"] is False for o in out)


# ---- which answers are compared -------------------------------------------------------------------------
def _answers(store, key, days_ago, fails, n, domain="claims"):
    """`n` reactions by different people to one question on one day, the first `fails` of them complaints."""
    rows = [{"turn_id": f"{key}{days_ago}-{i}", "time": util.ago(days=days_ago, minutes=i % 600), "pattern_key": key, "domain": domain, "status": "ok", "cited_assets": []} for i in range(n)]
    store.insert("turns_redacted", rows)
    store.insert("scores", [{"turn_id": r["turn_id"], "satisfaction": 0.5, "basis": ["thumb_down" if i < fails else "thumb_up"]} for i, r in enumerate(rows)])


def _case(store, cid, key, days_ago=14, fix="ontology_page", state="watching", mode="manual"):
    store.insert("cases", {"case_id": cid, "turn_id": f"opened-{cid}", "turn_ids": [f"opened-{cid}"], "pattern_key": key, "domain": "claims", "state": "learn", "reopened": 0, "planted": False})
    store.insert("fixes", {"fix_id": "fix-" + cid, "case_id": cid, "type": fix, "state": state, "mode": mode, "handed_off_at": util.ago(days=days_ago), "watch_until": util.ago(hours=1)})


def test_what_happened_before_the_case_was_opened_again_is_not_the_before_of_this_fix(store, cfg):
    """An earlier fix failed and took the failures from 90% to 30% on the way. This one changes nothing."""
    _case(store, "c", "own")
    store.insert("activity_log", {"activity_id": "a", "time": util.ago(days=20), "actor": "watcher", "action": "case.reopened", "subject": "c", "detail": {}, "cost": 0.0})
    for days, fails in ((25, 90), (17, 30), (5, 30)):
        _answers(store, "own", days, fails, 100)
        _answers(store, "other", days, 30, 100)
    out = fixes.watch(store, cfg, None)[0]
    assert (out["turns_before"], out["before"], out["after"], out["control_before"], out["verdict"]) == (100, 0.3, 0.3, 0.3, "inconclusive")


def test_a_question_that_another_fix_changed_is_no_comparison(store, cfg):
    _case(store, "c", "own")
    _case(store, "d", "fixed-too", days_ago=10, state="confirmed")
    _case(store, "e", "told-the-engineers", days_ago=9, fix="data_incident", state="handed_off")
    for days, late in ((20, False), (5, True)):
        _answers(store, "own", days, 8 if late else 80, 100)
        _answers(store, "other", days, 30, 100)
        for key in ("fixed-too", "told-the-engineers"):
            _answers(store, key, days, 5 if late else 200, 200)         # were they counted, everything would seem to have got better by itself
    out = fixes.watch(store, cfg, None)[0]
    assert (out["control_before"], out["control_after"], out["compared_with"], out["helped"]) == (0.3, 0.3, "subject area", True)


def test_a_fix_that_was_rolled_back_in_between_cuts_the_time_as_well(store, cfg):
    """The other fix was in force long before this one, and its end is what made the questions fail."""
    _case(store, "c", "own")
    _case(store, "d", "own", days_ago=60, state="reverted")
    store.insert("activity_log", {"activity_id": "a", "time": util.ago(days=7), "actor": "admin", "action": "fix.rolled_back", "subject": "fix-d", "detail": {}, "cost": 0.0})
    for days, fails in ((20, 20), (10, 20), (3, 90)):
        _answers(store, "own", days, fails, 100)
        _answers(store, "other", days, 30, 100)
    out = fixes.watch(store, cfg, None)[0]
    assert (out["before"], out["after"], out["turns_after"], out["other_fixes"], out["final"]) == (0.2, 0.2, 100, 1, True) and out["verdict"] != "harmed"


def test_the_last_word_of_a_person_counts():
    said = [("a", True), ("a", None), ("b", True), ("a", False), ("b", True), ("c", None)]
    assert effect.last_word(said) == [False, True]


def test_a_fix_sent_by_auto_mode_that_did_harm_ends_auto_mode_for_its_type(store, cfg):
    from core.config import effective
    from core.log import set_setting
    _case(store, "c", "own", mode="auto")
    set_setting(store, "approval", {"types": {"ontology_page": {"mode": "auto", "undoable": True}}}, "test")
    for days, late in ((20, False), (5, True)):
        _answers(store, "own", days, 90 if late else 10, 100)
        _answers(store, "other", days, 30, 100)
    assert fixes.watch(store, cfg, None)[0]["verdict"] == "harmed"
    assert approvals.type_policy(effective(cfg, store), "ontology_page")["mode"] == "manual" and store.select("alerts", {"kind": "auto_suspended"})
