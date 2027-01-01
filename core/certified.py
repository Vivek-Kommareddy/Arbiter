"""The certified side of a question: which figures Arbiter may recompute, and the one kind of query it builds for that.

Nothing here talks to a workspace. It reads the configuration, a metric view's definition and an ontology reply into
typed fields, and it writes one closed form of SQL:

    SELECT <aggregate>(<column>) FROM <certified source> [AS OF <time>] [JOIN <certified source>] WHERE <column> <op> <bound value> ...

A source is read only when an admin listed it (`endpoints.verifier_metric_views`, `verify.certified_sources`). Every
name must be a plain identifier and is quoted, every value is a bound parameter, and nothing is taken from a model or
from the wording of a question except a choice between words the configuration already holds.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import yaml

from core import periods, util
from core.platform import CertifiedRoute, Definition, Interval, RecomputeSpec

_PART = r"[A-Za-z0-9_][A-Za-z0-9_\-]{0,126}"
_COLUMN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,126}")
_TABLE = re.compile(rf"{_PART}\.{_PART}\.{_PART}")
_AGENT = re.compile(rf"(agent:)?{_PART}(\.{_PART}){{0,2}}")
_TOKEN = re.compile(r"[a-z0-9_]{1,64}")
AGGREGATES = {"sum": "SUM({})", "avg": "AVG({})", "min": "MIN({})", "max": "MAX({})", "count": "COUNT({})", "count_distinct": "COUNT(DISTINCT {})",
              "measure": "MEASURE({})"}
MAX_FILTERS, MAX_VALUES, MAX_TEXT = 10, 50, 256


class Refused(ValueError):
    """The query asked for is outside the closed form, or its source is not on the list. Nothing was sent."""


# ---- names ---------------------------------------------------------------------------------------
def is_table(v) -> bool:
    return type(v) is str and bool(_TABLE.fullmatch(v))


def is_column(v) -> bool:
    return type(v) is str and bool(_COLUMN.fullmatch(v))


def is_agent(v) -> bool:
    return type(v) is str and len(v) <= 160 and bool(_AGENT.fullmatch(v))


def quoted(table: str) -> str:
    """A checked three-part name, every part in backticks."""
    if not is_table(table):
        raise Refused("not a plain three-part table name")
    return ".".join(f"`{p}`" for p in table.split("."))


def _col(name) -> str:
    if not is_column(name):
        raise Refused("not a plain column name")
    return f"`{name}`"


def token(v) -> str | None:
    """A unit or a name as one lower-case word, or None."""
    if type(v) is not str:
        return None
    word = {"%": "percent", "$": "usd"}.get(v.strip(), re.sub(r"[ \-]+", "_", v.strip().lower()))
    return word if _TOKEN.fullmatch(word) else None


def group(v) -> str | None:
    """An owning team or group. A person's address is never passed on."""
    return v.strip() if isinstance(v, str) and re.fullmatch(r"[\w .&/\-]{1,80}", v.strip()) else None


# ---- what an admin certified ---------------------------------------------------------------------
@dataclass
class Source:
    name: str
    time: str | None = None         # the column a period is read from
    dates: bool = False             # that column holds dates, so no time zone is involved
    metric_view: bool = False
    keys: list = field(default_factory=list)        # the columns that identify one row


@dataclass
class Metric:
    """One certified metric: `words` are how people name it, `segments` the values each column may be asked for."""
    name: str
    source: str
    measure: str
    aggregate: str = "measure"
    time: str | None = None
    words: list = field(default_factory=list)
    segments: dict = field(default_factory=dict)
    unit: str | None = None
    agent: str | None = None
    owner: str | None = None


