"""An executable company. Small SQLite tables hold its rows, and every figure in a scenario is a query that was run.

The rows, the shape of the tables and the faults in them are invented. A company's names and the size of its amounts
are laid over the same rows, so they cannot change what is true.
"""
from __future__ import annotations

import random
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache

from fixtures.foundry import calendar as cal
from fixtures.foundry.plan import Plan
from fixtures.foundry.spec import DATA, Scenario

FIRST, LAST = date(2022, 9, 1), date(2025, 9, 30)     # two months past the last question: a case may be worked a month later
RATES = {"USD": 1.0, "EUR": 1.9, "JPY": 1.4}          # invented, and all on one side of one so that a missing conversion always shows
WORLDS = 6                                            # sets of rows; a company takes one of them
SHARE = {"quarter": 0.25, "half": 0.5, "most": 0.8}

DOMAINS = "logistics retail energy banking insurance travel farming telecom schooling housing printing catering".split()
THINGS = "shipment invoice ticket booking parcel pledge meter lesson contract refill permit rental".split()
KEEPERS = "revenue_ops trading supply_desk planning service_desk controlling".split()
REGION_SETS = (("north", "west", "south", "east"), ("alpine", "coastal", "inland", "island"), ("zone1", "zone2", "zone3", "zone4"), ("upper", "lower", "middle", "outer"))
TIER_SETS = (("gold", "silver", "bronze"), ("large", "medium", "small"), ("online", "store", "partner"))
COLUMNS = (  # canonical name -> what this company calls it, by column style
    {"booked_on": "booked_on", "recorded_at": "recorded_at", "row_id": "{t}_id", "customer_id": "customer_id", "household_id": "household_id", "amount": "net_amount", "gross": "gross_amount",
     "units": "unit_count", "status": "status", "currency": "currency", "region": "region", "tier": "tier"},
    {"booked_on": "posting_date", "recorded_at": "created_ts", "row_id": "{t}_key", "customer_id": "account_id", "household_id": "parent_account_id", "amount": "amt_net", "gross": "amt_gross",
     "units": "qty", "status": "state", "currency": "ccy", "region": "territory", "tier": "account_class"},
    {"booked_on": "event_date", "recorded_at": "event_time", "row_id": "{t}_no", "customer_id": "client_no", "household_id": "group_no", "amount": "value_net", "gross": "value_gross",
     "units": "pieces", "status": "stage", "currency": "currency_code", "region": "area", "tier": "client_type"})
STATUS_WORDS = (("complete", "pending", "cancelled"), ("CLOSED", "OPEN", "VOID"), ("settled", "waiting", "dropped"))


