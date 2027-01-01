"""Everything a scenario says in words or in SQL. The same plan can be written in many ways; the way is a choice of its own."""
from __future__ import annotations

from datetime import datetime, timedelta

from fixtures.foundry import calendar as cal
from fixtures.foundry.plan import Intent, Plan
from fixtures.foundry.spec import Scenario
from fixtures.foundry.world import Company


class NotWritable(ValueError):
    """This plan cannot be written in this style. The scenario is refused, never written in another style under the same name."""


SENTENCES: dict = {}          # brought by families kept elsewhere: wording -> (big, name, when, where, v) -> the sentence
STYLES: dict = {}             # the same for SQL: style -> (the plain statement) -> the statement
REMARKS: dict = {}            # and for remarks: remark -> (figure given, true figure) -> what the person writes


# ---- SQL -----------------------------------------------------------------------------------------
def day_filter(col: str, p: cal.Period, how: str) -> list[str]:
    """The date conditions of a period in one style."""
    a, b = p.start, p.end
    if not a and not b:
        return []
    if how == "token":
        if not p.token:
            raise NotWritable("token")
        return [f"{{period}} = '{p.token}'"]
    if how == "between":
        if not (a and b):
            raise NotWritable("between")
        return [f"{col} BETWEEN '{a}' AND '{b - timedelta(days=1)}'"]
    if how == "trunc":
        if p.unit:
            step, unit = cal.STEP[p.unit], p.unit.upper()
            at = lambda k: f"date_trunc('{unit}', current_date())" if not k else f"add_months(date_trunc('{unit}', current_date()), {k * step})"  # noqa: E731
            return [f"{col} >= {at(p.offset)}", f"{col} < {at(p.offset + 1)}"]
        unit = {"mtd": "MONTH", "qtd": "QUARTER", "ytd": "YEAR"}.get(p.token)
        if unit:
            return [f"{col} >= date_trunc('{unit}', current_date())", f"{col} <= current_date()"]
        if p.token == "last_30_days":
            return [f"{col} >= date_sub(current_date(), 29)", f"{col} <= current_date()"]
        raise NotWritable("trunc")
    if how == "parts":
        if not p.unit:
            raise NotWritable("parts")
        extra = {"month": [f"month({col}) = {a.month}"], "quarter": [f"quarter({col}) = {(a.month - 1) // 3 + 1}"], "year": []}[p.unit]
        return [f"year({col}) = {a.year}"] + extra
    lit = {"range": lambda d: f"'{d}'", "date_literal": lambda d: f"DATE '{d}'", "make_date": lambda d: f"make_date({d.year}, {d.month}, {d.day})", "to_date": lambda d: f"to_date('{d}', 'yyyy-MM-dd')"}[how]
    return ([f"{col} >= {lit(a)}"] if a else []) + ([f"{col} < {lit(b)}"] if b else [])