def metrics(cfg) -> dict[str, Metric]:
    """`endpoints.verifier_metric_views`: metric -> view, or metric -> {view, measure, time, words, segments, unit, agent, owner}.
    An entry that is not well formed is left out: it certifies nothing."""
    out = {}
    listed = cfg.get("endpoints.verifier_metric_views") or {}
    for name, spec in (listed.items() if isinstance(listed, dict) else []):
        spec = {"view": spec} if isinstance(spec, str) else spec if isinstance(spec, dict) else {}
        measure, view, time = spec.get("measure") or name, spec.get("view"), spec.get("time")
        if not (_TOKEN.fullmatch(str(name)) and is_table(view) and is_column(measure) and (time is None or is_column(time))):
            continue
        given = spec.get("segments") if isinstance(spec.get("segments"), dict) else {}
        segments = {c: [str(v) for v in vals if isinstance(v, (str, int)) and not isinstance(v, bool)] for c, vals in given.items() if is_column(c) and isinstance(vals, list)}
        words = [str(w).lower() for w in spec.get("words") or []] or [str(name).replace("_", " ")]
        out[name] = Metric(name, view, measure, "measure", time, words, segments, token(spec.get("unit")), spec.get("agent") if is_agent(spec.get("agent")) else None, group(spec.get("owner")))
    return out


def sources(cfg) -> dict[str, Source]:
    """Every source a recompute may read, by lower-case name. Nothing outside this list is ever read, whoever asks."""
    out = {}
    listed = cfg.get("verify.certified_sources") or {}
    for name, spec in (listed.items() if isinstance(listed, dict) else [(n, {}) for n in listed] if isinstance(listed, list) else []):
        spec = {"time": spec} if isinstance(spec, str) else spec if isinstance(spec, dict) else {}
        if is_table(name) and (spec.get("time") is None or is_column(spec.get("time"))):
            keys = spec.get("keys") if isinstance(spec.get("keys"), list) else []
            out[name.lower()] = Source(name, spec.get("time"), spec.get("dates") is True, keys=keys if all(is_column(k) for k in keys) else [])
    views = cfg.get("endpoints.verifier_metric_views") or {}
    for m in metrics(cfg).values():
        spec = views.get(m.name)
        out[m.source.lower()] = Source(m.source, m.time, isinstance(spec, dict) and spec.get("dates") is True, True)
    return out


# ---- the one query -------------------------------------------------------------------------------
def _bound(value) -> tuple[str, str]:
    """(text, SQL type) of one value. Anything that is not a plain scalar is refused."""
    kind = type(value)
    if kind is bool:
        return ("true" if value else "false"), "BOOLEAN"
    if kind is int and abs(value) < 2 ** 63:
        return str(value), "BIGINT"
    if kind is float and math.isfinite(value):
        return repr(value), "DOUBLE"
    if kind is date:
        return value.isoformat(), "DATE"
    if kind is str and len(value) <= MAX_TEXT and value.isprintable():
        return value, "STRING"
    raise Refused("a filter value must be a short plain value")


def _plain(value) -> bool:
    try:
        return bool(_bound(value))
    except Refused:
        return False


def _listed(name, allowed: dict[str, Source]) -> Source:
    found = allowed.get(name.lower()) if is_table(name) else None
    if found is None:
        raise Refused("not a certified source")
    return found


