"""The reader against statements labelled by hand (tests/reading/golden.py)."""
import collections
from datetime import date

from core import sqldiff, sqlshape
from core.platform import CertifiedRoute, Interval
from tests.reading import golden as g

AT = "2026-12-15T10:00:00Z"
KEYS = {g.C: ["id"], g.D: ["dt"], g.L: ["order_id", "line_no"], g.R: ["id"], g.G: ["id"]}


def route(segment=None, **kw) -> CertifiedRoute:
    return CertifiedRoute(g.R, "net_revenue", "sum", Interval(date(2026, 11, 1), date(2026, 12, 1)), segment=segment, unique_keys=KEYS, **{"joins": [{"table": g.C, "optional": True}, {"table": g.D, "optional": True}], **kw})


def read(sql, segment=None):
    shape = sqlshape.read(sql, AT, "UTC", 1)
    parts = sqldiff.compare(shape, route(segment))
    return shape, {p.part for p in parts if p.outcome == "different"}, sqldiff.headline(parts), {p.why for p in parts if p.outcome == "cannot_tell" and p.why != "not_stated"}


def test_no_labelled_statement_is_cleared_or_accused_wrongly():
    every = g.statements()
    assert len({sql for _, _, sql in every}) == len(every) >= 400, len(every)
    wrong, partial, unsettled, told = [], collections.defaultdict(list), collections.Counter(), collections.Counter()
    for truth, segment, sql in every:
        shape, different, head, why = read(sql, segment)
        assert shape.reasons != ["reader_failed"], sql
        if head == "none" and truth:
            wrong.append(("cleared", sorted(truth), sql))
        if different - truth:
            wrong.append(("accused", sorted(different - truth), sql))
        if shape.quality != "exact":
            partial[shape.reasons[0]].append(sql)
        told["same" if head == "none" else "different" if different else "unclear"] += 1
        if head == "unclear":
            unsettled.update(sorted(why) if not different else [])
    print(f"{len(every)} statements: {dict(told)}\nnot exact {sum(map(len, partial.values()))}: { {k: len(v) for k, v in partial.items()} }\nunclear because: {dict(unsettled.most_common())}")
    assert not wrong, (len(wrong), wrong[:12])
    assert sum(map(len, partial.values())) <= 0.05 * len(every), {k: v[:3] for k, v in partial.items()}
    assert told["unclear"] <= 0.2 * len(every)


def test_the_same_holds_against_other_certified_figures():
    """Counts, averages, distinct counts, an expression, certified conditions and a certified join."""
    keys = {g.O: ["order_id"], g.U: ["member_id"], g.L: ["order_id", "line_no"]}
    told = collections.Counter()
    for facts, truth, sql in g.OTHER_ROUTES:
        parts = sqldiff.compare(sqlshape.read(sql, AT, "UTC", 1), CertifiedRoute(g.O, window=Interval(date(2026, 11, 1), date(2026, 12, 1)), unique_keys=keys, **facts))
        different, head = {p.part for p in parts if p.outcome == "different"}, sqldiff.headline(parts)
        assert head != "none" or not truth, ("cleared", facts, sql)
        assert different <= set(truth.split()), ("accused", facts, sql, different)
        told["same" if head == "none" else "different" if different else "unclear"] += 1
    print(f"{len(g.OTHER_ROUTES)} statements: {dict(told)}")
    assert told["unclear"] <= 0.45 * len(g.OTHER_ROUTES), told