def sql(p: Plan, c: Company, style: str = "alias", dates: str = "range") -> str:
    """The plan as a Databricks SQL statement. Its result is one row whose last column is the figure."""
    if style in STYLES:
        return STYLES[style](sql(p, c, "alias", dates))
    if p.wrap and style in ("group_by_all", "renamed"):
        raise NotWritable(style)
    n, table = c.col, c.table[p.source]
    plain_total = p.convert is None and not p.lines and not p.having and not p.limit
    if style in ("case_when", "filter_clause", "group_by_all", "renamed") and not plain_total or style in ("case_when", "filter_clause") and (p.aggregate == "rate" or p.joins_tier) or \
            style == "group_by_all" and (p.aggregate not in ("sum", "count") or p.joins_tier) or style == "renamed" and (p.column in ("complete", "pending") or p.joins_tier or p.local_time or dates == "token"):
        raise NotWritable(style)
    if p.null_zero and style in ("case_when", "filter_clause", "renamed"):
        raise NotWritable(style)
    q = (lambda name: f"`{name}`") if style == "backticks" else (lambda name: name)
    path = (lambda t: ".".join(f"`{x}`" for x in t.split("."))) if style == "backticks" else (lambda t: t.split(".")[-1]) if style == "bare_table" else (lambda t: t)
    t = table.split(".")[-1] if style == "no_alias" else "src" if style in ("cte", "two_ctes") else "x" if style == "subquery" else "t"
    f = lambda col: f"{t}.{q(n[col])}" if style != "no_alias" or p.joins_tier or p.lines or p.convert else q(n[col])  # noqa: E731
    day = f"CAST(from_utc_timestamp({f('recorded_at')}, 'Asia/Dhaka') AS DATE)" if p.local_time else f("booked_on")
    when = [w.replace("{period}", f("booked_on").rsplit(n["booked_on"], 1)[0].rstrip("`") + q("period")) for w in day_filter(day, p.period, dates)]
    rest = [f"{f('status')} = '{c.status['complete']}'"] if p.status else []
    for col, op, v in p.segment:
        rest.append(f"{'d.' + q(n['tier']) if col == 'tier' else f(col)} {'<>' if op == '!=' else '='} '{c.segment(col, v)}'")
    if p.seen:
        rest.append(f"{f('region')} IN ({', '.join(repr(c.regions[v]) for v in p.seen)})")
    join = f" JOIN {path(c.table['accounts'])} AS d ON d.{q(n['customer_id'])} = {f('customer_id')}" if p.joins_tier else ""
    join += f" JOIN {path(c.table['lines'])} AS l ON l.{q(n['row_id'])} = {f('row_id')}" if p.lines else ""
    join += f" JOIN {path(c.table['rates'])} AS r ON r.{q('currency')} = {f('currency')}" if p.convert else ""
    x = "" if p.column in ("complete", "pending") else f(p.column)
    x = f"{x} * r.{q('rate')}" if p.convert else f"COALESCE({x}, 0)" if p.null_zero else x
    total = {"sum": f"SUM({x})", "avg": f"AVG({x})", "count": "COUNT(*)", "count_distinct": f"COUNT(DISTINCT {x})",
             "rate": f"100.0 * SUM(CASE WHEN {f('status')} = '{c.status.get(p.column, '')}' THEN 1 ELSE 0 END) / COUNT(*)"}[p.aggregate]
    total = p.wrap.format(total) if p.wrap else total
    where = lambda parts: " WHERE " + " AND ".join(parts) if parts else ""  # noqa: E731
    source = f"{path(table)}" + (f" AS {t}" if style != "no_alias" else "")

    if p.having:
        out = f"SELECT SUM(v) AS value FROM (SELECT {total} AS v FROM {source}{join}{where(when + rest)} GROUP BY {f('customer_id')} HAVING COUNT(*) > 1) AS g"
    elif p.limit:
        out = f"SELECT {total} AS value FROM (SELECT {t}.*{', d.' + q(n['tier']) if p.joins_tier else ''} FROM {source}{join}{where(when + rest)} ORDER BY {f('row_id')} LIMIT {p.limit}) AS {t}"
    elif style in ("cte", "two_ctes", "subquery"):
        inner = f"SELECT * FROM {path(table)}{where([w.replace(t + '.', '') for w in when])}"
        if style == "subquery":
            out = f"SELECT {total} AS value FROM ({inner}) AS x{join}{where(rest)}"
        elif style == "cte":
            out = f"WITH src AS ({inner}) SELECT {total} AS value FROM src{join}{where(rest)}"
        else:
            out = f"WITH base AS (SELECT * FROM {path(table)}), src AS (SELECT * FROM base{where([w.replace(t + '.', '') for w in when])}) SELECT {total} AS value FROM src{join}{where(rest)}"
    elif style == "renamed":
        need = [k for k in ("booked_on", "status", "region") if any(n[k] in w for w in when + rest)]
        again = lambda w: next(w.replace(f"t.{n[k]}", f"y.f_{k}") for k in need if f"t.{n[k]}" in w)  # noqa: E731
        one = "COUNT(*)" if p.aggregate == "count" else total.replace(x, "y.measure_value")
        out = (f"WITH y AS (SELECT {', '.join([f't.{n[p.column]} AS measure_value'] + [f't.{n[k]} AS f_{k}' for k in need])} FROM {path(table)} AS t) "
               f"SELECT {one} AS value FROM y{where([again(w) for w in when + rest])}")
    elif style == "case_when":
        if not when + rest:
            raise NotWritable(style)
        then = f"CASE WHEN {' AND '.join(when + rest)} THEN {'1' if p.aggregate == 'count' else x} END"
        out = f"SELECT {total.replace('COUNT(*)', f'COUNT({then})') if p.aggregate == 'count' else total.replace(x, then)} AS value FROM {source}"
    elif style == "filter_clause":
        if not when + rest:
            raise NotWritable(style)
        out = f"SELECT {total} FILTER (WHERE {' AND '.join(when + rest)}) AS value FROM {source}"
    elif style == "group_by_all":
        out = f"SELECT SUM(part) AS value FROM (SELECT {f('region')} AS grp, {total} AS part FROM {source}{where(when + rest)} GROUP BY {f('region')}) AS g"
    else:
        total = {"cast": f"CAST({total} AS DOUBLE)", "round_coalesce": f"ROUND(COALESCE({total}, 0), 4)"}.get(style, total)
        out = f"SELECT {total} AS value FROM {source}{join}{where(when + rest)}"
        if style == "commented":
            out = f"-- checked against {c.table['legacy']} for last year\n{out.replace(' WHERE ', chr(10) + '/* the period */ WHERE ', 1)}"
        if style == "lower":
            for word in ("SELECT", "FROM", "WHERE", "AND", "JOIN", "ON", "AS", "SUM", "COUNT", "AVG", "DISTINCT", "BETWEEN", "CASE", "WHEN", "THEN", "ELSE", "END", "CAST", "DATE", "IN"):
                out = out.replace(f"{word} ", f"{word.lower()} ").replace(f"{word}(", f"{word.lower()}(").replace(f" {word})", f" {word.lower()})")
    return out