def build(spec: RecomputeSpec, allowed: dict[str, Source], as_of: str | None = None, timezone: str = "UTC") -> tuple[str, list[dict]]:
    """The statement and its bound parameters, or `Refused`. The names in the statement come from the list and from
    checked identifiers; the values are all in the parameters."""
    params: list[dict] = []

    def bind(value) -> str:
        text, kind = _bound(value)
        params.append({"name": f"v{len(params)}", "value": text, "type": kind})
        return f":v{len(params) - 1}"

    src = _listed(spec.source, allowed)
    form = AGGREGATES.get(spec.aggregate) if type(spec.aggregate) is str else None
    if form is None or (spec.aggregate == "measure") != src.metric_view:
        raise Refused("not an aggregate this source has")       # a metric view is read through MEASURE() and nothing else
    joined = spec.join is not None
    at = "`t`." if joined else ""
    what = "1" if spec.measure == "*" and spec.aggregate == "count" else at + _col(spec.measure)
    sql = f"SELECT {form.format(what)} AS `value` FROM {quoted(src.name)}"
    if as_of is not None:
        if src.metric_view:
            raise Refused("a view has no history of its own")
        try:
            moment = util.iso(as_of)
        except (ValueError, TypeError, OverflowError, AttributeError):
            raise Refused("not a time") from None
        params.append({"name": f"v{len(params)}", "value": moment, "type": "STRING"})
        sql += f" TIMESTAMP AS OF CAST(:v{len(params) - 1} AS TIMESTAMP)"
    if joined:
        if src.metric_view or type(spec.join) is not dict or set(spec.join) - {"table", "on", "kind"} or type(spec.join.get("on")) is not dict:
            raise Refused("not a join of the closed form")
        other, on, kind = _listed(spec.join.get("table"), allowed), spec.join["on"], spec.join.get("kind") or "inner"
        if kind not in ("inner", "left") or not 1 <= len(on) <= 4 or other.metric_view:
            raise Refused("not a join of the closed form")
        sql += f" AS `t` {kind.upper()} JOIN {quoted(other.name)} AS `j` ON " + " AND ".join(f"`t`.{_col(a)} = `j`.{_col(b)}" for a, b in on.items())
    where = []
    if spec.window is not None:
        w = spec.window
        if not isinstance(w, Interval) or type(w.start) is not date or type(w.end) is not date or w.start >= w.end:
            raise Refused("not a period")
        if not src.time or (timezone != "UTC" and not src.dates):
            raise Refused("the source names no time column that can be read in this time zone")
        where += [f"{at}{_col(src.time)} >= {bind(w.start)}", f"{at}{_col(src.time)} < {bind(w.end)}"]
    if type(spec.filters) is not dict or len(spec.filters) > MAX_FILTERS:
        raise Refused("too many filters")
    for name, value in spec.filters.items():
        column = at + _col(name)
        if value is None:
            where.append(f"{column} IS NULL")
        elif type(value) in (list, tuple):
            if not 1 <= len(value) <= MAX_VALUES:
                raise Refused("a filter list holds 1 to 50 values")
            where.append(f"{column} IN ({', '.join(bind(v) for v in value)})")
        else:
            where.append(f"{column} = {bind(value)}")
    return sql + (" WHERE " + " AND ".join(where) if where else ""), params


def build_join_rows(table: str, keys: list, allowed: dict[str, Source]) -> str:
    """The most rows one key value has. Rows with an empty key are left out: a join never matches them."""
    src = _listed(table, allowed)
    if src.metric_view or type(keys) not in (list, tuple) or not 1 <= len(keys) <= 4:
        raise Refused("not a table and its key columns")
    cols = [_col(k) for k in keys]
    return (f"SELECT MAX(`n`) AS `value` FROM (SELECT COUNT(*) AS `n` FROM {quoted(src.name)} WHERE " + " AND ".join(f"{c} IS NOT NULL" for c in cols) +
            f" GROUP BY {', '.join(cols)}) AS `g`")


# ---- reading a question with the configured words only -------------------------------------------
_WINDOWS = {        # the longer wording first: "month to date" is not "this month"
    "today": "today", "yesterday": "yesterday", "wtd": "week to date|wtd", "mtd": "month to date|mtd", "qtd": "quarter to date|qtd", "ytd": "year to date|ytd",
    "this_week": "(?:this|current) week", "this_month": "(?:this|current) month", "this_quarter": "(?:this|current) quarter", "this_year": "(?:this|current) year",
    "last_week": "(?:last|previous|prior) week", "last_month": "(?:last|previous|prior) month", "last_quarter": "(?:last|previous|prior) quarter",
    "last_year": "(?:last|previous|prior) year"}
_SAID = {"wtd": "week to date", "mtd": "month to date", "qtd": "quarter to date", "ytd": "year to date"}
_GRAIN = re.compile(r"\b(?:by|per|each) (day|week|month|quarter|year)\b")
_ALL = re.compile(r"\b(?:overall|in total|altogether|for everyone|across the board)\b")
_FILLER = set("a an the what whats what's is are was were be do does did show me us our my i we you tell give please can could would "
              "how much many of for in on at and about with same figure number value total now then ok thanks".split())
