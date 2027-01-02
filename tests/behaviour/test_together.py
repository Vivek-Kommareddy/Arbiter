"""Which complaints share a case because they ask the same thing in other words, and which never do. Invented questions."""
import math

import pytest

from board import cases
from board.schema import TABLES
from core import util
from core.config import Config
from core.log import set_setting, setting
from intake import cluster
from tests.behaviour.desk import Board

DOMAINS = ["sales", "finance", "crm", "ops"]


def board(on=True):
    b = Board(clustering=on)
    # two hundred questions: filler in every domain, `net` and `revenue` in finance only
    cluster.learn_words(b.store, [(f"overall figure report item{i}", DOMAINS[i % 4]) for i in range(160)] + [(f"net revenue thing{i}", "finance") for i in range(40)])
    return b


def ask(b, tid, question, domain="sales", **kw):
    row = {"turn_id": tid, "pattern_key": util.pattern_key(question), "question": question, "time": util.iso(), "cited_assets": [f"main.{domain}.orders"], **kw}
    b.store.insert_absent("turns_redacted", [{**{c: None for c in TABLES["turns_redacted"]["columns"]}, **{k: v for k, v in row.items() if k in TABLES["turns_redacted"]["columns"]}}])
    return cases.open_case(b.store, row, "thumb_down", cfg=b.cfg, **{k: v for k, v in kw.items() if k == "planted"})


FIRST = "shipments delayed in hamburg last month"


@pytest.mark.parametrize("second, how", {
    "report shipments delayed in hamburg last month": "joined", "last month shipments delayed in hamburg": "joined", "figure of overall shipments delayed in hamburg last month": "joined",
    "shipments delayed in hamburg last quarter": "opened", "shipments delayed in hamburg last month 2026": "opened", "shipments delayed in bremen last month": "opened", "net shipments delayed in hamburg last month": "opened", "shipments in hamburg last month": "opened"}.items())
def test_the_same_question_in_other_words_joins_and_another_does_not(second, how):
    b = board()
    cid, _ = ask(b, "t1", FIRST)
    b.later()
    got, did = ask(b, "t2", second)
    assert did == how and (got == cid) is (how == "joined")
    c = b.store.get("cases", cid)
    assert c["turn_ids"] == (["t1", "t2"] if how == "joined" else ["t1"])
    if how == "joined":
        assert ask(b, "t2", second)[1] == "exists"
        k = b.store.select("clusters")[0]
        assert (k["members"], k["joined_by_similarity"], k["updated_at"]) in ((2, 1, util.iso()), (1, 0, k["updated_at"]))


SAID = "overall report of shipments delayed in hamburg last month"


def test_a_question_joins_by_likeness_and_the_reason_is_written_down():
    b = board()
    cid, _ = ask(b, "t1", FIRST)
    assert ask(b, "t2", SAID) == (cid, "joined")
    d = b.log("case.joined")[0]["detail"]
    assert d["by"] == "similarity" and d["trigger"] == "thumb_down" and 0.8 <= d["similarity"] <= 1
    k = b.store.select("clusters")[0]
    assert (k["members"], k["joined_by_similarity"]) == (2, 1) and abs(math.sqrt(sum(x * x for x in k["centroid"])) - 1) < 0.01
    assert ask(b, "t2", SAID) == (cid, "exists") and b.store.select("clusters")[0]["members"] == 2


@pytest.mark.parametrize("why", ["the switch is off", "the case is closed", "the case is planted", "the complaint is planted", "a person was named", "a name was removed", "withheld", "another domain", "few questions known", "few domains known"])
def test_when_likeness_is_not_asked(why):
    from core import privacy
    b = board(on=why != "the switch is off")
    first, second, more, kw = FIRST, SAID, {}, {}
    if why == "a person was named":
        first, second = first + " for [NAME]", second + " for [NAME]"
    if why == "a name was removed":
        more = {"pattern_key": "hamburg zqname"}
    cid, _ = ask(b, "t1", first, planted=why == "the case is planted")
    if why == "the case is closed":
        b.store.update("cases", {}, {"state": "close"})
    if why in ("few questions known", "few domains known"):
        df = setting(b.store, "cluster.words")
        set_setting(b.store, "cluster.words", {**df, **({"_n": 39} if "questions" in why else {"_domains": ["sales", "crm"]})}, "x")
    if why == "the complaint is planted":
        kw = {"planted": True}
    got, how = ask(b, "t2", privacy.WITHHELD if why == "withheld" else second, domain="ops" if why == "another domain" else "sales", **more, **kw)
    assert how == "opened" and got != cid


