"""The Tracer: teams differ when the ratings divide along team lines more than chance would, each person counted once."""
from __future__ import annotations

import itertools

import pytest

from agents.tracer.agent import Tracer
from tests.investigators.b1_desk import desk, run

T = Tracer()


def rate(*ratings, people=6, ids=None):
    """`ratings`: (team, person, "up" or "down"), oldest first. Every team has `people` people on record. `ids`: the numbers the turns go by, where they
    are not in the order of time."""
    c = desk()
    teams = {t for t, _, _ in ratings}
    ids = ids or range(len(ratings))
    turns = [{"turn_id": f"r{ids[k]}", "time": f"2026-04-14T10:{k:02d}:00Z", "team": t, "person_hash": f"{t}-{p}", "pattern_key": "k", "conversation_id": f"r{ids[k]}"} for k, (t, p, _) in enumerate(ratings)]
    turns += [{"turn_id": f"{t}{k}", "time": "2026-04-13T10:00:00Z", "team": t, "person_hash": f"{t}-{k}", "pattern_key": "other", "conversation_id": f"{t}{k}"} for t in teams for k in range(people)]
    c.store.insert("turns_redacted", turns)
    c.store.insert("signals", [{"turn_id": f"r{ids[k]}", "thumb": v, "thumb_time": f"2026-04-14T10:{k:02d}:30Z", "impact_tier": 0, "follow_ups": 0} for k, (_, _, v) in enumerate(ratings)])
    return run(T, c)


def block(team, up, down):
    return [(team, k, "up" if k < up else "down") for k in range(up + down)]


@pytest.mark.parametrize("a, b, clear", [((5, 0), (0, 5), True), ((4, 0), (0, 4), True), ((3, 0), (0, 3), False), ((1, 0), (0, 1), False), ((2, 0), (0, 2), False), ((3, 2), (2, 3), False), ((5, 0), (1, 5), True),
                                         ((6, 0), (4, 2), False), ((2, 0), (0, 9), False)])
def test_a_split_is_called_only_when_chance_is_ruled_out(a, b, clear):
    found = rate(*block("alpha", *a), *block("beta", *b))
    v = found["rating_split"][0]
    assert v["follows_team_lines"] is clear and (v["strength"] == "clear") is clear and v["ratings"] == sum(a) + sum(b) and (v["p_value"] <= 0.05 or not clear)


def test_nobody_disagrees_nothing_is_said():
    assert "rating_split" not in rate(*block("alpha", 5, 0), *block("beta", 5, 0)) and "rating_split" not in rate(*block("alpha", 3, 3)) and "rating_split" not in rate()


def test_ten_clicks_by_one_person_are_no_team():
    many = [("alpha", 0, "up")] * 10 + [("beta", 0, "down")] * 10
    v = rate(*many)["rating_split"][0]
    assert v["ratings"] == 2 and v["follows_team_lines"] is False


def test_the_last_rating_of_a_person_counts():
    assert "rating_split" not in rate(("alpha", 0, "up"), ("alpha", 0, "down"), ("beta", 0, "down"))
    assert rate(("alpha", 0, "down"), ("alpha", 0, "up"), ("beta", 0, "down"))["rating_split"][0]["teams_up"] == ["alpha"]


def test_the_last_rating_is_the_latest_and_not_the_one_read_last():
    rows = (("alpha", 0, "down"), ("alpha", 0, "up"), ("beta", 0, "down"))
    for ids in itertools.permutations(range(3)):
        assert rate(*rows, ids=ids)["rating_split"][0]["teams_up"] == ["alpha"], ids


def test_a_small_team_is_not_named_and_an_unknown_one_does_not_count():
    v = rate(*block("alpha", 3, 0), *block("beta", 0, 3), people=3)["rating_split"][0]
    assert v["teams_up"] == v["teams_down"] == ["a small team"]
    assert "rating_split" not in rate(*block("unknown", 4, 0), *block("beta", 0, 4))


def test_the_order_of_the_ratings_and_the_names_of_the_teams_change_nothing():
    rows = block("alpha", 4, 1) + block("beta", 1, 4)
    seen = {tuple(sorted((k, str(v)) for k, v in rate(*[(names[t], p, v) for t, p, v in order])["rating_split"][0].items() if not k.startswith("teams")))
            for order in (rows, rows[::-1], rows[3:] + rows[:3]) for names in ({"alpha": x, "beta": y} for x, y in itertools.permutations(("alpha", "beta", "gamma"), 2))}
    assert len(seen) == 1