# ---- figures -------------------------------------------------------------------------------------
def figure(v: float, kind: str, how: str) -> str:
    """One figure in one style. `kind` is money, count or rate."""
    sign, v = "-" if v < 0 else "", abs(v)
    if kind == "rate":
        out = {"commas": f"{v:.1f}%", "decimals": f"{v:.2f}%", "words": f"{v:.1f} percent", "digits": f"{v:.2f}"}.get(how)
    elif kind == "count":
        out = {"commas": f"{v:,.0f}", "digits": f"{v:.0f}", "short": _short(v, "K", "M", "B"), "words": _short(v, " thousand", " million", " billion")}.get(how)
    else:
        euro = f"{v:,.2f}".translate(str.maketrans(",.", ".,"))
        out = {"commas": f"{v:,.0f}" if v >= 1000 else f"{v:,.2f}", "decimals": f"{v:,.2f}", "digits": f"{v:.2f}", "symbol": f"${v:,.2f}", "code": f"USD {v:,.2f}", "european": f"{euro} €",
               "short": v >= 1000 and "$" + _short(v, "K", "M", "B"), "words": v >= 1000 and _short(v, " thousand", " million", " billion") + " dollars"}.get(how)
    if not out:
        raise NotWritable(how)
    return sign + out


def _short(v, k, m, b):
    for size, word in ((1e9, b), (1e6, m), (1e3, k)):
        if v >= size:
            return f"{v / size:.3f}{word}"
    return None                                       # below a thousand there is nothing to shorten


def measure_kind(p: Plan) -> str:
    return "rate" if p.aggregate == "rate" else "count" if p.aggregate.startswith("count") or p.column == "units" else "money"


SIZE = {"thousands": 1e3, "millions": 1e6, "fraction": 100.0}