_SYMBOL = re.compile(r"[^\w\s%'\-.,;:?!()\"\u2018\u2019\u201c\u201d]|!(?=[^\s!?])")      # "!= north", "< north", "a / b": it means something, and not that


@dataclass
class Slots:
    metric: Metric | None = None
    window: str | None = None
    segment: tuple | None = None        # (column, value)
    whole: bool = False                 # the person asked for everything, not one segment
    grain: str | None = None
    left: list = field(default_factory=list)        # words nothing accounts for. Any, and the question is not fully read
    unclear: bool = False               # two metrics, two periods or two segments are named


def read(question: str, known: dict[str, Metric]) -> Slots:
    text = " " + re.sub(r"[^\w%'\-]+", " ", (question or "").lower()) + " "
    s, odd = Slots(), _SYMBOL.findall(question or "")

    def take(pattern: str) -> bool:
        nonlocal text
        text, n = re.subn(rf"(?<=\s)(?:{pattern})(?=\s)", " ", text)
        return n > 0
    names = sorted(((w, m) for m in known.values() for w in m.words), key=lambda p: -len(p[0]))
    hits = {m.name: m for w, m in names if take(re.escape(w))}      # the longest name first, so "net revenue" is not also "revenue"
    windows = [t for t, p in _WINDOWS.items() if take(p)]
    grain = _GRAIN.search(text)
    if grain:
        s.grain = grain.group(1)
        text = _GRAIN.sub(" ", text)
    s.whole, text = bool(_ALL.search(text)), _ALL.sub(" ", text)
    pool = hits.values() if hits else known.values()
    segments = {}
    for m in pool:
        for column, values in m.segments.items():
            for v in values:
                if re.search(rf"(?<=\s){re.escape(v.lower())}(?=\s)", text):
                    segments[(column, v)] = v.lower()
    for v in segments.values():
        take(re.escape(v))
    s.metric = next(iter(hits.values())) if len(hits) == 1 else None
    s.window = windows[0] if len(windows) == 1 else None
    s.segment = next(iter(segments)) if len(segments) == 1 else None
    s.unclear = len(hits) > 1 or len(windows) > 1 or len(segments) > 1 or bool(segments and s.whole)
    s.left = [w for w in text.split() if w not in _FILLER] + odd
    return s


def dates(cfg, window: str | None, at: str | None) -> Interval | None:
    """The dates behind a window name, in the configured calendar, as of the time the question was asked."""
    if not window:
        return None
    fiscal, zone = int(cfg.get("calendar.fiscal_year_start_month", 1) or 1), str(cfg.get("calendar.timezone") or "UTC")
    try:
        return periods.window(window, at or util.iso(), None if fiscal == 1 else fiscal, **({} if zone == "UTC" else {"tz": zone}))
    except TypeError:
        return None             # a calendar that cannot work in this time zone: not known


def phrase(metric: Metric, window: str | None, segment: tuple | None) -> str:
    """A full question from the configured words."""
    return " ".join(["What was", metric.words[0], *([_SAID.get(window, window.replace("_", " "))] if window else []), *(["for", segment[1]] if segment else [])]) + "?"


def follow(turns: list[dict], known: dict[str, Metric]) -> tuple[Slots, int]:
    """The last question with what earlier turns had set, and how many turns that took. A question that names its own
    metric starts afresh. If any turn in between cannot be fully read, the follow-up is left as it was asked."""
    last = read(turns[-1].get("question") or "", known)
    if last.metric or last.unclear or last.left or not (last.window or last.segment or last.whole):
        return last, 1
    now = Slots(None, last.window, last.segment, last.whole, last.grain)
    for used, turn in enumerate(reversed(turns[:-1]), 2):
        s = read(turn.get("question") or "", known)
        if s.unclear or s.left:
            break
        now.window = now.window or s.window
        if not now.segment and not now.whole:
            now.segment, now.whole = s.segment, s.whole
        now.grain = now.grain or s.grain
        if s.metric:
            if now.segment and now.segment[1] not in s.metric.segments.get(now.segment[0], []):
                break               # a segment this metric does not have
            now.metric = s.metric
            return now, used
    return last, 1


