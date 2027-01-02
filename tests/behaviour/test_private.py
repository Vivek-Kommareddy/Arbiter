"""What a text may say about a person, and what a viewer may see about a small group."""
import json
import random

import pytest

from board.schema import TABLES
from core import controls, llm, privacy, util
from core.config import Config
from core.log import set_setting
from core.platform import LostLease
from tests.behaviour.desk import WHO, Board

REDACTED = """
write to ann.lee+x@mail.example.co.uk, please | write to [EMAIL], please
from 10.0.0.1 or 1.2.3.4.5 | from [IP] or 1.2.3.4.5
card 4111 1111 1111 111 and 3782 822463 10005 | card [CARD] and [CARD]
ssn 123-45-6789 and 123 45 6789 | ssn [SSN] and [SSN]
pay GB82 WEST 1234 5698 7654 32 today | pay [IBAN] today
DOB: 3/4/1980 and born on 4 May 1980 | [DOB] and [DOB]
born May 4th, 1980 | [DOB]
MRN 12345 and member id: AB-1234 | [ID] and [ID]
invoice 2024 totals and invoice 20245 | invoice 2024 totals and [ID]
claim 2026-10-02 and member 2026-10-02 | claim 2026-10-02 and [ID]
member 2026-10-01 to 2026-10-31 | member 2026-10-01 to 2026-10-31
orders for account Q3 2026 | orders for account Q3 2026
member FY2026 count | member FY2026 count
call +44 20 7946 0958 or 020 7946 0958 | call [PHONE] or [PHONE]
call 555-1234 or (555) 123-4567 | call [PHONE] or [PHONE]
$555 1234 | $555 1234
at 12 Baker Street NW1 6XE now | at [ADDRESS] now
12 rue de la Paix Paris | [ADDRESS]
P.O. Box 12, Springfield, IL 62704 | [ADDRESS]
in NW1 6XE only | in [POSTCODE] only
patient john smith last month | patient [NAME] last month
patient readmissions last month | patient readmissions last month
patient Okafor last month | patient [NAME] last month
a patient called ann lee | a patient called [NAME]
named okafor mbeki | named [NAME]
a report called after the merger | a report called after the merger
customer network size | customer network size
Show Okafor Mbeki claims | Show [NAME] claims
Okafor, Mbeki claims | [NAME] claims
San Francisco margin | San Francisco margin
total for Blue Shield Smith | total for Blue Shield [NAME]
Medicare Advantage members | Medicare Advantage members
J. Hernandez spent | [NAME] spent
the Abernathy family spent | the [NAME] family spent
the Smith household | the [NAME] household
Lakshmi's claims and Crohn's disease | [NAME]'s claims and Crohn's disease
claims for maria last year | claims for [NAME] last year
may sales and mark up | may sales and mark up
Mark Thompson sales | [NAME] sales
1234567890 rows, 12345678 rows, $1234567890 | [NUMBER] rows, 12345678 rows, $1234567890
4991 1866 5246 | [NUMBER]
123456789.5 and 1,123456789 | 123456789.5 and 1,123456789
Dr. Garcia and provider Jane Okafor | Dr. [NAME] and provider [NAME]
provider Jane Revenue | provider [NAME] Revenue
Maria Revenue | [NAME] Revenue
total Revenue Maria | total Revenue [NAME]
Álvarez García sold | [NAME] sold
Member Services Team grew | Member Services Team grew
SMITH JONES spent | [NAME] spent
"""


@pytest.mark.parametrize("text, want", [line.split(" | ") for line in REDACTED.strip().split("\n")])
def test_what_points_at_a_person_is_removed_and_nothing_else(text, want):
    assert privacy.redact(text) == want and privacy.redact(privacy.redact(text)) == want
    assert privacy.redact(f"First. {text}") == f"First. {want}"


def test_text_around_what_is_removed_stays_in_place():
    lines, rng = [x.split(" | ") for x in REDACTED.strip().split("\n")], random.Random(8)
    for _ in range(200):
        some = rng.sample(lines, 3)
        assert privacy.redact(" ;; ".join(a for a, _ in some)) == " ;; ".join(b for _, b in some)
    assert privacy.redact(None) is None and privacy.redact("") == ""


def test_two_people_are_two_questions_and_one_person_is_one():
    k = privacy.key
    assert k("claims for patient John Smith") != k("claims for patient Jane Doe") and k("claims for patient John Smith") == k("claims for patient John  Smith")
    assert k("status of MRN 123456") == k("status of mrn: 123456") != k("status of MRN 123457") and "smith" not in k("claims for patient John Smith") and "123456" not in k("status of MRN 123456")
    assert k("Maria's claims") == k("claims Maria's") and k(None) == k("") == util.pattern_key("")
    assert privacy._tag("Maria's", "NAME") == privacy._tag("maria", "NAME?") and privacy._tag("record 12a", "REMOVED") != privacy._tag("12a", "REMOVED") and privacy._tag("record 12a", "ID") == privacy._tag("12A", "ID") and privacy._tag("no digits", "ID") != privacy._tag("other", "ID") and len(privacy._tag("x")) == 16


