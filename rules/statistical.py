"""The statistical layer: separates a wrong answer from raters who disagree.

A two-class model of the kind used for crowdsourced labels (Dawid and Skene).
Raters are teams, never people. UNTESTED on real data, and it needs volume:
it is off until `features.statistical_layer` is on.
"""
from __future__ import annotations


def team_level(ratings: list[tuple[str, str, bool]], rounds: int = 30) -> dict:
    """ratings: (item, team, thumbs_up). Returns P(answer good) per item and each team's reliability."""
    items = sorted({r[0] for r in ratings})
    teams = sorted({r[1] for r in ratings})
    if not items or not teams:
        return {"items": {}, "teams": {}}
    by_item: dict[str, list[tuple[str, bool]]] = {i: [] for i in items}
    for item, team, up in ratings:
        by_item[item].append((team, up))
    good = {i: (sum(u for _, u in rs) + 1) / (len(rs) + 2) for i, rs in by_item.items()}   # start from the vote share
    sens = {t: 0.8 for t in teams}   # P(up | answer good)
    spec = {t: 0.8 for t in teams}   # P(down | answer bad)
    for _ in range(rounds):
        prior = sum(good.values()) / len(good)
        for i, rs in by_item.items():                      # E step
            a, b = prior, 1 - prior
            for team, up in rs:
                a *= sens[team] if up else 1 - sens[team]
                b *= 1 - spec[team] if up else spec[team]
            good[i] = a / (a + b) if a + b else 0.5
        for t in teams:                                    # M step, smoothed
            up_good = down_bad = tot_good = tot_bad = 0.0
            for i, rs in by_item.items():
                for team, up in rs:
                    if team == t:
                        tot_good += good[i]
                        tot_bad += 1 - good[i]
                        up_good += good[i] if up else 0
                        down_bad += (1 - good[i]) if not up else 0
            sens[t] = (up_good + 2) / (tot_good + 2.5)
            spec[t] = (down_bad + 2) / (tot_bad + 2.5)
    return {"items": {i: round(p, 3) for i, p in good.items()},
            "teams": {t: {"agrees_when_right": round(sens[t], 3), "objects_when_wrong": round(spec[t], 3)} for t in teams}}