def test_the_first_three_domains_and_forty_questions_are_enough():
    b = board()
    cid, _ = ask(b, "t1", FIRST)
    df = setting(b.store, "cluster.words")
    set_setting(b.store, "cluster.words", {**{k: ([v[0] / 5, v[1]] if not k.startswith("_") else v) for k, v in df.items()}, "_n": 40, "_domains": ["crm", "ops", "sales"]}, "x")
    assert ask(b, "t2", SAID) == (cid, "joined")


def test_the_closest_open_case_is_chosen():
    b = board()
    near, far = "shipments delayed in hamburg last month", "figure report of overall shipments delayed in hamburg last month"
    for case_id, q in (("far", far), ("near", near)):
        cluster.start(b.store, b.cfg, case_id, q, "sales")
    hit, sure = cluster.find(b.store, b.cfg, near, "sales")
    assert hit["case_id"] == "near" and sure == 1.0
    cluster.close(b.store, "near")
    assert cluster.find(b.store, b.cfg, near, "sales")[0]["case_id"] == "far" and cluster.find(b.store, b.cfg, near, None) is None
    strict = Config({**b.cfg.data, "thresholds": {**b.cfg.data["thresholds"], "cluster_similarity": 1.01}})
    assert cluster.find(b.store, strict, near, "sales") is None
    sure = cluster.find(b.store, b.cfg, near, "sales")[1]
    exact = Config({**b.cfg.data, "thresholds": {**b.cfg.data["thresholds"], "cluster_similarity": cluster.cosine(cluster.vector(near, df=setting(b.store, "cluster.words")), b.store.select("clusters", {"case_id": "far"})[0]["centroid"])}})
    assert cluster.find(b.store, exact, near, "sales")[1] == sure, "as alike as asked is enough"


def test_what_must_match_to_the_letter():
    assert cluster.slots("Net revenue LAST month, 2026 vs 12.5") == "last month 12.5 2026" and cluster.slots("revenue") == cluster.slots("") == cluster.slots(None) == ""
    assert cluster.slots("q1 and q2 of fy 26") == "fy q1 q2 1 2 26" or cluster.slots("q1 and q2 of fy 26").split()[:3] == ["fy", "q1", "q2"]


def test_a_word_is_filler_only_when_it_is_common_and_everywhere():
    domains = list("abcde")
    df = {"_n": 100, "_domains": domains, "often": [2, list("abc")], "rare": [1, list("abc")], "narrow": [50, list("ab")], "month": [1, []]}
    assert cluster.distinctive({"often", "rare", "narrow", "month", "new"}, df) == {"rare", "narrow", "new"}
    assert cluster.distinctive({"x"}, {}) == {"x"} and cluster.distinctive(set(), df) == set()


def test_words_are_counted_once_per_question_with_their_domain():
    b = Board()
    cluster.learn_words(b.store, [])
    assert setting(b.store, "cluster.words", None) is None
    cluster.learn_words(b.store, [("revenue revenue hamburg", "sales"), ("revenue", None), ("hamburg", "crm")])
    cluster.learn_words(b.store, [("revenue", "sales")])
    df = setting(b.store, "cluster.words")
    word = util.tokens("revenue")[0] if isinstance(util.tokens("revenue"), list) else next(iter(util.tokens("revenue")))
    assert df["_n"] == 4 and df["_domains"] == ["", "crm", "sales"] and df[word] == [3, ["sales", ""]] and df["hamburg"] == [2, ["sales", "crm"]]


def test_the_word_list_stays_bounded():
    b = Board()
    words = lambda a, z: " ".join(f"word{chr(97 + i % 26)}{chr(97 + i // 26 % 26)}{chr(97 + i // 676)}x" for i in range(a, z))  # noqa: E731
    cluster.learn_words(b.store, [(words(0, 5990), "sales"), (words(0, 10), "sales")])
    assert len(setting(b.store, "cluster.words")) > 5000
    cluster.learn_words(b.store, [(words(5990, 6100), "crm")])
    df = setting(b.store, "cluster.words")
    assert len([k for k in df if not k.startswith("_")]) == 10 and df["_n"] == 3 and df["_domains"] == ["crm", "sales"]