@pytest.mark.parametrize("mode", ["sim", "live"])
def test_without_a_salt_nothing_is_hashed_outside_the_simulation(monkeypatch, mode):
    b = Board()
    cfg = Config({**b.cfg.data, "mode": mode})
    monkeypatch.setattr(Config, "load", classmethod(lambda cls: cfg))
    monkeypatch.setattr(privacy, "_salt", None)
    name = cfg.get("privacy.hash_salt_env")
    monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(Config, "sim", property(lambda self: mode == "sim"))
    if mode == "live":
        for call in (lambda: privacy.hash_person("ann", cfg), lambda: privacy._tag("x")):
            with pytest.raises(RuntimeError, match="salt is not set"):
                call()
        monkeypatch.setenv(name, "a salt")
        assert privacy.hash_person("ann", cfg).startswith("p_") and privacy._tag("x")
    one = privacy.hash_person("Ann@example.invalid ", cfg)
    assert one == privacy.hash_person("ann@example.invalid", cfg) != privacy.hash_person("bob@example.invalid", cfg) and len(one) == 18 and privacy.hash_person("", cfg) is None and privacy.hash_person(None, cfg) is None


@pytest.mark.parametrize("text, found", [("for [NAME] and Okafor", ["Okafor"]), ("Okafor spent", []), ("It fell. Okafor spent", []), ("Revenue in March", []), ("the Medicare plan", []), ("id 12345 and 1234", ["12345"]), ("$12345 or 12345% or 1.12345 or 12,12345", []), (None, []), ("so Okafor, then Mbeki with 99999", ["99999", "Okafor", "Mbeki"])])
def test_what_still_looks_like_a_person(text, found):
    assert privacy.leftovers(text) == found


# ---- the second look ------------------------------------------------------------------------------------------------
class Model:
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def complete(self, prompt, endpoint):
        self.asked.append(prompt)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) or reply is None else json.dumps(reply)


@pytest.fixture()
def looked(monkeypatch):
    b = Board(redaction_model=True, hosted_models=True)
    monkeypatch.setattr(llm, "endpoint_for", lambda cfg, use: "an-endpoint")
    spent = []
    monkeypatch.setattr(controls, "spend", lambda store, x: spent.append(x))
    b.spent = spent
    b.look = lambda texts, *replies, **kw: (privacy.second_pass(texts, b.cfg, b.store, (m := Model(*replies)), **kw), m)
    return b


def test_the_second_look_removes_exactly_what_was_named(looked):
    (out, stats), m = looked.look(["sales of okafor and Okafor Ltd", "plain", "", "[NAME]"], {"1": ["okafor", "okafor ltd"], "2": []})
    assert out == ["sales of [REMOVED] and [REMOVED]", "plain", "", "[NAME]"] and stats == {"checked": 2, "changed": 1, "withheld": 0} and len(m.asked) == 1 and looked.spent == [0.02]
    (out, stats), _ = looked.look(["Medicare Advantage for [NAME]"], {"1": ["Medicare Advantage", "[NAME]"]})
    assert out == ["Medicare Advantage for [NAME]"] and stats["changed"] == 0
    (out, _), _ = looked.look(["Medicare Advantage"], "Here it is: {\"1\": []} done")
    assert out == ["Medicare Advantage"]


@pytest.mark.parametrize("reply", [None, "", "no", "[]", {"1": []}, {"1": [], "2": [], "3": []}, {"1": [], "2": "x"}, {"1": [], "2": None}, ValueError("x")])
def test_a_reply_that_does_not_fit_withholds_every_text_of_it(looked, reply):
    (out, stats), _ = looked.look(["one", "two"], reply)
    assert out == [privacy.WITHHELD] * 2 and stats == {"checked": 0, "changed": 0, "withheld": 2}


@pytest.mark.parametrize("named, kept", [(["xy"], False), (["t"], False), (["tw"], True), ([5], False), (["two", "zz"], False), (["T" * 201], False)])
def test_a_name_that_is_not_in_the_text_withholds_that_text_alone(looked, named, kept):
    text = "two " + "t" * 201
    (out, stats), _ = looked.look(["one", text], {"1": [], "2": named})
    assert out[0] == "one" and (out[1] != privacy.WITHHELD) is kept and stats["withheld"] == (not kept)
    if named == ["tw"]:
        (out, _), _ = looked.look(["t" * 200], {"1": ["t" * 200]})
        assert out == ["[REMOVED]"]


def test_a_long_text_is_read_whole_in_pieces_that_overlap(looked):
    text = "a" * 1795 + " okafor mbeki " + "b" * 1900
    (out, stats), m = looked.look([text], {"1": ["okafor mbeki"]}, {"1": []}, {"1": []}, batch=1)
    assert len(m.asked) == 3 and out == ["a" * 1795 + " [REMOVED] " + "b" * 1900] and stats == {"checked": 1, "changed": 1, "withheld": 0} and len(looked.spent) == 3
    (out, stats), _ = looked.look([text], {"1": []}, "no", {"1": []}, batch=1)
    assert out == [privacy.WITHHELD] and stats["withheld"] == 1, "one piece was not read"
    (out, stats), m = looked.look(["x"] * 21, {str(n + 1): [] for n in range(20)}, {"1": []})
    assert len(m.asked) == 2 and stats["checked"] == 21


