"""A small SQL reader for forensics. It does not run SQL; it reads its shape.

Given the statement a Genie agent ran, it returns the tables read, the measures
aggregated, the equality filters, the time predicate and the number of joins.
That is enough to say, without a rerun, whether the statement read the wrong
table, the wrong measure or the wrong time window. It is deliberately strict:
anything it cannot read comes back as `parsed: False`, never as a guess.
"""
from __future__ import annotations

import re

_TOKEN = re.compile(r"""\s*(?:(?P<str>'(?:[^']|'')*')|(?P<num>\d+(?:\.\d+)?)|(?P<id>`[^`]+`(?:\.`[^`]+`)*|[A-Za-z_][\w$]*(?:\.[A-Za-z_`][\w$`]*)*)|(?P<op><=|>=|<>|!=|[=<>(),*+\-/;]))""")
AGGREGATES = {"sum", "avg", "count", "min", "max", "median", "percentile", "approx_count_distinct", "measure"}
TIME_COLUMNS = re.compile(r"(^|_)(period|date|day|week|month|quarter|year|time|ts|dt|window)($|_)", re.I)
KEYWORDS = {"select", "from", "where", "group", "order", "by", "having", "limit", "join", "inner", "left", "right", "full", "cross", "outer", "on", "as",
            "and", "or", "not", "in", "between", "is", "null", "like", "with", "union", "all", "distinct", "case", "when", "then", "else", "end", "using", "qualify", "interval"}


def _strip(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql)


def tokens(sql: str) -> list[tuple[str, str]]:
    out, pos, sql = [], 0, _strip(sql)
    while pos < len(sql):
        m = _TOKEN.match(sql, pos)
        if not m:
            if sql[pos:].strip() == "":
                break
            raise ValueError(f"unreadable SQL near position {pos}")
        pos = m.end()
        kind = m.lastgroup
        text = m.group(kind)
        if kind == "id":
            text = text.replace("`", "")
            kind = "kw" if text.lower() in KEYWORDS else "id"
        out.append((kind, text.lower() if kind == "kw" else text))
    return out


def scan(sql: str | None) -> dict:
    """{parsed, tables, aliases, measures, aggregates, filters, window, joins, statements}"""
    empty = {"parsed": False, "tables": [], "aliases": {}, "measures": [], "aggregates": [], "filters": {}, "window": None, "joins": 0, "statements": 0}
    if not sql or not sql.strip():
        return empty
    try:
        toks = tokens(sql)
    except ValueError:
        return empty
    if not toks or toks[0] not in (("kw", "select"), ("kw", "with")):
        return empty
    tables, aliases, measures, aggs, filters, joins = [], {}, [], [], {}, 0
    cte = {toks[i - 1][1].lower() for i, t in enumerate(toks) if t == ("kw", "as") and i and toks[i - 1][0] == "id" and i + 1 < len(toks) and toks[i + 1] == ("op", "(")
           and (i < 2 or toks[i - 2] in (("kw", "with"), ("op", ",")))}
    i, n = 0, len(toks)
    while i < n:
        kind, text = toks[i]
        if kind == "kw" and text in ("from", "join"):
            joins += text == "join"
            if i + 1 < n and toks[i + 1][0] == "id":
                name = toks[i + 1][1]
                if name.lower() not in cte:
                    tables.append(name)
                j = i + 2
                if j < n and toks[j] == ("kw", "as"):
                    j += 1
                if j < n and toks[j][0] == "id":
                    aliases[toks[j][1]] = name
        elif kind == "id" and text.lower() in AGGREGATES and i + 1 < n and toks[i + 1] == ("op", "("):
            aggs.append(text.lower())
            depth, j = 1, i + 2
            while j < n and depth:
                if toks[j] == ("op", "("):
                    depth += 1
                elif toks[j] == ("op", ")"):
                    depth -= 1
                elif toks[j][0] == "id" and toks[j][1].lower() not in AGGREGATES:
                    measures.append(toks[j][1].split(".")[-1])
                j += 1
        elif kind == "id" and i + 2 < n and toks[i + 1] == ("op", "=") and toks[i + 2][0] in ("str", "num"):
            filters[text.split(".")[-1]] = toks[i + 2][1].strip("'")
        i += 1
    window = next((v for c, v in filters.items() if TIME_COLUMNS.search(c)), None)
    if window is None:   # a range predicate on a time column: keep its shape as an identifier
        m = re.search(r"(\w*(?:date|day|month|period|time)\w*)\s*(>=|>|between)\s*([^\n]+?)(?:\s+and\s+\w+\.?\w*\s*(?:=|<)|\s+group|\s+order|\s*$)", _strip(sql), re.I)
        if m:
            window = re.sub(r"[^A-Za-z0-9_.:\-/ ]", "", m.group(3)).strip()[:80] or None
    seen = lambda xs: list(dict.fromkeys(xs))  # noqa: E731
    return {"parsed": True, "tables": seen(tables), "aliases": aliases, "measures": seen(measures), "aggregates": seen(aggs),
            "filters": filters, "window": window, "joins": joins, "statements": 1 + sum(1 for t in toks[:-1] if t == ("op", ";"))}


def diff(shape: dict, route: dict) -> dict:
    """Compare what ran with the certified route. Returns {kind, expected, found}; kind `none` when they agree."""
    norm = lambda v: re.sub(r"[^a-z0-9]", "", str(v or "").lower())  # noqa: E731
    if route.get("source") and shape["tables"] and all(norm(t) != norm(route["source"]) for t in shape["tables"]):
        return {"kind": "source", "expected": route["source"], "found": shape["tables"][0]}
    if route.get("measure") and shape["measures"] and all(norm(m) != norm(route["measure"]) for m in shape["measures"]):
        return {"kind": "measure", "expected": route["measure"], "found": shape["measures"][0]}
    if route.get("window") and shape["window"] and norm(shape["window"]) != norm(route["window"]):
        return {"kind": "window", "expected": route["window"], "found": shape["window"]}
    if route.get("segment") and shape["filters"] and all(norm(v) != norm(route["segment"]) for v in shape["filters"].values()):
        return {"kind": "segment", "expected": route["segment"], "found": "missing"}
    return {"kind": "none", "expected": "", "found": ""}