# ---- a metric view's own definition --------------------------------------------------------------
_CALL = re.compile(r"(sum|avg|min|max|count)\(\s*(distinct\s+)?(?:\w+\.)?`?([A-Za-z_]\w*|\*|1)`?\s*\)", re.I)
_EQUALS = re.compile(r"(?:\w+\.)?`?([A-Za-z_]\w*)`?\s*=\s*(?:'([^'\\]*)'|(-?\d+(?:\.\d+)?))")


@dataclass
class View:
    source: str | None = None
    measures: dict = field(default_factory=dict)        # measure -> (aggregate, column), or None when it is not a plain call
    filters: dict | None = None                         # None: there is a filter and it is not a plain equality
    joins: list | None = None
    unique_keys: dict = field(default_factory=dict)
    words: set = field(default_factory=set)             # every word in it: a column not here cannot touch a figure
    columns: dict = field(default_factory=dict)         # dimension -> the column of `source` it is, or None when it is anything else
    foreign: bool = False                               # a measure or the filter reads a joined table
    already: dict = field(default_factory=dict)         # what its filter keeps, by the names a statement on the view uses: name -> value, or None when that was not read


def call(expr) -> tuple | None:
    """`SUM(amount)` as ("sum", "amount"). Anything richer is None: not known."""
    m = _CALL.fullmatch(expr.strip()) if isinstance(expr, str) else None
    if not m or (m.group(3) in "*1" and m.group(1).lower() != "count") or (m.group(2) and m.group(1).lower() != "count"):
        return None
    return ("count_distinct" if m.group(2) else m.group(1).lower()), "*" if m.group(3) in "*1" else m.group(3)


def equalities(expr) -> dict | None:
    """`a = 'x' AND b = 2` as {a: x, b: 2}. None when it holds anything else."""
    if expr in (None, ""):
        return {}
    out = {}
    for piece in re.split(r"\s+and\s+", str(expr).strip(), flags=re.I):
        m = _EQUALS.fullmatch(piece.strip().strip("()").strip())
        if not m or m.group(1) in out:
            return None
        out[m.group(1)] = m.group(2) if m.group(2) is not None else float(m.group(3)) if "." in m.group(3) else int(m.group(3))
    return out


def view(text: str | None) -> View | None:
    """A metric view's YAML. Its real format is not confirmed (docs/untested.md U44): what does not fit is None."""
    if not isinstance(text, str) or len(text) > 200_000:
        return None
    try:
        doc = yaml.safe_load(re.sub(r"\A\s*\$\$|\$\$\s*\Z", "", text))
    except (yaml.YAMLError, RecursionError, ValueError):
        return None
    if not isinstance(doc, dict) or not is_table(doc.get("source")) or not isinstance(doc.get("measures"), list):
        return None
    v = View(doc["source"], filters=equalities(doc.get("filter")), joins=[], words=set(re.findall(r"\w+", text.lower())))
    listed = [j["name"] for j in doc.get("joins") or [] if isinstance(j, dict) and isinstance(j.get("name"), str)]
    elsewhere = re.compile(rf"\b(?:{'|'.join(map(re.escape, listed))})\.", re.I) if listed else None
    foreign = lambda text: bool(elsewhere and elsewhere.search(str(text or "")))  # noqa: E731
    for m in doc["measures"]:
        if isinstance(m, dict) and is_column(m.get("name")):
            v.measures[m["name"]] = call(m.get("expr"))
            v.foreign = v.foreign or foreign(m.get("expr"))
    v.foreign = v.foreign or foreign(doc.get("filter"))
    uses: dict[str, set] = {}
    for d in doc.get("dimensions") or []:
        if isinstance(d, dict) and is_column(d.get("name")):
            m = re.fullmatch(r"(?:source\.)?`?([A-Za-z_]\w*)`?", str(d.get("expr") or "").strip())
            v.columns[d["name"].lower()] = m.group(1) if m else None
            uses[d["name"].lower()] = {m.group(1).lower()} if m else _names(d.get("expr"))
    v.already = _already(doc.get("filter"), v.filters, v.columns, uses)
    for j in doc.get("joins") or []:
        using = j.get("using") if isinstance(j, dict) else None
        if not (isinstance(j, dict) and is_table(j.get("source")) and isinstance(using, list) and using and all(is_column(c) for c in using)):
            v.joins = None          # a join written another way: the joins as a whole are not known
            break
        v.joins.append({"table": j["source"], "keys": list(using), "on": list(using), "kind": "left"})      # a metric view keeps the rows without a match (U44)
        if isinstance(j.get("rely"), dict) and j["rely"].get("at_most_one_match") is True:
            v.unique_keys[j["source"]] = list(using)
    return v