def test_the_second_look_fails_closed_when_it_may_not_ask(looked, monkeypatch):
    with pytest.raises(LostLease):
        looked.look(["one"], LostLease("x"))
    off = Board(redaction_model=True, hosted_models=False)
    assert privacy.second_pass(["one", ""], off.cfg, off.store, Model({"1": []})) == ([privacy.WITHHELD, ""], {"checked": 0, "changed": 0, "withheld": 1})
    none = Board()
    assert privacy.second_pass(["one"], none.cfg, none.store, None) == (["one"], {"checked": 0, "changed": 0, "withheld": 0})
    controls.set_stop(looked.store, True, "ann", "wait for me")
    assert looked.look(["one"], {"1": []})[0][0] == [privacy.WITHHELD]
    controls.set_stop(looked.store, False, "ann", "go on then")
    monkeypatch.setattr(llm, "endpoint_for", lambda cfg, use: None)
    assert looked.look(["one"], {"1": []})[0][0] == [privacy.WITHHELD]


# ---- notes ------------------------------------------------------------------------------------------------------------
def test_what_staff_type_is_kept_once_redacted_and_under_an_id():
    b = Board()
    note = privacy.staff_text(b.store, "case_1", WHO, "  ask Okafor Mbeki  ")
    row = b.store.select("staff_notes")[0]
    assert (row["note_id"], row["subject"], row["author"], row["text"], row["erased"]) == (note, "case_1", WHO, "ask [NAME]", False) and privacy.NOTE.fullmatch(note)
    assert privacy.staff_text(b.store, "x", WHO, note) is note and privacy.staff_text(b.store, "x", WHO, "  ") == "" == privacy.staff_text(b.store, "x", WHO, None) and b.store.count("staff_notes") == 1
    assert privacy.same_words(b.store, note, "ask Okafor Mbeki") and privacy.same_words(b.store, str(note), note) and not privacy.same_words(b.store, note, "Call them") and not privacy.same_words(b.store, None, "x") and not privacy.same_words(b.store, "other", note)
    long = privacy.staff_text(b.store, None, WHO, "y" * 5000)
    assert len(b.store.get("staff_notes", long)["text"]) == 4000 and b.store.get("staff_notes", long)["subject"] == "" and privacy.same_words(b.store, long, "y" * 5000)
    b.store.update("staff_notes", {"note_id": str(long)}, {"erased": True})
    b.store.insert("staff_notes", {**row, "note_id": "note_" + "a" * 12, "text": None})
    gone = "note_" + "b" * 12
    value = {"a": [f"see {note}.", (str(long),)], "b": {"c": gone}, "n": 5, "x": None, "e": "note_" + "a" * 12, "plain": "note_x"}
    assert privacy.with_notes(b.store, value) == {"a": ["see ask [NAME].", [privacy.ERASED]], "b": {"c": privacy.NOT_KEPT}, "n": 5, "x": None, "e": "", "plain": "note_x"}
    assert privacy.with_notes(b.store, {"a": 1}) == {"a": 1} and privacy.note_texts(b.store, []) == {}


@pytest.mark.parametrize("text, fine", [("ten chars.", True), ("  ten chars.  ", True), ("nine char", False), ("  nine char  ", False), (None, False), ("note_" + "a" * 12, False), ("note_" + "a" * 12 + " ten chars.", True), (privacy.Kept("note_x"), True)])
def test_a_reason_is_somebody_s_own_words(text, fine):
    if fine:
        assert privacy.reason_given(text) == text.strip()
    else:
        with pytest.raises(ValueError, match="at least 10"):
            privacy.reason_given(text)
    assert privacy.reason_given("abc", 3) == "abc"


def test_whose_question_a_case_took_in():
    b = Board()
    c = b.case(person="p1")
    for _ in range(2):
        privacy.remember_asker(b.store, c["case_id"], c["turn_id"])
    nobody = b.case(person=None)
    privacy.remember_asker(b.store, nobody["case_id"], nobody["turn_id"]), privacy.remember_asker(b.store, c["case_id"], "gone")
    want = {"subject": c["case_id"], "digest": c["turn_id"], "text": privacy.key_tag("revenue")}
    assert privacy.asked_in(b.store, "p1") == [want] == privacy.asked_in(b.store, "p1", c["case_id"]) and privacy.asked_in(b.store, "p1", "other") == [] == privacy.asked_in(b.store, "p2") and b.store.count("staff_notes") == 1 and privacy.key_tag(None) is None


def test_the_question_as_it_was_stored():
    b = Board()
    c = b.case(question="stored")
    asks = privacy.stored_question
    assert asks(b.store, {"turn_id": c["turn_id"], "question": "raw"}) == "stored" and asks(b.store, {"turn_id": "gone", "question": "for Maria"}) == "for [NAME]" and asks(b.store, None) == "" == asks(b.store, {"turn_id": "gone"})
    b.store.update("turns_redacted", {}, {"question": None})
    assert asks(b.store, {"turn_id": c["turn_id"], "question": "raw"}) == ""


