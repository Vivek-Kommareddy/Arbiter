"""What the fixed rules make of boards drawn by chance: any finding an agent may post, in any company. Many could not come from one
case; the rules have to do the same with them tomorrow as today. Nothing is judged here, tests/decision does that."""
import dataclasses
import random
import zlib

from agents.friday import agent as friday, holds
from board.findings import CLAIMS
from core import certified, effect, reasoning, stats
from core.config import Config
from core.platform import Interval, RecomputeSpec
from rules import engine

TABLES = ["main.finance.revenue", "finance.revenue", "main.finance.orders", "main.ops.claims", "other_value"]
WORDS = {"metric": ["net_revenue", "denial_rate"], "window": ["last_month", "last_quarter", "ytd"], "unit": ["usd", "eur", "percent"], "grain": ["day", "month"], "token": ["ai_wrong:wrong_source", "data_wrong", "wrong_time_window", "wrong_filter"]}
OFTEN = ["answer_correct", "answer_incorrect", "answer_unverifiable", "context_cause", "no_context_cause", "sql_diff", "sql_part", "source_unhealthy", "source_healthy", "definition_match", "rating_split", "stated_expectation", "minimal_repair", "visibility_scoped", "experiment", "metric_match"]
ASKED = ["What was net revenue last month?", "net sales in the north region last quarter", "order count web this year", "and the south?", "last week", "What was net revenue by region in November 2026?", "net revenue north and south", "order count and net revenue yesterday", "net revenue for all regions ytd",
         "What about last quarter?", "why is net revenue so low", "net revenue per month for east last year", "", "order count store last 30 days", "Net Revenue, EAST, Last Month!", "net revenue last month last quarter", "total?", "net revenue %", "and for everything", "channel web"]
VIEWS = ["source: {t}\nmeasures:\n  - {{name: net_revenue, expr: SUM(net_revenue)}}\n", "version: 0.1\nsource: {t}\nfilter: status = 'booked' AND year = 2026\nmeasures:\n  - {{name: net_revenue, expr: SUM(amount)}}\n  - {{name: order_count, expr: COUNT(DISTINCT id)}}\ndimensions:\n  - {{name: region, expr: source.area}}\n  - {{name: month, expr: \"date_trunc('month', order_date)\"}}\n",
         "source: {t}\nfilter: amount > 1.5\nmeasures:\n  - {{name: net_revenue, expr: SUM(a) / SUM(b)}}\n  - {{name: order_count, expr: COUNT(*)}}\ndimensions:\n  - {{name: status, expr: amount}}\n", "source: {t}\nfilter: (region = 'north')\njoins:\n  - {{name: c, source: main.finance.customers, using: [customer_id], rely: {{at_most_one_match: true}}}}\nmeasures:\n  - {{name: net_revenue, expr: SUM(c.net)}}\n",
         "source: {t}\njoins:\n  - {{name: c, source: main.finance.customers, 'on': a = b}}\nmeasures: [{{name: net_revenue, expr: SUM(net_revenue)}}]\n", "$$source: {t}\nfilter: rate = 2.5\nmeasures: [{{name: net_revenue, expr: ' sum ( net_revenue ) '}}, 7]\ndimensions: [{{name: order_date, expr: '`order_date`'}}]$$", "source: 7\nmeasures: []", "measures: []", ": ::", None]


def _field(kind: str, name: str, rng: random.Random):
    if kind.startswith("enum:"):
        return rng.choice(kind[5:].split("|"))
    if kind == "bool":
        return rng.random() < 0.5
    if kind == "int":
        return rng.choice([0, 1, 1, 2, 3, 5, 12])
    if kind == "num":
        return rng.choice([0.0, 0.5, 4.2, 42.0, 100.0, 100.5, 4200.0, 4200000.0, -3.0])
    if kind == "date":
        return rng.choice(["2026-10-01", "2026-11-01", "2026-11-02", "2026-12-01"])
    if kind in ("ids", "names"):
        return rng.sample(TABLES, rng.randrange(0, 3))
    return rng.choice(WORDS.get(name) or WORDS["token"] if kind == "token" else TABLES + ["net_revenue"])


def finding(rng: random.Random, claim: str | None = None) -> dict:
    claim = claim or rng.choice(OFTEN if rng.random() < 0.75 else list(CLAIMS))
    claim = claim if claim in CLAIMS else rng.choice(list(CLAIMS))
    who = [a for a, c in friday.CHARTERS["agents"].items() if claim in c["claims"]] or ["friday"]
    return {"agent": rng.choice(who), "claim": claim, "value": {k: _field(kind, k, rng) for k, kind in CLAIMS[claim].items() if kind.startswith("enum:") or rng.random() < 0.85}, "confidence": rng.choice([0.4, 0.69, 0.7, 0.9, 1.0]), "evidence": []}


