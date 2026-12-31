"""A small SQL reader with no parser behind it: the words of a statement, not its meaning.

The Forensic agent does not use it: it reads statements with core/sqlshape.py. It stays as the fallback for a caller that
only needs the names in a statement (the Analyst). Anything it cannot read comes back as `parsed: False`, never as a guess.
The period is given only by a closed name such as `last_month`: any other text a period column is compared with is
`other_value`, because it could be anything a person typed.
"""
from __future__ import annotations

import re

from core import periods

MAX_CHARS = 40_000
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
    if not sql or not sql.strip() or len(sql) > MAX_CHARS:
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
    if window is None and re.search(r"\w*(?:date|day|month|period|time)\w*\s*(?:>=|>|between)", _strip(sql), re.I):
        window = "date_range"
    elif window is not None and not periods.named(window):
        window = "other_value"
    seen = lambda xs: list(dict.fromkeys(xs))  # noqa: E731
    return {"parsed": True, "tables": seen(tables), "aliases": aliases, "measures": seen(measures), "aggregates": seen(aggs),
            "filters": filters, "window": window, "joins": joins, "statements": 1 + sum(1 for t in toks[:-1] if t == ("op", ";"))}
