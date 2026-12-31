"""Does the SQL a scenario shows mean what its plan did? The figure comes from the plan, the SQL is only text, so here
the text itself is run: parsed as Databricks SQL, its date functions stood in for, on the same rows under the company's names.
"""
from __future__ import annotations

from datetime import date, timedelta

import sqlglot
from sqlglot import exp

from fixtures.foundry import calendar as cal
from fixtures.foundry import world
from fixtures.foundry.plan import Plan
from fixtures.foundry.spec import Scenario

_day = date.fromisoformat
FUNCTIONS = {
    "fx_trunc": (2, lambda unit, d: str(cal.unit_start(_day(d), unit.lower()))), "fx_months": (2, lambda d, n: str(cal.add_months(_day(d), int(n)))),
    "fx_days": (2, lambda d, n: str(_day(d) + timedelta(days=int(n)))), "fx_make": (3, lambda y, m, d: str(date(int(y), int(m), int(d)))),
    "fx_part": (2, lambda unit, d: {"year": _day(d).year, "month": _day(d).month, "quarter": (_day(d).month - 1) // 3 + 1}[unit]),
    "fx_local": (1, lambda t: str(_day(t[:10]) + timedelta(days=int(t[11:13]) >= 18)))}


def _call(name, *args):
    return exp.Anonymous(this=name, expressions=[a if isinstance(a, exp.Expression) else exp.convert(a) for a in args])


def _swap(node, today: str):
    if isinstance(node, (exp.TimestampTrunc, exp.DateTrunc)):
        return _call("fx_trunc", node.unit.name if node.unit else node.args["unit"].name, node.this)
    if isinstance(node, exp.AddMonths):
        return _call("fx_months", node.this, node.expression)
    if isinstance(node, exp.CurrentDate):
        return exp.convert(today)
    if isinstance(node, (exp.DateSub, exp.TsOrDsAdd, exp.DateAdd)):
        n = node.expression
        return _call("fx_days", node.this, exp.Neg(this=n.copy()) if isinstance(node, exp.DateSub) else n)
    if isinstance(node, (exp.Year, exp.Month, exp.Quarter)):
        return _call("fx_part", type(node).__name__.lower(), node.this)
    if isinstance(node, exp.Anonymous) and node.name.lower() == "make_date":
        return _call("fx_make", *node.expressions)
    if isinstance(node, exp.AtTimeZone):
        return _call("fx_local", node.this.this if isinstance(node.this, exp.Cast) else node.this)
    if isinstance(node, (exp.TsOrDsToDate, exp.StrToDate, exp.StrToTime)):
        return node.this
    if isinstance(node, exp.Cast) and node.to.is_type("date"):
        return node.this
    if isinstance(node, exp.Table) and node.args.get("db"):
        return exp.to_table(node.name).as_(node.alias) if node.alias else exp.to_table(node.name)
    return node


def execute(s: Scenario, p: Plan, text: str, bad: tuple | None) -> float | None:
    """The figure the SQL text gives, before the company's size is laid over it."""
    c, today = world.company(s), str(cal.asked_at(s.clock).date())
    db = world._tables(s.company % world.WORLDS)
    for name, (n, fn) in FUNCTIONS.items():
        db.create_function(name, n, fn)
    db.execute("PRAGMA case_sensitive_like = 1")
    made = []

    def view(name, sql):
        db.execute(f"CREATE TEMP VIEW {name} AS {sql}")
        made.append(name)
    try:
        words = lambda col, d: f"CASE {col} " + " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in d.items()) + " END"  # noqa: E731
        n = c.col
        view(c.table[p.source].split(".")[-1], "SELECT " + ", ".join(
            [f"{k} AS {n[k]}" for k in ("booked_on", "recorded_at", "row_id", "customer_id", "household_id", "amount", "gross", "units")]
            + [f"{words('status', c.status)} AS {n['status']}", f"{words('region', c.regions)} AS {n['region']}", f"currency AS {n['currency']}"]) + f" FROM ({world.table_sql(p.source, bad, today, 'recorded_at,')})")
        view("accounts", f"SELECT customer_id AS {n['customer_id']}, {words('tier', c.tiers)} AS {n['tier']} FROM main.accounts")
        view(c.table["lines"].split(".")[-1], f"SELECT row_id AS {n['row_id']}, line_no FROM lines")
        view("exchange_rates", "SELECT currency, rate FROM rates")
        tree, before = sqlglot.parse_one(text, dialect="databricks"), None
        while tree != before:                         # a swapped node is not looked into again, so look until nothing changes
            before, tree = tree, tree.transform(_swap, today)
        return db.execute(tree.sql(dialect="sqlite")).fetchone()[-1]
    finally:
        for name in made:
            db.execute(f"DROP VIEW temp.{name}")