# ---- small groups -------------------------------------------------------------------------------------------------------
def test_a_team_is_named_from_five_people_on():
    b = Board()
    for team, people in (("big", 5), ("little", 4), (None, 2)):
        for n in range(people):
            for _ in range(2):
                b.add("turns_redacted", team=team, person_hash=f"{team}{n}")
    safe = lambda t: privacy.safe_team(b.store, t, 5)  # noqa: E731
    assert privacy.team_sizes(b.store) == {"big": 5, "little": 4, "unknown": 2} and [safe(t) for t in ("big", "little", "never seen", "unknown", None, "")] == ["big", "a small team", "a small team", "unknown", None, ""]
    b.add("turns_redacted", team="little", person_hash="new")
    assert safe("little") == "a small team" and b.later(seconds=599) and safe("little") == "a small team" and b.later(seconds=1) and safe("little") == "little"


def crowd(b, domain, people, start=0, every=1):
    """`people` ask about a subject, a minute apart."""
    from datetime import timedelta
    for n in range(people):
        b.add("turns_redacted", domain=domain, person_hash=f"{domain}_{start + n}", time=util.iso(util.now() - timedelta(days=2) + timedelta(minutes=(start + n) * every)), question="q")


def asked(b, domain, minute, cause="ai_wrong", state="learn", person="x0", **kw):
    from datetime import timedelta
    at = util.iso(util.now() - timedelta(days=2) + timedelta(minutes=minute))
    t = b.add("turns_redacted", turn_id=kw.pop("turn_id", b._id("turn")), domain=domain, person_hash=f"{domain}_0", time=at, question="q", pattern_key="k")
    return b.add("cases", **{"case_id": b._id("case"), "turn_id": t["turn_id"], "turn_ids": [t["turn_id"]], "domain": domain, "opened_at": at, "updated_at": util.iso(), "state": state, "cause": cause, "planted": False, "pattern_key": "k", "assets": ["main.a.b"], "related_cases": [], "priority": 2.0, "reach": 3, **kw})


@pytest.mark.parametrize("people, minute, small", [(5, 4, False), (5, 3, True), (4, 100, True), (6, 4, False), (0, 5, True)])
def test_a_verdict_is_shown_once_five_people_had_asked(people, minute, small):
    b = Board()
    crowd(b, "hr", people)
    crowd(b, "other", 7)
    c = asked(b, "hr", minute)
    g = privacy.Gate(b.store, {"roles": []})
    assert g.small(c["case_id"]) is small and set(g.closed_cases()) == ({c["case_id"]} if small else set()) and (g.view() is b.store) is (not small)
    assert privacy.Gate(b.store, None, 1).small(c["case_id"]) is False and privacy.Gate(b.store, {}, 0).floor == 1 and not g.small("case_none")


@pytest.mark.parametrize("roles, how, small", [(["reviewer"], "review", False), (["reviewer"], "audit", False), (["reviewer"], "", True), (["approver"], "review", True), (["approver"], "audit", True), (["approver"], "waiting", False), (["admin"], "waiting", False), (["reviewer"], "waiting", True), (["approver"], "drafted", True), ([], "waiting", True)])
def test_who_works_a_small_case_sees_it(roles, how, small):
    b = Board()
    crowd(b, "hr", 2)
    c = asked(b, "hr", 50, state="review" if how == "review" else "learn")
    if how == "audit":
        set_setting(b.store, "audit.queue", [c["case_id"]], "x")
    b.fix(c, state={"waiting": "awaiting_approval"}.get(how, "drafted"))
    assert privacy.Gate(b.store, {"roles": roles}).small(c["case_id"]) is small
    if how == "waiting":
        for state in ("approved", "failed", "check_at_target", "handed_off"):
            b.store.update("fixes", {}, {"state": state})
            assert privacy.Gate(b.store, {"roles": ["approver"]}).small(c["case_id"]) is (state == "handed_off")


def test_arbiter_s_own_checks_are_about_nobody():
    b = Board()
    crowd(b, "hr", 2)
    for turn, small in (("sentinel_1", False), ("planted_1", False), ("t_sentinel_", True)):
        assert privacy.Gate(b.store, {}).small(asked(b, "hr", 50, turn_id=turn)["case_id"]) is small


def test_a_case_whose_question_is_gone_keeps_its_subject():
    b = Board()
    crowd(b, "hr", 5), crowd(b, "few", 2)
    c, late, none = asked(b, "hr", 3), asked(b, "hr", 50), asked(b, None, 50)
    b.store.delete("turns_redacted", {"turn_id": ("in", [x["turn_id"] for x in (c, late, none)])})
    g = privacy.Gate(b.store, {})
    assert [g.small(x["case_id"]) for x in (c, late, none)] == [True, False, True] and set(g.closed_cases()) == {c["case_id"], none["case_id"]}