def _board(rng: random.Random) -> list[dict]:
    """Two in three have the shape of a case: a check, a cause, the statement read part by part, the state of the table."""
    some = [finding(rng) for _ in range(rng.randrange(0, 5))]
    if rng.random() < 0.33:
        return some + [finding(rng) for _ in range(6)]
    claims = [rng.choice(["answer_correct", "answer_incorrect", "answer_incorrect", "answer_unverifiable"]), rng.choice(["context_cause", "context_cause", "no_context_cause", "experiment"]), *["sql_diff"] * (rng.random() < 0.8), *["sql_part"] * rng.randrange(0, 4),
              *[rng.choice(["source_healthy", "source_healthy", "source_unhealthy", "source_unknown"])], *(c for c in ("minimal_repair", "definition_match", "rating_split", "stated_expectation", "visibility_full") if rng.random() < 0.35)]
    return [finding(rng, c) for c in claims] + some


def _try(fn, *given, **named):
    """A board no case could hold may end in an error. Which one is part of the record."""
    try:
        return fn(*given, **named)
    except (ValueError, KeyError, ZeroDivisionError, IndexError) as exc:
        return f"{type(exc).__name__}: {exc}"


def decided(boards: int = 3000) -> dict:
    rng, sets, out = random.Random(5), [engine.load_rules(), engine.load_rules("rules/challenger.yaml")], {}
    for n in range(boards):
        found = _board(rng)
        turn = {"status": rng.choice(["ok", "ok", "ok", "failed", None]), "answer": rng.choice(["Net revenue was $4.2M.", "4,200 to 4,500", "", None]), "question": "What was net revenue last month?"}
        rulings = [{"precedent_id": "p1", "binding": n % 4 == 0, "state": rng.choice(["active", "proposed"]), "verdict": "org_disagrees", "sub_cause": None, "rule": "org_disagrees", "confidence": 1.0}] if n % 3 == 0 else []
        said = {"by": [(v["verdict"], v["sub_cause"], v["rule"], v["confidence"], v["basis"], v["needs_review"], v["review_reasons"], v["contributing"]) for v in (engine.decide(found, r, rulings, rng.choice([0.5, 0.7, 0.9])) for r in sets)]}
        v = engine.decide(found, sets[n % 2])
        seen = reasoning.observe(found, turn if n % 5 else None)
        belief = reasoning.Belief().update(seen)
        said |= {"why": _try(holds.reasons, found, v, turn=turn, metric="net_revenue", turns_used=1 + n % 3), "seen": seen, "ranked": [(h, round(p, 6)) for h, p in belief.ranked()[:3]], "asked again": engine.follow_up_would_decide(found),
                 "worth": {a: round(belief.gain(a), 6) for a in reasoning.EXPERIMENTS}, "apart": [belief.separates(belief.ranked()[k][0], belief.ranked()[0][0]) for k in (1, 2)], "by whom": belief.would_separate(belief.ranked()[1][0], belief.ranked()[0][0])}
        out[f"board {n}"] = {"of": " ".join(f["claim"] for f in found), **{k: str(said[k]) for k in ("by", "why")}, "rest": {k: zlib.crc32(str(v).encode()) for k, v in said.items() if k not in ("by", "why")}}        # the seed says which board it was
    out["names"] = [[h, str(reasoning.verdict_of(h)), reasoning.hypothesis_of(*reasoning.verdict_of(h))] for h in reasoning.HYPOTHESES]
    return {"boards": out}


def reckoned(each: int = 120) -> dict:
    rng, out = random.Random(6), {}

    def pair(most=14):
        n = rng.randrange(0, most)
        return rng.randint(0, n), n

    def rounded(x):
        return [rounded(y) for y in x] if isinstance(x, (list, tuple)) else {k: rounded(v) for k, v in x.items()} if isinstance(x, dict) else round(x, 9) if isinstance(x, float) else x
    for n in range(each):
        a, b, c, d = pair(), pair(), pair(40), pair(40)
        some, looks = [(pair(8), pair(8)) for _ in range(rng.randrange(0, 5))], rng.choice([0, 1, 2])
        votes = [(f"team {rng.randrange(1, 5)}", rng.choice([-1, 1])) for _ in range(rng.randrange(0, 24))]
        asked = {"binom": (stats.binom_interval, c), "upper": (stats.upper, c), "lower": (stats.lower, c), "difference": (stats.difference, (a, b)), "compare": (stats.beta_compare, (a, b)), "rose": (stats.rose, (a, b)), "together": (stats.rose_together, (some,)),
                 "more": (stats.rose_more, ((a, b), (c, d))), "beyond": (stats.rose_beyond, ((a, b), (c, d))), "split": (stats.split_test, (votes,)), "hochberg": (stats.benjamini_hochberg, ([round(rng.random() ** 3, 4) for _ in range(rng.randrange(0, 9))],)),
                 "effect": (effect.fix_effect, (a, b, *((c, d) if n % 2 else ()))), "proof": (effect.proof_verdict, (some, looks)), "runs": (effect.more_runs, (some,)), "harm": (effect.harm, (a, (b[0], b[1] + 1), (pair()[0], 13))), "harm together": (effect.harm_together, (some,))}
        for name, (fn, given) in asked.items():
            out[f"{name} {n}"] = [given, str(rounded(_try(fn, *given)))]
    out["beta"] = [[x, a, b, rounded(stats.beta_cdf(x, a, b))] for x in (-0.5, 0.0, 0.2, 0.6, 1.0, 1.2, 2.0) for a, b in ((0.5, 0.5), (1, 4), (9, 2.5))]
    out["needed"] = [stats.needed(limit, hits) for limit in (0.005, 0.05, 0.1) for hits in (0, 1, 3)]
    return {"reckoned": out}