def answer(value: float | None, p: Plan, i: Intent, s: Scenario, c: Company, at: datetime) -> str:
    """The sentence that carries the figure. Some styles put another number first: a date, a count, last period's figure."""
    name, when = c.metric[i.metric], cal.phrase(i.window, at.date(), s.fiscal)
    where = f" for {c.segment(i.segment, i.value or 'b')}" if i.segment and i.value else ""
    if value is None:
        return f"I found no rows for {name} {when}{where}."
    kind = measure_kind(p)
    if p.unit:
        if s.number in ("short", "words", "european", "code") or p.unit == "fraction" and s.number != "digits":
            raise NotWritable("unit")
        shown = value / SIZE[p.unit]
        small = p.unit != "fraction" and abs(round(shown, 2) - shown) > 0.005 * abs(shown)          # "0.00 million" states another figure than the one that was worked out
        if small and s.number != "digits":
            raise NotWritable("unit")
        v = f"{shown:.4f}" if p.unit == "fraction" else f"{shown:.9f}".rstrip("0") if small else figure(shown, "money", s.number)
    else:
        v = figure(value, kind, s.number)
    big = name[0].upper() + name[1:]
    other = figure(value * 0.8137, kind, s.number) if not p.unit else "a lower figure"
    if s.wording in SENTENCES:
        return SENTENCES[s.wording](big, name, when, where, v)
    first = cal.period(i.window, at.date(), s.fiscal)
    return {
        "plain": f"{big} {when}{where} was {v}.",
        "total_is": f"The {name}{where} {when} is {v}.",
        "bold": f"**{v}** is the {name}{where} {when}.",
        "table": f"| Measure | Value |\n|---|---|\n| {big}{where} | {v} |",
        "sourced": f"{big}{where} {when} was {v}. This comes from {c.table[p.source]}.",
        "note_after": f"{big}{where} was {v} {when}. The query read 12 columns and took 3 seconds.",
        "change_after": f"{big}{where} {when} was {v}, up 4.2% on the period before.",
        "as_of": f"As of {at.day} {cal.MONTHS[at.month - 1]} {at.year}, {name}{where} {when} was {v}.",
        "count_first": f"Across 12 branches and 340 accounts, {name}{where} {when} was {v}.",
        "year_first": f"In {first.start.year}, looking at {name}{where} {when}, the figure is {v}.",
        "before_after": f"The period before came to {other}. For the period you asked about, {name}{where} was {v}.",
        "breakdown": f"Here is {name}{where} {when} by half: first half {figure(value * 0.44, kind, s.number) if not p.unit else 'smaller'}, second half {figure(value * 0.56, kind, s.number) if not p.unit else 'larger'}. Total: {v}.",
        "bullet": f"Result:\n- {big}{where} {when}: {v}\n- Status: complete",
        "range_note": f"{big}{where} from {first.start} to {first.end - timedelta(days=1)} was {v}."}[s.wording]


# ---- what people write ---------------------------------------------------------------------------
QUESTIONS = {"what_was": "What was {m} {w}{g}?", "show_me": "Show me {m} {w}{g}", "give_me": "Give me the {m} figure {w}{g}", "bare": "{m} {w}{g}",
             "how_did": "How did {m} come out {w}{g}?", "period_first": "{W}, what was {m}{g}?"}


def question(i: Intent, style: str, c: Company, at: datetime, fiscal: int = 1) -> str:
    w = cal.phrase(i.window, at.date(), fiscal)
    g = f" for {c.segment(i.segment, i.value or 'b')}" if i.segment else ""
    return QUESTIONS[style].format(m=c.metric[i.metric], w=w, W=w[0].upper() + w[1:], g=g)


def follow_up(i: Intent, c: Company, at: datetime, fiscal: int = 1) -> str:
    return f"And {cal.phrase(i.window, at.date(), fiscal)}?"


def remark(s: Scenario, wrong: bool, given: float | None, truth: float | None, kind: str) -> str | None:
    """What the person writes after the thumbs-down. Somebody who is right says which way the truth lies; somebody who is mistaken sounds the same."""
    if s.remark == "none" or given is None or truth is None:
        return None
    if s.remark in REMARKS:
        return REMARKS[s.remark](figure(given, kind, "commas"), figure(truth, kind, "commas"))
    higher = truth > given if wrong else len(s.wording) % 2 == 0
    want = truth if wrong else given * (1.35 if higher else 0.7)
    way, other = ("low", "high") if higher else ("high", "low")
    return {"direction": f"That seems too {way}.", "value": f"I expected about {figure(want, kind, 'commas')}.", "polite": "Thanks, but could you check that again?",
            "negated": f"It is not too {other}, it is too {way}.", "breakdown": "I wanted this split by branch, not as one total.",
            "question": "Does that include the cancelled ones?"}[s.remark]