def _names(expr) -> set:
    """Every word of an expression that may be a column: what is between quotes is not."""
    return set(re.findall(r"\w+", re.sub(r"'[^']*'", " ", str(expr or "").lower()))) - {"source"}


def _already(text, own: dict | None, columns: dict, uses: dict[str, set]) -> dict:
    """What a view's filter keeps, by each name it can be said again under on the view: the dimension that is the filtered
    column, whatever it is called there, and the column itself when no dimension has its name."""
    keeps = {k.lower(): v for k, v in own.items()} if own is not None else dict.fromkeys(sorted(_names(text)))
    out = {name: keeps[columns[name].lower()] if columns[name] else None for name, of in uses.items() if of & set(keeps)}
    return {**{k: v for k, v in keeps.items() if k not in columns}, **out}


# ---- an ontology reply ---------------------------------------------------------------------------
def _first(item: dict, *names):
    return next((item[n] for n in names if item.get(n) not in (None, "")), None)


def certified(structured: dict) -> list[dict]:
    """The certified definitions in an ontology reply, each field checked. The reply's real shape is not confirmed
    (docs/untested.md U24), so a few spellings are accepted and anything that does not fit its type is None."""
    items = _first(structured, "certified_definitions", "definitions")
    out = []
    for i, item in enumerate(items[:20] if isinstance(items, list) else [], 1):
        if not isinstance(item, dict):
            continue
        source, measure = _first(item, "source", "table", "metric_view", "asset"), _first(item, "measure", "measure_column", "expression")
        aggregate = str(_first(item, "aggregate", "aggregation") or "").lower() or None
        plain = call(measure)
        if plain:
            aggregate, measure = plain
        name = _first(item, "id", "name")
        filters = item.get("filters")
        keys = item.get("unique_keys")
        found = {"id": name if is_agent(name) else token(name) or f"definition_{i}", "source": source if is_table(source) else None,
                    "measure": measure if is_column(measure) or measure == "*" else None, "aggregate": aggregate if aggregate in AGGREGATES else None,
                    "owner": group(item.get("owner")), "is_default": _first(item, "is_default", "default") is True,
                    "agent": _first(item, "agent") if is_agent(_first(item, "agent")) else None,
                    "filters": {k: v for k, v in filters.items()} if isinstance(filters, dict) and all(is_column(k) and _plain(v) for k, v in filters.items()) else None,
                    "time_column": _first(item, "time_column", "date_column") if is_column(_first(item, "time_column", "date_column")) else None,
                    "unique_keys": {t: k for t, k in keys.items() if is_table(t) and isinstance(k, list) and k and all(is_column(c) for c in k)} if isinstance(keys, dict) else {}}
        said = {"source": source, "measure": measure, "aggregate": _first(item, "aggregate", "aggregation"), "agent": _first(item, "agent"), "filters": filters}
        found["unread"] = [n for n, v in said.items() if v not in (None, "", [], {}) and found[n] is None]     # said, and not understood: not the same as not said
        out.append(found)
    return out


def definition(d: dict) -> Definition:
    return Definition(d["id"], d["source"], d["measure"], d["aggregate"], d["owner"], d["is_default"])