def test_a_vector_is_a_direction_and_not_a_length():
    v = cluster.local_vector("shipments delayed hamburg")
    assert len(v) == cluster.DIM and abs(sum(x * x for x in v) - 1) < 0.01 and cluster.cosine(v, v) > 0.99 and cluster.local_vector("") == [0.0] * cluster.DIM
    assert cluster.cosine(v, v[:-1]) == 0.0 and cluster.cosine(v, []) == 0.0
    assert cluster.local_vector("shipments delayed hamburg last month") == v, "time words are held to the letter elsewhere"
    alike, other = cluster.cosine(v, cluster.local_vector("shipment delay hamburg")), cluster.cosine(v, cluster.local_vector("net revenue emea"))
    assert alike > 0.4 > abs(other)
    df = {"_n": 100, "_domains": ["a"], "overall": [90, ["a"]], "report": [90, ["a"]]}
    plain, known = (cluster.cosine(cluster.local_vector("shipments hamburg", d), cluster.local_vector("overall report shipments hamburg", d)) for d in (None, df))
    assert known > 0.93 > plain, "filler does not dilute a match"


def test_a_cluster_follows_its_members():
    b = Board()
    cluster.start(b.store, b.cfg, "c1", "shipments hamburg last month", None)
    k = b.store.select("clusters")[0]
    assert (k["case_id"], k["domain"], k["slots"], k["members"], k["joined_by_similarity"], k["open"], k["updated_at"]) == ("c1", "", "last month", 1, 0, True, util.iso()) and k["tokens"] == sorted(k["tokens"]) and len(k["tokens"]) >= 2
    b.store.update("clusters", {}, {"centroid": [1.0, 0.0], "members": 3})
    cluster.absorb(b.later().store, b.store.select("clusters")[0], [0.0, 1.0])
    k = b.store.select("clusters")[0]
    assert k["members"] == 4 and k["joined_by_similarity"] == 1 and [round(x, 3) for x in k["centroid"]] == [round(3 / math.sqrt(10), 3), round(1 / math.sqrt(10), 3)] and k["updated_at"] == util.iso()
    for odd in (None, [], [1.0]):
        before = b.store.select("clusters")[0]
        cluster.absorb(b.store, before, odd)
        assert b.store.select("clusters")[0]["centroid"] == before["centroid"] and b.store.select("clusters")[0]["members"] == before["members"] + 1
    cluster.close(b.store, "c1")
    assert b.store.select("clusters")[0]["open"] is False


def test_a_case_keeps_its_id_and_what_it_was_opened_with():
    b = board(on=False)
    first = ask(b, "t1", FIRST)
    assert first[0].startswith("case_") and ask(board(on=False), "t1", FIRST)[0] == first[0] and ask(board(on=False), "t1", FIRST, planted=True)[0] != first[0]
    b.store.update("cases", {}, {"state": "close"})
    olds = [first[0]]
    for i in range(2, 9):
        cid, _ = ask(b.later(), f"t{i}", FIRST)
        b.store.update("cases", {"case_id": cid}, {"state": "close"})
        olds.append(cid)
    last = b.store.get("cases", ask(b.later(), "t9", FIRST)[0])
    assert len(last["related_cases"]) == 5 and set(last["related_cases"]) <= set(olds)
    long = b.store.get("cases", ask(b, "long", "Hamburg " * 200)[0])
    assert long["search"].startswith("hamburg hamburg") and 200 <= len(long["search"]) <= 400 and (long["impact"], long["priority"]) == (0, 1.0)


def test_which_open_case_may_be_joined_later():
    from core import privacy
    b = Board()
    plain = b.case(question="shipments delayed in hamburg")
    assert cases.wants_cluster(b.store, plain) and not cases.wants_cluster(b.store, {**plain, "planted": True}) and not cases.wants_cluster(b.store, {**plain, "pattern_key": "hamburg zqname"}) and not cases.wants_cluster(b.store, {**plain, "turn_id": "gone"})
    for question in (privacy.WITHHELD, "claims for [NAME]"):
        assert not cases.wants_cluster(b.store, b.case(question=question))
    for _ in range(2):
        cases.start_cluster(b.store, b.cfg, plain)
    k = b.store.select("clusters")
    assert len(k) == 1 and k[0]["case_id"] == plain["case_id"] and k[0]["domain"] == "finance" and k[0]["tokens"]
