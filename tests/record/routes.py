"""Certified figures of many shapes to hold a statement against, and names that may or may not be one value."""
import random
import zlib
from datetime import date

from core.platform import CertifiedRoute, Interval

R, O, L, V = "main.finance.revenue", "main.finance.orders", "main.finance.order_lines", "main.finance.revenue_view"
NAMES = ["hmo", "HMO", "Hmo ", "h-m-o", "hm", "ppo", "north", "North", "North America", "Americas - North", "NA", "US", "USA", "United States", "canceled", "cancelled", "blue cross blue shield", "BCBS", "BSCB", "01", "1", "west", "west coast", "Wests", "", "-", "New York", "york", "of it", "it of"]
COLUMNS = ["order_date", "order_ts", "orderDate", "OrderTS", "ship_date", "birth_date", "dob", "date_of_birth", "death_dt", "month", "month_start", "fiscal_month", "period", "period_end", "year", "week_id", "quarter", "created_at", "updated_ts", "loaded_at", "is_last_month", "months_ago", "reporting_cycle",
           "date", "dt", "day", "admission_date", "discharge_date", "joined_on", "start_date", "end_date", "plan", "region", "maria_date", "last_visit", "invoice_date", "paid_date", "ds", "yyyymm", "_ingested"]
VALUES = [*NAMES[:6], 1, 1.0, 2, True, False, None]


def _one(rng: random.Random) -> CertifiedRoute:
    source, pick = rng.choice([R, R, R, O, V]), rng.choice
    of = lambda name, value: {name: value} if rng.random() < 0.3 else {}  # noqa: E731
    r = CertifiedRoute(source, pick(["net_revenue", "net_revenue", "net_revenue", "*", "id", "amount - cost", "SUM(net_revenue) / COUNT(*)", None]), pick(["sum", "sum", "sum", "count", "count_distinct", "avg", "max", "measure", None]),
                       pick([Interval(date(2026, 11, 1), date(2026, 12, 1))] * 4 + [Interval(date(2026, 10, 1), date(2026, 11, 1)), Interval(date(2026, 11, 2), date(2026, 12, 1)), None]),
                       {**of("plan", pick(["hmo", "HMO", "ppo", None])), **of("region", pick(["west", "north"])), **of("is_test", False), **of("year", 2026)}, pick([None, None, "hmo", "west"]), pick([None, None, "finance agent"]),
                       pick([[], [], [O], [{"table": O, "keys": ["id"], "on": ["id"], "kind": pick(["left", "inner"]), "optional": rng.random() < 0.5}], [{"table": L, "keys": ["order_id", "line_no"], "on": ["order_id"], "kind": "left"}]]),
                       pick([{}, {R: ["id"], O: ["id"], L: ["order_id", "line_no"]}, {O: ["order_id"]}]), "configured", pick([[], [], [], ["filters"], ["measure"], ["joins"], ["window"], ["grain"], ["segment", "aggregate"]]),
                       pick(["order_date", "order_date", "order_ts", None]), already=pick([{}, {}, {"plan": "hmo"}, {"status": None}]))
    if source == V:
        r.base = R
        r.on_base = pick([None, CertifiedRoute(R, "net_revenue", "sum", r.window, {"plan": "hmo"}, time_column="order_date", unknown=pick([[], ["filters"]]))])
    return r


SOME = [_one(rng) for rng in [random.Random(9)] for _ in range(60)]


def of(sql: str) -> list[CertifiedRoute]:
    """Three of them for a statement, always the same three."""
    n = zlib.crc32(sql.encode())
    return [SOME[(n // 60 ** k) % 60] for k in range(3)]