def _beneath(r: CertifiedRoute, shape: View, own: dict | None) -> CertifiedRoute:
    """The same figure on the table under the view: what the view calls a measure or a dimension as the column it is. What
    is not a plain column there is unknown, and a statement on the table is then neither cleared nor accused for it."""
    how = None if shape.foreign else shape.measures.get(r.measure)
    column = lambda name: shape.columns.get(name.lower(), None if shape.columns else name) if name else None  # noqa: E731
    out = CertifiedRoute(shape.source, how and how[1], how and how[0], r.window, dict(own or {}), r.segment, r.agent, r.joins, r.unique_keys, r.provenance, time_column=column(r.time_column))
    lost = own is None or shape.foreign or "filters" in r.unknown
    for name, value in r.filters.items():
        at = column(name)
        lost = lost or at is None or out.filters.get(at, value) != value
        if at is not None:
            out.filters.setdefault(at, value)
    out.unknown = [n for n in r.unknown if n not in ("source", "measure", "aggregate", "filters")] + ([] if how else ["measure", "aggregate"]) + (["filters"] if lost else [])
    return out


def route(slots: Slots, window: Interval | None, named: list[dict], shape: View | None, listed: dict[str, Source] | None = None) -> CertifiedRoute | None:
    """One route from the configured metric, the ontology's default definition and the metric view behind it. Where two of
    them disagree, or one says something that cannot be read, the field is unknown; nothing is preferred by guess.

    `filters` are the conditions a statement on `source` has to carry. What a metric view applies by itself is not among
    them: it is in `already`, and in `on_base`, where a statement on the table underneath has to carry it."""
    m = slots.metric
    default = named[0] if len(named) == 1 else next((d for d in named if d["is_default"]), None) if sum(d["is_default"] for d in named) == 1 else None
    if m is None and default is None:
        return None
    if named and default is None:
        return None                     # several certified definitions and none is the default: there is no one route

    def agree(a, b):
        return a if b is None or (a is not None and str(a).lower() == str(b).lower()) else b if a is None else None
    d = default or {}
    r = CertifiedRoute(agree(m and m.source, d.get("source")), agree(m and m.measure, d.get("measure")), agree(m and m.aggregate, d.get("aggregate")), window,
                       agent=agree(m and m.agent, d.get("agent")), unique_keys=dict(d.get("unique_keys") or {}))
    r.provenance = "+".join(p for p, on in (("configured", m), ("ontology", default), ("metric_view", shape)) if on)
    known, clash = d.get("filters") is not None or shape is not None, set()         # the view adds its own whether or not this can read them
    r.already = dict(shape.already) if shape else {}
    r.segment = slots.segment[1] if slots.segment else None
    for part in (d.get("filters"), dict([slots.segment]) if slots.segment else None):
        for k, v in ((k.lower(), v) for k, v in (part or {}).items()):
            clash |= {k} if r.filters.setdefault(k, v) != v else set()
    clash |= {k for k, v in r.filters.items() if r.already.get(k) not in (None, v)}
    r.filters = {k: v for k, v in r.filters.items() if k not in clash and (r.already.get(k) != v or slots.segment and k == slots.segment[0].lower())}
    joins_known = False
    if shape:
        r.joins, joins_known = list(shape.joins or []), shape.joins is not None
        r.unique_keys = {**shape.unique_keys, **r.unique_keys}
    r.time_column = agree(m and m.time, d.get("time_column"))
    for t in (r.source, shape and shape.source, *(j["table"] for j in r.joins)):
        if t and (keys := (listed or {}).get(t.lower())) and keys.keys:
            r.unique_keys.setdefault(t, list(keys.keys))
    r.unknown = [n for n, missing in (("source", not r.source), ("measure", not r.measure), ("aggregate", not r.aggregate), ("window", window is None),
                                      ("filters", not known or bool(clash) or slots.unclear or bool(slots.left)), ("joins", not joins_known), ("agent", not r.agent)) if missing or n in d.get("unread", ())]
    if shape and shape.source and r.source:
        r.base, r.on_base = shape.source, _beneath(r, shape, None if shape.filters is None or clash else {k.lower(): v for k, v in shape.filters.items()})
    return r