@pytest.mark.parametrize("remembered", [True, False])
def test_retention_changes_nothing_of_what_is_shown(remembered, monkeypatch):
    """The moment the fifth person asked was worked out from the questions that are left, so each night it moved on and older
    verdicts went dark, in subjects thirty people ask about."""
    from datetime import timedelta
    from core import erasure
    from intake import pipeline
    b = Board()
    day = lambda n: util.iso(util.now() - timedelta(days=n))  # noqa: E731
    for n in range(30):
        b.add("turns_redacted", domain="hr", person_hash=f"p_{n}", time=day(200 - n), question="q")
        b.add("turns_redacted", domain="hr", person_hash=f"p_{n}", time=day(n), question="q")
    cases = [b.add("cases", case_id=f"case_{n}", domain="hr", opened_at=day(200 - n), state="learn", cause="ai_wrong", turn_id="x", turn_ids=[], planted=False) for n in range(0, 200, 3)]
    shown = lambda: {c["case_id"] for c in cases} - set(privacy.Gate(b.store, {"roles": ["governance"]}).closed_cases())  # noqa: E731
    before = shown()
    assert len(before) == len(cases) - 2
    if not remembered:
        monkeypatch.setattr(privacy, "remember_first", lambda *_: 0)
    pipeline.retention(b.store, b.cfg)
    b.store._reached_floor = None
    assert (shown() == before) is remembered and b.store.count("turns_redacted") == 30
    if remembered:
        assert privacy.remember_first(b.store) == 0 and b.store.count("staff_notes") == privacy.FIRSTS_KEPT, "who came later is not kept"
        for n in range(3):
            erasure.erase(b.store, b.cfg, f"p_{n}", "admin")
        assert before - shown() == {"case_6"} and b.store.count("staff_notes") == privacy.FIRSTS_KEPT - 3, "the eighth person is the fifth now, a day after that case"


def test_a_floor_above_twenty_survives_retention_too():
    """Twenty first askers were remembered whatever the floor was: at a floor of 25 every verdict went dark with the first clean-up."""
    from datetime import timedelta
    from intake import pipeline
    b = Board()
    b.cfg = type(b.cfg)({**b.cfg.data, "privacy": {**b.cfg.data["privacy"], "min_group_size": 25}})
    b.add("cases", case_id="case_1", domain="hr", opened_at=util.iso(util.now() - timedelta(days=100)), state="learn", cause="ai_wrong", turn_id="x", turn_ids=[], planted=False)
    for n in range(40):
        b.add("turns_redacted", domain="hr", person_hash=f"p_{n}", time=util.iso(util.now() - timedelta(days=200 - n)), question="q")
    small = lambda: privacy.Gate(b.store, {"roles": []}, 25).small("case_1")  # noqa: E731
    assert not small()
    pipeline.retention(b.store, b.cfg)
    b.store._reached_floor = None
    assert b.store.count("turns_redacted") == 0 and not small()


def test_an_earlier_question_moves_the_moment_back_and_never_on():
    b = Board()
    crowd(b, "hr", 5, start=10), crowd(b, None, 5)
    assert privacy.remember_first(b.store) == 10
    was = privacy.Gate(b.store, {})._reached()[0]
    b.store.delete("turns_redacted", {"domain": "hr"})
    crowd(b, "hr", 5, start=10, every=3)
    assert privacy.remember_first(b.store) == 0 and privacy.Gate(b.store, {})._reached()[0] == was
    crowd(b, "hr", 1, start=0)
    assert privacy.remember_first(b.store) == 1 and privacy.Gate(b.store, {})._reached()[0]["hr"] < was["hr"]


@pytest.mark.parametrize("many", [1000, 20000])
def test_a_page_costs_the_same_however_many_old_cases_there_are(many):
    """One statement was sent for each two hundred cases older than the day the newest subject reached five people."""
    from datetime import timedelta
    b = Board()
    b.store.max_params, b.store.max_in = 240, 200
    crowd(b, "hr", 6), crowd(b, "few", 3)
    b.store.insert("cases", [{"case_id": f"case_old{n}", "domain": "hr", "opened_at": util.iso(util.now() - timedelta(hours=1)), "state": "learn", "cause": "ai_wrong", "turn_id": f"t{n}", "turn_ids": [], "planted": False} for n in range(many)])
    small = asked(b, "few", 50)
    for n in range(5):          # a new subject reaches five people today: its moment is later than every old case
        b.add("turns_redacted", domain="new", person_hash=f"n{n}")
    b.store._reached_floor, before = None, b.store.statements
    g = privacy.Gate(b.store, {"roles": ["reviewer", "admin"]})
    view = g.view()
    assert set(g.closed_cases()) == {small["case_id"]} and view.count("cases", {"cause": "ai_wrong"}) == many and {r["cause"]: r["n"] for r in view.group("cases", ["cause"])} == {"ai_wrong": many, None: 1}
    assert b.store.statements - before <= 22