@dataclass(frozen=True)
class Company:
    """The names one company uses. Nothing here is counted, and nothing here can change a verdict."""
    n: int
    scale: float

    def __post_init__(self):
        n, put = self.n, lambda k, v: object.__setattr__(self, k, v)
        dom, thing = DOMAINS[n % 12], THINGS[(n * 5 + n // 12) % 12]
        put("domain", dom)
        put("thing", thing)
        put("catalog", ("main", "prod", "lake")[n % 3])
        put("owner", KEEPERS[n % 6])
        put("col", {k: v.format(t=thing) for k, v in COLUMNS[n % 3].items()})
        put("status", dict(zip(("complete", "pending", "cancelled"), STATUS_WORDS[n // 2 % 3])))
        put("regions", dict(zip("abcd", REGION_SETS[n // 3 % 4])))
        put("tiers", dict(zip("xyz", TIER_SETS[n // 5 % 3])))
        put("agent", f"agent:{dom}_genie")
        put("other_agent", f"agent:{KEEPERS[(n + 3) % 6]}_genie")
        put("table", {"certified": f"{self.catalog}.{dom}.{thing}s_certified", "legacy": f"{self.catalog}.{dom}.{thing}s_legacy", "sandbox": f"{self.catalog}.sandbox.{thing}s_copy",
                      "snapshot": f"{self.catalog}.{dom}.{thing}s_snapshot", "raw": f"{self.catalog}.landing.{thing}_events", "desk": f"{self.catalog}.{KEEPERS[(n + 3) % 6]}.{thing}_summary",
                      "accounts": f"{self.catalog}.{dom}.accounts", "lines": f"{self.catalog}.{dom}.{thing}_lines", "rates": f"{self.catalog}.reference.exchange_rates",
                      "up_1": f"{self.catalog}.landing.{thing}_events", "up_2": f"{self.catalog}.landing.{thing}_feed", "up_3": f"{self.catalog}.landing.{thing}_export",
                      "side": f"{self.catalog}.{dom}.{thing}_notes", "unrelated": f"{self.catalog}.facilities.desk_plan"})
        t = thing
        put("metric", {"net_amount": f"net {t} value", "gross_amount": f"gross {t} value", "row_count": f"completed {t}s", "unit_count": f"{t} pieces", "customers": f"active {t} accounts",
                       "households": f"active {t} groups", "avg_amount": f"average {t} value", "avg_gross": f"average gross {t} value", "completion": f"{t} completion rate",
                       "pending_share": f"{t} pending rate", None: f"{t} value"})
        put("token", {k: v.replace(" ", "_") for k, v in self.metric.items()})

    def segment(self, column: str, value: str) -> str:
        return (self.regions if column == "region" else self.tiers)[value]


def said(c: Company, p: Plan, raw: float | None) -> float | None:
    """The figure as this company counts it: each invented row stands for many real ones."""
    if raw is None:
        return None
    if p.aggregate == "rate":
        return round(raw, 4)
    if p.aggregate in ("min", "max") and p.column == "units":
        return float(raw)
    if p.aggregate in ("avg", "min", "max"):            # of one row, not of the many it stands for
        return round(raw * c.scale / 7, 2)
    many = 100 + 7 * (c.n % 9)
    return float(round(raw * many)) if p.aggregate.startswith("count") or p.column == "units" else round(raw * many * c.scale, 2)


def company(s: Scenario) -> Company:
    return Company(s.company, (1.0, 7.3, 41.0, 260.0, 3900.0)[s.scale % 5])


@lru_cache(maxsize=WORLDS)
def _tables(which: int) -> sqlite3.Connection:
    """One set of rows: a fact table with a key, its lines (one to many), its accounts (many to one), rates and a fiscal calendar."""
    r = random.Random(1000 + which)
    db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
    db.executescript("CREATE TABLE fact (row_id INTEGER PRIMARY KEY, booked_on TEXT, local_on TEXT, recorded_at TEXT, customer_id INTEGER, household_id INTEGER, region TEXT, amount REAL, gross REAL,"
                     " units INTEGER, status TEXT, currency TEXT);"
                     "CREATE TABLE accounts (customer_id INTEGER PRIMARY KEY, tier TEXT, country TEXT);"
                     "CREATE TABLE lines (row_id INTEGER, line_no INTEGER, PRIMARY KEY (row_id, line_no));"
                     "CREATE TABLE rates (currency TEXT PRIMARY KEY, rate REAL);"
                     "CREATE TABLE fiscal_calendar (day TEXT PRIMARY KEY, first_month INTEGER, label TEXT);")
    customers = [(c, "xyz"[min(2, int(r.random() * 3.6))], r.choice(("AA", "BB", None))) for c in range(1, 241)]
    db.executemany("INSERT INTO accounts VALUES (?,?,?)", customers)
    db.executemany("INSERT INTO rates VALUES (?,?)", list(RATES.items()))
    facts, lines, day, n, level, done, live = [], [], FIRST, 0, 1.0, 0.6, customers
    while day <= LAST:
        if day.day == 1:                              # every month has its own level, mix and set of active accounts
            level, done = r.uniform(0.6, 1.7), r.uniform(0.35, 0.85)
            live = r.sample(customers, r.randint(45, 170))
        tomorrow = day + timedelta(days=1)
        busy = 14 if tomorrow.day == 1 else 0         # work is closed off late on the last evening of a month
        for k in range(r.choice((2, 3, 4)) + busy):
            n += 1
            cust = r.choice(live)[0]
            late = k >= 4 and busy
            hour = r.randint(18, 23) if late else r.randint(7, 17)
            region = "aabbbccdd"[int(r.random() * 9)]
            amount = round(level * r.lognormvariate(6.0, 0.55) * {"a": 1.0, "b": 0.75, "c": 1.35, "d": 0.6}[region], 2)
            status = "complete" if r.random() < done else r.choice(("pending", "pending", "cancelled"))
            facts.append((n, day.isoformat(), (tomorrow if hour >= 18 else day).isoformat(), f"{day}T{hour:02d}:{r.randint(0, 59):02d}:00", cust, (cust * 7) % 97, region,
                          None if r.random() < 0.12 else amount, round(amount * r.uniform(1.15, 1.7), 2), r.randint(1, 9), status, r.choices(("USD", "EUR", "JPY"), (5, 3, 2))[0]))
            lines += [(n, j) for j in range(1, r.choice((1, 2, 2, 3, 4)) + 1)]
        day = tomorrow
    db.executemany(f"INSERT INTO fact VALUES ({','.join('?' * 12)})", facts)
    db.executemany("INSERT INTO lines VALUES (?,?)", lines)
    db.executemany("INSERT INTO fiscal_calendar VALUES (?,?,?)", [((FIRST + timedelta(days=i)).isoformat(), 7, cal.fiscal_label(FIRST + timedelta(days=i), 7)) for i in range((LAST - FIRST).days + 1)])
    db.execute("CREATE INDEX by_day ON fact (booked_on)")
    return db


COPIES = {  # what each copy of the certified table holds instead: (which rows, amount expression)
    "certified": ("1=1", "amount"), "legacy": ("row_id % 5 <> 0", "amount * 1.12"), "sandbox": ("row_id % 5 < 2", "amount"), "snapshot": ("row_id % 7 < 5", "amount"),
    "raw": ("1=1", "amount"), "desk": ("row_id % 11 <> 0", "amount * 0.8")}


ROWS: dict = {}      # data faults brought by families kept elsewhere: kind -> (hit, conditions, amount, gross) -> the last three with the fault in them


def table_sql(source: str, bad: tuple | None, today: str, more: str = "") -> str:
    """The rows of one table as they stood. `bad` is a data fault as (kind, first day hit, day after the last one hit), or None for a sound table."""
    rows, amount = COPIES[source]
    keep, gross = [rows, f"booked_on <= '{today}'"], amount.replace("amount", "gross")
    hit = "0"
    if bad:
        kind, a, b = bad
        hit = f"(booked_on >= '{a}' AND booked_on < '{b}')"
        if kind in ("stale", "upstream_stale"):
            keep.append(f"booked_on < '{a}'")
        elif kind == "partial":
            keep.append(f"NOT ({hit} AND row_id % 4 <> 0)")
        elif kind == "nulls":
            amount, gross = (f"CASE WHEN {hit} AND row_id % 4 <> 0 THEN NULL ELSE {x} END" for x in (amount, gross))
        elif kind == "units_changed":
            amount, gross = (f"CASE WHEN {hit} THEN 100 * {x} ELSE {x} END" for x in (amount, gross))
        elif kind in ROWS:
            keep, amount, gross = ROWS[kind](hit, keep, amount, gross)
    cols = f"row_id, booked_on, {more} local_on, customer_id, household_id, region, {amount} AS amount, {gross} AS gross, units, status, currency"
    where = " AND ".join(keep)
    base = f"SELECT {cols} FROM fact WHERE {where}"
    if source == "raw":                               # the landing table holds late corrections as extra rows
        base += f" UNION ALL SELECT {cols} FROM fact WHERE {where} AND row_id % 3 = 0"
    if bad and bad[0] == "duplicates":
        base += f" UNION ALL SELECT {cols} FROM fact WHERE {where} AND {hit}"
    return base


@lru_cache(maxsize=200_000)
def run(which: int, p: Plan, bad: tuple | None, today: str) -> float | None:
    """Run one plan on one set of rows."""
    base = table_sql(p.source, bad, today)
    day = "local_on" if p.local_time else "booked_on"
    cond = [f"f.{day} >= '{p.period.start}'"] if p.period.start else []
    cond += [f"f.{day} < '{p.period.end}'"] if p.period.end else []
    cond += ["f.status = 'complete'"] if p.status else []
    cond += [f"{'d' if c == 'tier' else 'f'}.{c} " + ("IS NULL" if v is None else f"IN ({', '.join(repr(x) for x in v)})" if isinstance(v, tuple) else f"{op} '{v}'") for c, op, v in p.segment]
    cond += [f"f.region IN ({', '.join(repr(x) for x in p.seen)})"] if p.seen else []
    source = f"({base}) f"
    if p.joins_tier:
        source += " JOIN accounts d ON d.customer_id = f.customer_id"
    if p.lines:
        source += " JOIN lines l ON l.row_id = f.row_id"
    rate = "(SELECT rate FROM rates r WHERE r.currency = f.currency)" if p.convert else "1.0"
    x = f"f.{p.column} * {rate}"
    if p.null_zero:
        x = f"COALESCE({x}, 0)"
    total = {"sum": f"SUM({x})", "avg": f"AVG({x})", "min": f"MIN({x})", "max": f"MAX({x})", "count": "COUNT(*)", "count_distinct": f"COUNT(DISTINCT f.{p.column})",
             "rate": f"100.0 * SUM(CASE WHEN f.status = '{p.column}' THEN 1 ELSE 0 END) / COUNT(*)"}[p.aggregate]
    if p.wrap:
        total = p.wrap.format(total)
    where = " WHERE " + " AND ".join(cond) if cond else ""
    if p.having:
        sql = f"SELECT SUM(v) FROM (SELECT {total} AS v FROM {source}{where} GROUP BY f.customer_id HAVING COUNT(*) > 1)"
    elif p.limit:
        inner = f"SELECT f.* {', d.tier' if p.joins_tier else ''} FROM {source}{where} ORDER BY f.row_id LIMIT {p.limit}"
        sql = f"SELECT {total} FROM ({inner}) f"
    else:
        sql = f"SELECT {total} FROM {source}{where}"
    return _tables(which).execute(sql).fetchone()[0]


def damage(s: Scenario, p: cal.Period, at: datetime) -> tuple | None:
    """The data fault of a scenario, placed over the last part of the period the question is about."""
    f = next((f for f in s.faults if f.kind in DATA), None)
    if not f:
        return None
    end = min(p.end, at.date() + timedelta(days=1))
    days = max(1, round((end - p.start).days * SHARE.get(f.how, 0.5)))
    return f.kind, (end - timedelta(days=days)).isoformat(), end.isoformat()


def midnight(day: str) -> datetime:
    return datetime.combine(date.fromisoformat(day), time(), timezone.utc)