def worded() -> dict:
    """What a question means in the words an admin gave, and what an ontology reply and a metric view's own text are taken to say."""
    from datetime import date

    from tests.adapter.conftest import FAST
    cfg = Config.load().with_overrides(FAST)
    known, listed, out, rng = certified.metrics(cfg), certified.sources(cfg), {}, random.Random(7)
    month = Interval(date(2026, 11, 1), date(2026, 12, 1))
    for q in ASKED:
        s = certified.read(q, known)
        out[q] = [str(s), str(certified.dates(cfg, s.window, "2026-12-15T10:00:00Z")), certified.phrase(s.metric, s.window, s.segment) if s.metric else None]
        for before in ASKED[:10]:
            out[f"{before} > {q}"] = [str(x) for x in certified.follow([{"question": "net revenue north last month"}, {"question": before}, {"question": q}], known)]
    names = ["main.finance.revenue_view", "main.finance.orders", "bad name", None]
    for n in range(160):
        item = lambda: {rng.choice(pair): rng.choice(values) for pair, values in ((("source", "table"), names), (("measure", "expression"), ["net_revenue", "SUM(net_revenue)", "COUNT(*)", "a + b", "*"]), (("aggregate", "aggregation"), ["sum", "SUM", "median", None]), (("id", "name"), ["net_revenue", "Net revenue", "agent:finance", 7]),  # noqa: E731
                            (("is_default", "default"), [True, False, "yes"]), (("filters",), [{}, {"region": "north"}, {"region": ["north"]}, "region = 'north'", {"Region": "south"}]), (("agent",), ["finance agent", "agent:finance", None]), (("time_column", "date_column"), ["order_date", "a b"]), (("unique_keys",), [{"main.finance.customers": ["id"]}, {}, 5])) if rng.random() < 0.8}
        named = certified.certified({rng.choice(["definitions", "certified_definitions"]): [item() for _ in range(rng.randrange(0, 4))]})
        text = rng.choice(VIEWS)
        shape = certified.view(text.format(t="main.finance.orders") if text else text)
        out[f"route {n}"] = [named, shape and {**dataclasses.asdict(shape), "words": sorted(shape.words)}, str(certified.route(certified.read(rng.choice(ASKED), known), rng.choice([month, None]), named, shape, rng.choice([listed, None])))]
    lists = {**listed, "main.finance.orders": certified.Source("main.finance.orders", "order_date", True, keys=["order_id"])}
    for n in range(400):        # queries of Arbiter's own: most can be built, the others are refused
        odd = lambda good, *bad: rng.choice(bad) if rng.random() < 0.06 else rng.choice(good)  # noqa: E731
        join = {"table": odd(["main.finance.customers"], "main.finance.revenue_view", "main.x.y", 5), "on": odd([{"customer_id": "id"}, {"a": "b", "c": "d"}], {}, {f"k{i}": "id" for i in range(5)}, []), **({"kind": odd(["left", "inner", None], "cross")} if n % 3 else {}), **({"more": 1} if n % 40 == 0 else {})}
        source = odd(["main.finance.orders", "main.finance.orders", "main.finance.customers", "MAIN.finance.revenue_view"], "orders", "main.finance.secret", None)
        spec = RecomputeSpec(source, odd(["amount", "net_revenue", "*"], "a b", "x; DROP", None), "measure" if "view" in str(source) and n % 20 else odd(["sum", "count", "avg", "count_distinct", "max"], "median", "measure", 4),
                             odd([month, month, None], Interval(month.end, month.start), Interval(month.start, month.start), ("2026-11-01", "2026-12-01")),
                             odd([{}, {"region": "north"}, {"region": None, "year": 2026}, {"plan": ["a", "b"], "rate": 2.5, "paid": True, "day": month.start}], {"a b": 1}, {"plan": []}, {"plan": list(range(51))}, {"plan": list(range(50))}, {"x": "y" * 256}, {"x": "y" * 257}, {"x": {"a": 1}}, {"x": float("nan")}, [], {f"c{i}": 1 for i in range(10)}, {f"c{i}": 1 for i in range(11)}, {"x": 2 ** 63}, {"x": 2 ** 63 - 1}, {"x": "a\nb"}),
                             join if rng.random() < 0.25 else None)
        out[f"query {n}"] = [str(spec), str(_try(certified.build, spec, lists, odd([None, None, "2026-12-01T10:00:00Z"], "soon", 5), rng.choice(["UTC", "UTC", "America/New_York"])))]
    for table in ("main.finance.orders", "main.finance.revenue_view", "main.x.y"):
        for keys in ([], ["a"], ("a", "b"), ["a", "b", "c", "d"], ["a"] * 5, "a", ["a b"]):
            out[f"rows of a key {table} {keys}"] = str(_try(certified.build_join_rows, table, keys, lists))
    return {"worded": out}