def test_the_count_behind_it_is_kept_ten_minutes_and_dropped_when_questions_come_in():
    b = Board()
    crowd(b, "hr", 4)
    c = asked(b, "hr", 50)
    assert privacy.Gate(b.store, {}).small(c["case_id"]) and privacy.Gate(b.store, {}, 4)._reached()[2] == []
    b.store.update("turns_redacted", {"turn_id": c["turn_id"]}, {"person_hash": "hr_new"})
    assert privacy.Gate(b.store, {}, 4)._reached()[2] == [] and privacy.Gate(b.store, {})._reached()[2] == []
    b.store.update("turns_redacted", {"turn_id": c["turn_id"]}, {"person_hash": "hr_0"})
    assert privacy.Gate(b.store, {})._reached()[2] == []
    b.later(seconds=599)
    assert privacy.Gate(b.store, {})._reached()[2] == []
    b.later(seconds=1)
    assert privacy.Gate(b.store, {})._reached()[2] == ["hr"]
    crowd(b, "hr", 1, start=9)
    assert privacy.Gate(b.store, {})._reached()[2] == []


# ---- a store in which some cases were never settled ----------------------------------------------------------------------
def world(rng):
    """Cases of a subject few asked about and of one many did, with rows about them in every table that names a case."""
    b = Board()
    crowd(b, "many", 6), crowd(b, "few", 3)
    cases = [asked(b, rng.choice(["many", "few"]), 50 + n, rng.choice(["ai_wrong", "data_wrong", "belief_wrong"]), rng.choice(["open", "review", "act", "learn", "close"]), owner=rng.choice("ab"), priority=float(rng.randrange(5)),
                   reach=rng.randrange(4), note=rng.choice(["x", None]), closed_at=util.iso()) for n in range(14)]
    fixes = [b.fix(rng.choice(cases), state=rng.choice(["watching", "rejected"]), fix_id=f"fix_{n}", created_at=f"2026-10-{10 + n}T00:00:00.000Z") for n in range(20)]
    for n in range(40):
        c, f = rng.choice(cases), rng.choice(fixes)
        b.add("activity_log", activity_id=f"a{n:02}", actor=rng.choice(["x", "y"]), action=rng.choice(["case.opened", "case.state", "fix.proved", "restricted.viewed"]), subject=rng.choice([c["case_id"], f["fix_id"], "nothing"]), detail=rng.choice([{}, {"fix": f["fix_id"]}, {"n": [c["case_id"]]}]), cost=float(n), time=f"2026-10-{1 + n % 20:02}T00:00:{n:02}.000Z")
        b.add("alerts", alert_id=f"l{n:02}", kind=rng.choice("pq"), subject=rng.choice([c["case_id"], f["fix_id"], "nothing"]), message="m", seen=False)
        b.verdict(c, verdict_id=f"v{n:02}", confidence=n / 40)
    for n in range(8):
        named = [c["case_id"] for c in rng.sample(cases, rng.randrange(0, 4))]
        b.add("precedents", precedent_id=f"p{n}", cases=named, case_count=len(named), binding=rng.random() < 0.3, state="active", domain=rng.choice(["many", "few", None]), verdict=rng.choice(["ai_wrong", "data_wrong"]), sub_cause=rng.choice(["wrong_join", ""]), pattern_key=f"k{n}")
    return b, [c for c in cases if c["domain"] == "few"]


def unsettled(b, small):
    """The same world, written again as if the small cases had never been settled."""
    other, gone = Board(), {c["case_id"] for c in small}
    gone |= {f["fix_id"] for f in b.store.select("fixes") if f["case_id"] in gone}
    about = lambda r, t: any(x in gone for x in [str(r[privacy.ABOUT[t]])] + ([w for w in json.dumps(r["detail"]).replace('"', " ").split()] if t == "activity_log" else []))  # noqa: E731
    for t in ("turns_redacted", "cases", "fixes", "activity_log", "alerts", "verdicts", "precedents"):
        for r in b.store.select(t):
            if t == "cases" and r["case_id"] in gone:
                r = {**r, **{k: None for k in privacy.UNSAID}, "updated_at": r["opened_at"], "state": r["state"] if r["state"] in ("open", "enrich", "investigate", "review") else "settled"}
            elif t == "precedents":
                left = [c for c in r["cases"] if c not in gone]
                if left != r["cases"]:
                    if not left and not r["binding"]:
                        continue
                    r = {**r, "cases": left, "case_count": len(left)}
            elif t in privacy.ABOUT and about(r, t) and r.get("action") not in privacy.KEPT_ENTRIES:
                continue
            other.store.insert(t, r)
    return other.store


@pytest.mark.parametrize("seed", range(6))
def test_reading_through_the_gate_is_reading_a_store_without_it(seed):
    rng = random.Random(seed)
    b, small = world(rng)
    view, plain = privacy.Gate(b.store, {"roles": []}).view(), unsettled(b, small)
    conditions = {"cases": [{"state": "settled"}, {"state": "learn"}, {"cause": "ai_wrong"}, {"owner": "a"}, {"priority": (">=", 2)}, {"domain": "few"}], "fixes": [{"state": "watching"}], "verdicts": [{"confidence": ("<", 0.5)}, {"superseded": False}],
                  "activity_log": [{"action": "case.state"}, {"actor": "x"}], "alerts": [{"kind": "p"}], "precedents": [{"verdict": "ai_wrong"}], "turns_redacted": [{"domain": "few"}]}
    groups = {"cases": ["owner", "state"], "activity_log": ["action", "day"], "alerts": ["kind"], "verdicts": ["case_id"], "fixes": ["state"], "precedents": ["domain"], "turns_redacted": ["domain"]}
    figure = {"cases": "reach", "verdicts": "confidence", "activity_log": "cost", "fixes": "created_at", "alerts": "subject", "precedents": "pattern_key", "turns_redacted": "time"}
    for t, some in conditions.items():
        key = TABLES[t]["key"]
        for where in [None, *([{}] if t != "cases" else []), *[w for w in some if w != {"state": "settled"}]]:
            for order, limit, offset in ((f"{key} asc", None, None), (f"{key} desc", 3, None), (f"{key} asc", 4, 2), (f"{key} asc", 1, None), (f"{key} desc", 200, 1)):
                got = view.select(t, where, order=order, limit=limit, offset=offset)
                assert got == plain.select(t, where, order=order, limit=limit, offset=offset), (t, where, order, limit, offset)
            columns = [key, "created_at"] if "created_at" in TABLES[t]["columns"] else [key]
            assert view.select(t, where, columns=columns, order=f"{key} asc") == plain.select(t, where, columns=columns, order=f"{key} asc") and view.count(t, where) == plain.count(t, where)
            f, fns = figure[t], ("min", "max", "distinct")
            sort = lambda rows: sorted(rows, key=lambda r: json.dumps(r, sort_keys=True))  # noqa: E731
            assert sort(view.group(t, groups[t], {f"{fn}_it": (fn, f) for fn in fns}, where)) == sort(plain.group(t, groups[t], {f"{fn}_it": (fn, f) for fn in fns}, where)), (t, where)
            assert sort(view.group(t, groups[t][:1], None, where)) == sort(plain.group(t, groups[t][:1], None, where))
            if t in ("cases", "verdicts", "activity_log"):
                assert view.total(t, f, where) == pytest.approx(plain.total(t, f, where))
        for r in b.store.select(t):
            assert view.get(t, r[key]) == plain.get(t, r[key]), (t, r)
        assert view.get(t, "none") is None
    assert view.select("turns_redacted") == b.store.select("turns_redacted") and view.path == b.store.path


def test_one_table_can_be_read_without_the_small_cases_at_all():
    b, small = world(random.Random(2))
    g, gone = privacy.Gate(b.store, {"roles": []}), {c["case_id"] for c in small}
    without = g.without("cases")
    assert {c["case_id"] for c in without.select("cases")} == {c["case_id"] for c in b.store.select("cases")} - gone and without.get("cases", small[0]["case_id"]) is None and without.count("fixes") == b.store.count("fixes")
    assert privacy.Gate(b.store, {"roles": []}, 1).without("cases") is b.store
    assert set(g.closed_cases({"state": "learn"})) == {c["case_id"] for c in small if c["state"] == "learn"}


def test_patterns_are_counted_again_without_the_small_cases():
    for seed in range(4):
        b, small = world(random.Random(seed))
        g, plain = privacy.Gate(b.store, {"roles": []}), unsettled(b, small)
        want: dict = {}
        for p in plain.select("precedents", {"state": "active"}):
            full = b.store.get("precedents", p["precedent_id"])["cases"]
            if full and not p["cases"] or p["binding"]:          # a ruling is no settled case: the cases about it have a precedent of their own
                continue
            e = want.setdefault((p["domain"] or "unknown", p["verdict"], p["sub_cause"] or None), [set(), 0])
            e[0].add(p["pattern_key"])
            e[1] += len(p["cases"]) or 1
        got = g.patterns(["stored"])
        assert {(x["domain"], x["verdict"], x["sub_cause"]): [set(x["signatures"]), x["cases"]] for x in got} == want and [(-x["cases"], x["domain"], x["verdict"]) for x in got] == sorted((-x["cases"], x["domain"], x["verdict"]) for x in got) and all(x["signatures"] == sorted(x["signatures"]) for x in got)
        assert privacy.Gate(b.store, {}, 1).patterns(["stored"]) == ["stored"]


# ---- one answer -----------------------------------------------------------------------------------------------------------
@pytest.fixture()
def seen():
    b = Board()
    crowd(b, "many", 6), crowd(b, "few", 3)
    b.small, b.big, b.belief = asked(b, "few", 50), asked(b, "many", 50), asked(b, "many", 51, "belief_wrong")
    b.fixed = b.fix(b.small, fix_id="fix_s")
    b.fix(b.big, fix_id="fix_b")
    b.apply = lambda answer, roles=(), **kw: privacy.Gate(b.store, {"roles": list(roles)}).apply(answer, **kw)
    return b


def test_beside_a_case_nobody_reads_who_asked_and_when(seen):
    row = lambda c: {"case_id": c["case_id"], "team": "t", "channel": "c", "conversation_id": "v", "person_hash": "p", "answered_at": "2026-10-31T09:50:00.000Z", "verdict": "ai_wrong", "x": 1}  # noqa: E731
    assert seen.apply(row(seen.big)) == {**row(seen.big), "team": None, "channel": None, "conversation_id": None, "person_hash": None, "answered_at": "2026-10-31"}
    assert seen.apply(row(seen.belief))["answered_at"] is None and seen.apply({"rows": [row(seen.belief)]})["rows"][0]["team"] is None
    seen.store.update("cases", {}, {"state": "review"})
    assert seen.apply(row(seen.small), ["reviewer"]) == row(seen.small) and seen.apply({"team": "t", "x": 1}) == {"team": "t", "x": 1}
    turn = {"case_id": seen.big["case_id"], "turn_id": "t", "question": "q", "time": "2026-10-31T09:50:00.000Z"}
    assert seen.apply(turn)["time"] == "2026-10-31" and seen.apply({k: v for k, v in turn.items() if k != "question"})["time"] == turn["time"] and seen.apply({**turn, "time": None})["time"] is None


def test_beside_a_small_case_only_what_is_listed_is_let_through(seen):
    cid = seen.small["case_id"]
    got = seen.apply({"case_id": cid, "state": "learn", "opened_at": "x", "cause": "ai_wrong", "priority": 3, "notes": ["n"], "more": {"a": 1}, "flag": True, "domain": "few", "question": "q", "sub": "ai wrong", "answered_at": "2026-10-31T09"})
    assert got == {"case_id": cid, "state": "settled", "opened_at": "x", "cause": None, "priority": None, "notes": [], "more": {}, "flag": None, "domain": "few", "question": "q", "sub": "withheld", "answered_at": None, "withheld": "small_group"}
    assert seen.apply({"case_id": cid, "state": "review"})["state"] == "review" and seen.apply({"case_id": cid, "state": "watching"})["state"] is None and "sub" not in seen.apply({"case_id": cid})
    got = seen.apply({"case": {"case_id": cid, "cause": "x"}, "verdict": {"verdict": "x"}, "turns": [{"turn_id": "t", "question": "q", "answer": "a", "verdict": "x", "text": "y"}]})
    assert got["case"] == {"case_id": cid, "cause": None, "withheld": "small_group"} and got["verdict"] == {} and got["turns"] == [{"turn_id": "t", "question": "q", "answer": "a", "verdict": None, "text": None, "withheld": "small_group"}] and got["withheld"] == "small_group"
    assert seen.apply({cid: {"cause": "x", "domain": "few"}, seen.big["case_id"]: {"cause": "x"}}) == {cid: {"cause": None, "domain": "few", "withheld": "small_group"}, seen.big["case_id"]: {"cause": "x"}}


def test_rows_that_are_there_because_of_a_verdict_are_left_out(seen):
    cid, big = seen.small["case_id"], seen.big["case_id"]
    keep = [{"case_id": big, "fix_id": "fix_b"}, {"case_id": cid, "domain": "few"}, {"action": "case.opened", "actor": "a", "subject": cid}, {"fix_id": None, "case_id": cid}, {"id": big}, "text", 5]
    drop = [{"case_id": cid, k: "x"} for k in privacy.RECORDS] + [{"id": "fix_s", "x": 1}, {"fix_id": "fix_s"}, {"action": "case.state", "actor": "a", "subject": cid}, {"action": "fix.proved", "actor": "a", "subject": "fix_s"}]
    rows = keep + drop
    random.Random(1).shuffle(rows)
    got = seen.apply({"rows": rows})["rows"]
    assert len(got) == len(keep) and not any(isinstance(r, dict) and any(r.get(k) for k in privacy.RECORDS) and r["case_id"] == cid for r in got)
    assert seen.apply([{"to": f"/cases/{cid}", "title": "x"}]) == [{"to": f"/cases/{cid}", "title": None, "withheld": "small_group"}]


def test_which_log_entries_are_hidden(seen):
    g, cid, big = privacy.Gate(seen.store, {}), seen.small["case_id"], seen.big["case_id"]
    for entry, hidden in (({"action": "case.state", "subject": cid}, True), ({"action": "case.opened", "subject": cid}, False), ({"action": "case.state", "subject": big}, False), ({"action": "x", "subject": None, "detail": {"a": ["fix_s"]}}, True), ({"action": "x", "detail": {"a": "fix_b"}}, False), ({"action": "x", "subject": "s", "detail": None}, False), ({"action": "x", "subject": "case_" + "9" * 80}, False)):
        assert g.hides(entry) is hidden, entry


def test_the_answer_carries_notes_for_the_screen_and_not_for_a_file(seen):
    note = privacy.staff_text(seen.store, "s", WHO, "typed words")
    assert seen.apply({"n": str(note)}) == {"n": "typed words"} and seen.apply({"n": str(note)}, notes=False) == {"n": note}
    entry = {"action": "librarian.run", "detail": {"patterns": 4, "n": 1}}
    assert seen.apply([entry]) == [{"action": "librarian.run", "detail": {}}] and seen.apply([{**entry, "action": "x"}]) == [{**entry, "action": "x"}]


@pytest.mark.parametrize("cohort, whole", [(None, True), (5, True), (4, False), (0, False)])
def test_one_row_and_how_many_people_it_could_be_about(cohort, whole):
    row = {"team": "t", "channel": "c", "conversation_id": "v", "person_hash": "p", "answered_at": "x", "n": 1}
    assert privacy.project(row, None, cohort) == (row if whole else {**dict.fromkeys(row), "n": 1}) and privacy.project(row, None, 2, 2) == row
