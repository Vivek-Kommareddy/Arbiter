"""One small table store with two backends.

`SqliteStore` runs tests and the local demo on invented data. `DatabricksStore`
reads and writes Unity Catalog tables through a SQL warehouse. Both expose the
same few calls, so no other module contains SQL for the board.

The source tables (traces, annotations, audit logs) are only ever read.
"""
from __future__ import annotations

import copy
import json
import random
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime

from board.schema import TABLES, ddl
from core import util

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PART = r"(?:[A-Za-z_][A-Za-z0-9_]*|`[A-Za-z0-9_][A-Za-z0-9_\- ]*`)"
_COPY = re.compile(r"(\w+)__copy_([a-z0-9]{6,40})")
_LOCATION = re.compile(rf"^{_PART}(?:\.{_PART}){{0,2}}$")
_mine = threading.local()
_OPS = {"=", "!=", "<", "<=", ">", ">=", "in", "due", "like"}


class StoreError(RuntimeError):
    pass


class WriteConflict(StoreError):
    """Another writer changed the same rows first. Nothing was written by this statement."""


class StoreUnavailable(StoreError):
    """The table store did not answer. The work is retried later: this is never an agent's fault and never evidence.

    `maybe_applied` is True when a write was sent and its reply was lost, so it may or may not have happened."""

    def __init__(self, message: str = "the table store did not answer", maybe_applied: bool = False):
        super().__init__(message)
        self.maybe_applied = maybe_applied


_CONFLICTS = ("ConcurrentAppend", "ConcurrentDelete", "ConcurrentWrite", "ConcurrentTransaction", "MetadataChanged", "ProtocolChanged",
              "DELTA_CONCURRENT", "concurrent update", "database is locked")
_LOST = ("invalid session", "session closed", "session expired", "sessionhandle", "connection closed", "connection reset", "connection aborted",
         "connection refused", "cursor is closed", "operationalerror", "temporarily_unavailable", "reset by peer", "broken pipe")


def conflict(exc: Exception) -> bool:
    text = f"{type(exc).__name__} {exc}"
    return isinstance(exc, WriteConflict) or any(m.lower() in text.lower() for m in _CONFLICTS)


def _lost_connection(exc: Exception) -> bool:
    """Whether the connection failed, not the statement. The SQL connector's own connection errors all derive from
    its OperationalError; a statement the warehouse refused (no such table, no permission) does not."""
    text = f"{type(exc).__name__} {exc}".lower()
    return isinstance(exc, (StoreUnavailable, TimeoutError, ConnectionError)) or any(c.__name__ == "OperationalError" for c in type(exc).__mro__) or any(m in text for m in _LOST)


def _reply_lost(exc: Exception) -> bool:
    """Whether a write that raised this may still have been applied."""
    return exc.maybe_applied if isinstance(exc, StoreUnavailable) else _lost_connection(exc) and not conflict(exc)


def _meets(cond, value) -> bool:
    """Whether a value would still satisfy a `where` condition."""
    op, want = cond if isinstance(cond, tuple) else ("=", cond)
    if op == "in":
        return value in list(want)
    if value is None or want is None:
        return (value is None and want is None) == (op == "=")
    if op == "like":
        return True         # not decided here: treated as unchanged
    return {"=": value == want, "!=": value != want, "<": value < want, "<=": value <= want, ">": value > want, ">=": value >= want}[op]


def _settled(where: dict | None) -> dict | None:
    """A condition whose lists can be read more than once: something that can be read only once would be empty the second time."""
    return {c: ("in", list(cond[1])) if isinstance(cond, tuple) and cond[0] == "in" else cond for c, cond in where.items()} if where else where


def check_location(location: str) -> str:
    """A source location must be a plain one-, two- or three-part table name."""
    if not location or not _LOCATION.fullmatch(location):
        raise StoreError(f"not a valid table location: {location!r}")
    return location


class Store:
    dialect = "sqlite"
    max_params = 30000      # parameter markers one statement may carry
    max_in = 500            # values one IN list may carry before the read is split

    # -- backend hooks --------------------------------------------------------
    def _run(self, sql: str, params: list) -> list[dict]:
        """Send one statement, once. A connection that failed is raised as StoreUnavailable, a lost race as WriteConflict."""
        raise NotImplementedError

    TRIES = 3
    WAITS = (0.1, 0.6)      # seconds before the second and the third try, each stretched by up to its own length

    def _again(self, send):
        """Run `send(try number)` until it goes through. A short break is waited out here and nobody notices it.

        Every statement sent this way gives the same result when it is applied twice, so a write whose reply was
        lost is simply sent again. What outlasts the tries is raised, and the queue takes over from there."""
        lost = False
        for n in range(self.TRIES):
            try:
                return send(n)
            except WriteConflict:
                if n == self.TRIES - 1:
                    raise
            except (StoreUnavailable, TimeoutError, ConnectionError) as exc:
                lost = lost or _reply_lost(exc)
                if n == self.TRIES - 1:
                    raise StoreUnavailable(str(exc) if isinstance(exc, StoreUnavailable) else type(exc).__name__, maybe_applied=lost) from exc
            wait = self.WAITS[min(n, len(self.WAITS) - 1)]
            time.sleep(wait * (1 + random.random()))

    def _ask(self, sql: str, params: list | None = None) -> list[dict]:
        return self._again(lambda _: self._run(sql, params or []))

    def _table(self, table: str) -> str:
        return table

    def _ph(self, i: int) -> str:
        return "?"

    # -- encoding -------------------------------------------------------------
    def _enc(self, kind: str, v):
        if v is None:
            return None
        if kind == "json":
            try:
                return json.dumps(v, separators=(",", ":"), default=str, allow_nan=False)
            except ValueError:          # a figure that is no number is no figure: written as it is, no JSON reader takes the row
                return json.dumps(util.finite(v), separators=(",", ":"), default=str, allow_nan=False)
        if kind == "bool":
            return bool(v) if self.dialect != "sqlite" else int(bool(v))
        if kind == "ts":
            return util.parse_ts(v) if self.dialect != "sqlite" else util.iso(v)
        if kind == "int":
            return int(v)
        if kind == "float":
            return util.finite(float(v))
        return str(v)

    @staticmethod
    def _dec(kind: str, v):
        if v is None:
            return None
        if kind == "json":
            return json.loads(v) if isinstance(v, (str, bytes)) else v
        if kind == "bool":
            return bool(v)
        if kind == "ts":
            return util.iso(v)
        return v

    def _where(self, table: str, where: dict | None, params: list) -> str:
        if not where:
            return ""
        cols = TABLES[table]["columns"]
        parts = []
        for col, cond in where.items():
            if col not in cols:
                raise StoreError(f"{table} has no column {col}")
            op, val = cond if isinstance(cond, tuple) else ("=", cond)
            if op not in _OPS:
                raise StoreError(f"operator {op!r} not allowed")
            if val is None:
                parts.append(f"{col} IS {'NOT ' if op == '!=' else ''}NULL")
            elif op == "in":
                vals = list(val)
                if not vals:
                    parts.append("1 = 0")
                    continue
                marks = []
                for v in vals:
                    params.append(self._enc(cols[col], v))
                    marks.append(self._ph(len(params) - 1))
                parts.append(f"{col} IN ({', '.join(marks)})")
            elif op == "due":           # not set, or in the past
                params.append(self._enc(cols[col], val))
                parts.append(f"({col} IS NULL OR {col} <= {self._ph(len(params) - 1)})")
            else:
                params.append(self._enc(cols[col], val))
                parts.append(f"{col} {op.upper() if op == 'like' else op} {self._ph(len(params) - 1)}")
        return " WHERE " + " AND ".join(parts)

    # -- public calls ---------------------------------------------------------
    @staticmethod
    def my_statements() -> int:
        """Statements sent by the calling thread: what one worker spent on one case."""
        return getattr(_mine, "n", 0)

    statements = 0      # every SQL statement sent, counted: on a warehouse each one is a round trip

    def ensure_schema(self) -> list[str]:
        """Create what is missing and add columns that newer code expects. Never drops or rewrites anything.

        Returns the changes made, so an upgrade says what it did."""
        from board.schema import DELTA_TYPES, SQLITE_TYPES
        types, changes = (SQLITE_TYPES if self.dialect == "sqlite" else DELTA_TYPES), []
        for t in TABLES:
            self._ask(ddl(t, self.dialect, self._table(t)))
            have = {c.lower() for c in self._columns(t)}
            for col, kind in TABLES[t]["columns"].items():
                if have and col.lower() not in have:
                    self._run(f"ALTER TABLE {self._table(t)} ADD COLUMN {col} {types[kind]}", [])
                    changes.append(f"{t}.{col}")
            if TABLES[t].get("append_only") and self._protect(t):
                changes.append(f"{t}: append-only")
        return changes

    def _protect(self, table: str) -> bool:
        """Turn append-only on for a table made before it was asked for. True when something changed."""
        return False

    def _columns(self, table: str) -> list[str]:
        return []

    # -- copies, for core/backup.py -------------------------------------------
    def _copy(self, copy_id: str, table: str) -> str:
        """The full name of one table's copy. It sits beside the table, so whoever may not read one may not read the other."""
        if not re.fullmatch(r"[a-z0-9]{6,40}", copy_id):
            raise StoreError("not a backup id")
        name = self._table(table)
        return name[:-1] + f"__copy_{copy_id}`" if name.endswith("`") else f"{name}__copy_{copy_id}"

    def copy_out(self, copy_id: str, tables: list[str]) -> None:
        raise NotImplementedError

    def _names(self) -> list[str]:
        """The names of the tables beside Arbiter's own, its copies among them."""
        raise NotImplementedError

    def copies(self) -> dict[str, list[str]]:
        """Every copy that is there, finished or not: its id and the tables it holds. Read from the tables, not from the log."""
        out: dict[str, list[str]] = {}
        for name in sorted(set(self._names())):
            m = _COPY.fullmatch(name)
            if m and m[1] in TABLES:
                out.setdefault(m[2], []).append(m[1])
        return out

    def copy_add(self, copy_id: str, table: str, row: dict) -> None:
        """Add one row to a copy, for example the one that says that it is complete."""
        cols = TABLES[table]["columns"]
        self._ask(f"INSERT INTO {self._copy(copy_id, table)} ({', '.join(row)}) VALUES ({', '.join(self._ph(i) for i in range(len(row)))})", [self._enc(cols[c], v) for c, v in row.items()])

    def copy_drop(self, copy_id: str, tables: list[str]) -> None:
        for t in tables:
            self._ask(f"DROP TABLE IF EXISTS {self._copy(copy_id, t)}")

    def copy_count(self, copy_id: str, table: str) -> int:
        return int(self._ask(f"SELECT COUNT(*) AS n FROM {self._copy(copy_id, table)}")[0]["n"])

    def copy_rows(self, copy_id: str, table: str) -> list[dict]:
        """Every row of a small table's copy, with the columns today's schema knows."""
        cols = TABLES[table]["columns"]
        return [{c: self._dec(cols[c], r.get(c)) for c in cols} for r in self._ask(f"SELECT * FROM {self._copy(copy_id, table)}")]

    def copy_back(self, copy_id: str, table: str) -> None:
        """Put a table back as its copy has it. An append-only table only gains the rows it lost: nothing written
        since is taken away, so the record of what happened after the copy survives the restore."""
        self._touched(table)
        copy, key = self._copy(copy_id, table), TABLES[table]["key"]
        have = {c.lower() for c in self._copy_columns(copy)}
        cols = ", ".join(c for c in TABLES[table]["columns"] if c.lower() in have)
        if TABLES[table].get("append_only"):
            self._ask(f"INSERT INTO {self._table(table)} ({cols}) SELECT {cols} FROM {copy} WHERE {key} NOT IN (SELECT {key} FROM {self._table(table)})")
        else:
            self._replace(self._table(table), cols, copy)

    def _copy_columns(self, copy: str) -> list[str]:
        raise NotImplementedError

    def _replace(self, name: str, cols: str, copy: str) -> None:
        raise NotImplementedError

    def insert(self, table: str, rows: list[dict] | dict) -> int:
        rows = [rows] if isinstance(rows, dict) else list(rows)
        if table in self.GATHERED and getattr(_mine, "gathers", None) is self:
            _mine.waiting += [(table, r) for r in rows]
            for (t, column, _), known in _mine.totals.items():
                if t == table:
                    known["figure"] += sum(float(r.get(column) or 0) for r in rows if all(_meets(c, r.get(k)) for k, c in known["where"].items()))
            if len(_mine.waiting) >= self.GATHER:
                self._send_waiting()
            return len(rows)
        self._touched(table)
        if not rows:
            return 0
        cols = TABLES[table]["columns"]
        names = list(cols)
        step = max(1, min(200, self.max_params // len(names)))
        for start in range(0, len(rows), step):
            params: list = []
            groups = []
            for r in rows[start:start + step]:
                unknown = set(r) - set(cols)
                if unknown:
                    raise StoreError(f"{table}: unknown columns {sorted(unknown)}")
                marks = []
                for c in names:
                    params.append(self._enc(cols[c], r.get(c)))
                    marks.append(self._ph(len(params) - 1))
                groups.append("(" + ", ".join(marks) + ")")
            sql, batch = f"INSERT INTO {self._table(table)} ({', '.join(names)}) VALUES {', '.join(groups)}", rows[start:start + step]
            # Sent again only as insert-if-absent: the first try may have landed with its reply lost.
            self._again(lambda n: self._insert_absent(table, names, TABLES[table]["key"], batch) if n else self._run(sql, params))
        return len(rows)

    def insert_absent(self, table: str, rows: list[dict]) -> None:
        """Insert rows whose key is not there yet, in one statement per batch. Safe when two writers try the same key."""
        rows = list(rows)
        if not rows:
            return
        self._touched(table)
        cols, key = TABLES[table]["columns"], TABLES[table]["key"]
        names = list(cols)
        step = max(1, min(200, self.max_params // len(names)))
        for start in range(0, len(rows), step):
            self._again(lambda _: self._insert_absent(table, names, key, rows[start:start + step]))

    def _insert_absent(self, table, names, key, rows) -> int | None:
        cols, params, groups = TABLES[table]["columns"], [], []
        for r in rows:
            marks = []
            for c in names:
                params.append(self._enc(cols[c], r.get(c)))
                marks.append(self._ph(len(params) - 1))
            groups.append("(" + ", ".join(marks) + ")")
        return self._write(f"INSERT OR IGNORE INTO {self._table(table)} ({', '.join(names)}) VALUES {', '.join(groups)}", params)

    def total(self, table: str, column: str, where: dict | None = None) -> float:
        if TABLES[table]["columns"].get(column) not in ("int", "float"):
            raise StoreError(f"{table}.{column} is not a number")
        where = _settled(where)
        if table in self.GATHERED and getattr(_mine, "gathers", None) is self:
            # Asked before every rerun (the day's spend). This thread knows what it adds itself: only what others add has to be read.
            known = _mine.totals.get(at := (table, column, repr(where)))
            if known is None or time.time() - known["at"] >= self.TOTAL_TTL:
                self._send_waiting()
                known = _mine.totals[at] = {"at": time.time(), "where": where or {}, "figure": self._total(table, column, where)}
            return known["figure"]
        return self._total(table, column, where)

    def _total(self, table: str, column: str, where: dict | None) -> float:
        if long := self._long(where):
            return sum(self._total(table, column, w) for w in self._pieces(where, long))
        params: list = []
        rows = self._ask(f"SELECT SUM({column}) AS n FROM {self._table(table)}" + self._where(table, where, params), params)
        return float(rows[0]["n"] or 0)

    def group(self, table: str, by: list[str], figures: dict[str, tuple[str, str]] | None = None, where: dict | None = None) -> list[dict]:
        """Figures counted by the database, one row for each different combination of `by`: a screen that needs forty totals
        must not read a hundred thousand rows for them. Every row has `n`, how many there are; `figures` adds more:
        {"first": ("min", "time"), "people": ("distinct", "person_hash")}. A `day` in `by` is the day of the table's time column."""
        self._read(table)
        where = _settled(where)
        if long := self._long(where):
            return self._group_pieces(table, by, figures or {}, self._pieces(where, long))
        cols, params = TABLES[table]["columns"], []
        when = day_column(table)
        expr = {b: f"SUBSTR({self._text(when)}, 1, 10)" if b == "day" and when else b for b in by}
        fns = {"min": "MIN({})", "max": "MAX({})", "sum": "SUM({})", "distinct": "COUNT(DISTINCT {})"}
        for b in by:
            if b not in cols and expr[b] == b:
                raise StoreError(f"{table} has no column {b}")
        for fn, c in (figures or {}).values():
            if c not in cols or fn not in fns:
                raise StoreError(f"cannot take the {fn} of {table}.{c}")
        said = [f"{e} AS {b}" for b, e in expr.items()] + ["COUNT(*) AS n"] + [f"{fns[fn].format(c)} AS {k}" for k, (fn, c) in (figures or {}).items()]
        sql = f"SELECT {', '.join(said)} FROM {self._table(table)}" + self._where(table, where, params) + (" GROUP BY " + ", ".join(expr.values()) if by else "")
        kind = {**{b: cols.get(b, "str") for b in by}, "n": "int", **{k: "int" if fn == "distinct" else cols[c] for k, (fn, c) in (figures or {}).items()}}
        return [{k: self._dec(t, r.get(k)) for k, t in kind.items()} for r in self._ask(sql, params)]

    def asked(self, since: str, by: list[str], answered_from: float = 0.7, at_stake: int = 2) -> list[dict]:
        """What came of the questions asked since a moment, added up by the database: one row for each different `by` ("day" and
        columns of turns_redacted). A month of questions is hundreds of thousands of rows, and a screen needs thirty."""
        for table in ("turns_redacted", "scores", "signals"):
            self._read(table)
        cols, params = TABLES["turns_redacted"]["columns"], []
        if any(b != "day" and b not in cols for b in by):
            raise StoreError("the questions have no such column")
        expr = {b: f"SUBSTR({self._text('t.time')}, 1, 10)" if b == "day" else f"t.{b}" for b in by}
        yes = lambda cond: f"SUM(CASE WHEN {cond} THEN 1 ELSE 0 END)"       # noqa: E731
        figures = {"scored": "COUNT(s.satisfaction)", "satisfaction": "SUM(s.satisfaction)", "up": yes("g.thumb = 'up'"), "down": yes("g.thumb = 'down'"),
                   "trusted": yes(f"s.satisfaction >= {float(answered_from)}"), "valued": yes(f"g.thumb = 'up' AND g.impact_tier >= {int(at_stake)}"),
                   "unanswered": yes("t.status <> 'ok' OR t.status IS NULL OR t.cited_assets IS NULL OR t.cited_assets IN ('[]', 'null', '')"), "people": "COUNT(DISTINCT t.person_hash)"}
        where = self._where("turns_redacted", {"time": (">=", since)}, params).replace(" time ", " t.time ")
        sql = (f"SELECT {', '.join([f'{e} AS {b}' for b, e in expr.items()] + ['COUNT(*) AS n'] + [f'{e} AS {k}' for k, e in figures.items()])} FROM {self._table('turns_redacted')} t "
               f"LEFT JOIN {self._table('scores')} s ON s.turn_id = t.turn_id LEFT JOIN {self._table('signals')} g ON g.turn_id = t.turn_id{where}" + (f" GROUP BY {', '.join(expr.values())}" if by else ""))
        return [{**{b: self._dec(cols.get(b, "str"), r.get(b)) for b in by}, "n": int(r["n"] or 0), **{k: float(r[k] or 0) if k == "satisfaction" else int(r[k] or 0) for k in figures}} for r in self._ask(sql, params)]

    def _group_pieces(self, table: str, by: list[str], figures: dict, pieces: list[dict]) -> list[dict]:
        """`group` for a list too long for one statement: one for each piece, added up here. How many are different cannot be
        added up, so for that the values themselves are read."""
        plain, out = {k: f for k, f in figures.items() if f[0] != "distinct"}, {}
        join = {"sum": lambda a, b: a + b, "min": min, "max": max}
        for r in (r for w in pieces for r in self.group(table, by, plain, w)):
            have = out.setdefault(tuple(r[b] for b in by), {**r, "n": 0, **dict.fromkeys(plain)})
            have["n"] += r["n"]
            for k, (fn, _) in plain.items():
                have[k] = r[k] if have[k] is None else have[k] if r[k] is None else join[fn](have[k], r[k])
        for k, (_, column) in ((k, f) for k, f in figures.items() if k not in plain):
            seen: dict[tuple, set] = {key: set() for key in out}
            for r in (r for w in pieces for r in self.group(table, list(dict.fromkeys([*by, column])), None, w)):
                seen[tuple(r[b] for b in by)] |= {r[column]} - {None}
            for key, values in seen.items():
                out[key][k] = len(values)
        return list(out.values())

    def _text(self, column: str) -> str:
        """A time as the text it is shown as, so that a day can be cut from it."""
        return column

    def _long(self, where: dict | None) -> str | None:
        """The column whose IN list is longer than one statement may carry."""
        return next((c for c, cond in (where or {}).items() if isinstance(cond, tuple) and cond[0] == "in" and len(cond[1]) > self.max_in), None)

    def _pieces(self, where: dict, col: str) -> list[dict]:
        values = list(dict.fromkeys(where[col][1]))
        return [dict(where, **{col: ("in", values[i:i + self.max_in])}) for i in range(0, len(values), self.max_in)]

    def select(self, table: str, where: dict | None = None, order: str | None = None,
               limit: int | None = None, columns: list[str] | None = None, offset: int | None = None) -> list[dict]:
        self._read(table)
        cols, where = TABLES[table]["columns"], _settled(where)
        names = columns or list(cols)
        if long := self._long(where):
            return self._select_split(table, where, long, order, limit, names, offset)
        params: list = []
        sql = f"SELECT {', '.join(names)} FROM {self._table(table)}" + self._where(table, where, params)
        if order:
            parts = []
            for piece in order.split(","):
                col, _, direction = piece.strip().partition(" ")
                if col not in cols or direction.lower() not in ("", "asc", "desc"):
                    raise StoreError(f"bad order {order!r}")
                parts.append(f"{col} {direction}".strip())
            sql += " ORDER BY " + ", ".join(parts)
        if limit:
            sql += f" LIMIT {int(limit)}"
        if offset:
            sql += f" OFFSET {int(offset)}"
        return [{c: self._dec(cols[c], r.get(c)) for c in names} for r in self._ask(sql, params)]

    def select_any(self, table: str, ways: list[dict], columns: list[str] | None = None) -> list[dict]:
        """The rows that meet at least one of several conditions, each row once, in as few statements as the limit on
        parameters allows. An empty list of conditions finds nothing."""
        self._read(table)
        cols, key = TABLES[table]["columns"], TABLES[table]["key"]
        names, out = columns or list(cols), {}
        ways = [_settled(w) for w in ways]
        ways = [p for w in ways for p in (self._pieces(w, self._long(w)) if self._long(w) else [w])]
        while ways:
            params, parts = [], []
            while ways and (not parts or len(params) + sum(len(c[1]) if isinstance(c, tuple) and c[0] == "in" else 1 for c in ways[0].values()) <= self.max_params):
                parts.append("(" + (self._where(table, ways.pop(0), params).removeprefix(" WHERE ") or "1 = 1") + ")")
            sql = f"SELECT {', '.join(dict.fromkeys([*names, key]))} FROM {self._table(table)} WHERE {' OR '.join(parts)}"
            out.update({r[key]: {c: self._dec(cols[c], r.get(c)) for c in names} for r in self._ask(sql, params)})
        return list(out.values())

    def _select_split(self, table, where, col, order, limit, names, offset) -> list[dict]:
        """A long IN list is read in pieces, then ordered and cut here: no statement outgrows its parameter limit."""
        values, out = list(dict.fromkeys(where[col][1])), []
        need = list(dict.fromkeys(names + [p.strip().split(" ")[0] for p in (order or "").split(",") if p.strip()]))
        for i in range(0, len(values), self.max_in):
            out += self.select(table, dict(where, **{col: ("in", values[i:i + self.max_in])}), columns=need)
        for piece in reversed([p.strip() for p in (order or "").split(",") if p.strip()]):
            c, _, direction = piece.partition(" ")
            if c not in TABLES[table]["columns"] or direction.lower() not in ("", "asc", "desc"):
                raise StoreError(f"bad order {order!r}")
            out.sort(key=lambda r: (r[c] is not None, r[c] if r[c] is not None else ""), reverse=direction.lower() == "desc")   # nulls first ascending, as SQL does
        out = out[int(offset or 0):]
        out = out[:int(limit)] if limit else out
        return [{c: r[c] for c in names} for r in out]

    SETTINGS_TTL = float(os.environ.get("ARBITER_SETTINGS_TTL", "3"))   # seconds a setting read by one process may be reused

    def get(self, table: str, key) -> dict | None:
        if table == "settings":
            # Settings are read hundreds of times per case (switches, thresholds, budgets) and change rarely.
            # A write in this process clears the cache at once; another process sees a change within SETTINGS_TTL,
            # which is also how long the stop switch can take to reach a worker in another job.
            cache = self.__dict__.setdefault("_settings", {})
            hit = cache.get(key)
            if hit and time.time() - hit[0] < self.SETTINGS_TTL:
                return copy.deepcopy(hit[1])
            cache[key] = (time.time(), self.first(table, {"key": key}))
            return copy.deepcopy(cache[key][1])
        return self.first(table, {TABLES[table]["key"]: key})

    def first(self, table: str, where: dict | None = None, order: str | None = None, columns: list[str] | None = None) -> dict | None:
        """The first row of a selection, or None."""
        return next(iter(self.select(table, where, order=order, limit=1, columns=columns)), None)

    GATHERED, GATHER = ("reruns", "spend"), 60      # tables that only record a call that was made, and how many rows may wait
    TOTAL_TTL = 20.0        # seconds a total of one of them may leave out what other workers have added

    @contextmanager
    def gathering(self):
        """Inside, the rows this thread adds to `reruns` and `spend` wait until it writes anything else, reads one of
        the two, or has 60 of them, and then go out together: a proof makes a hundred calls, and would send two
        statements for each. So whatever is written next always finds the calls it rests on in the tables. A total of
        one of them is kept up here and read again every 20 seconds, so the day's spend can lag by what other workers spent in that time. Rows that
        could not be sent go with the next ones. Only a process that is killed loses what waits."""
        if getattr(_mine, "gathers", None):
            yield
            return
        _mine.gathers, _mine.waiting, _mine.totals = self, [], {}
        try:
            yield
            self._send_waiting()
        except BaseException:
            try:
                self._send_waiting()
            except Exception:
                pass
            raise
        finally:
            _mine.gathers = None

    def _send_waiting(self) -> None:
        if getattr(_mine, "gathers", None) is not self:
            return
        mine, _mine.waiting, _mine.gathers = _mine.waiting, [], None
        late = self.__dict__.setdefault("_unsent", [])      # what an earlier try could not send, or perhaps did
        try:
            while late:
                table, rows = late.pop(0)
                try:
                    self.insert_absent(table, rows)
                except Exception:
                    late.append((table, rows))
                    raise
            while mine:
                table = mine[0][0]
                rows, mine = [r for t, r in mine if t == table], [x for x in mine if x[0] != table]
                try:
                    self.insert(table, rows)
                except Exception:
                    late.append((table, rows))
                    raise
        finally:
            late.extend((t, [r]) for t, r in mine)
            _mine.gathers = self

    def _touched(self, table: str) -> None:
        """Before every write."""
        self._send_waiting()
        if table == "settings":
            self.__dict__.setdefault("_settings", {}).clear()

    def _read(self, table: str) -> None:
        """Before every read."""
        if table in self.GATHERED:
            self._send_waiting()

    def count(self, table: str, where: dict | None = None) -> int:
        self._read(table)
        where = _settled(where)
        if long := self._long(where):
            return sum(self.count(table, w) for w in self._pieces(where, long))
        params: list = []
        rows = self._ask(f"SELECT COUNT(*) AS n FROM {self._table(table)}" + self._where(table, where, params), params)
        return int(rows[0]["n"])

    def update(self, table: str, where: dict, values: dict) -> int | None:
        """Set `values` on the rows that match. Returns how many matched, or None when the backend does not say.

        A count of 0 is not proof that nothing was written: the first try may have landed with its reply lost, and
        the rows no longer match. Read the row back where that matters."""
        self._touched(table)
        if TABLES[table].get("append_only"):
            raise StoreError(f"{table} is append-only")
        where = _settled(where)
        if long := self._long(where):
            parts = [self.update(table, w, values) for w in self._pieces(where, long)]
            return None if None in parts else sum(parts)
        cols = TABLES[table]["columns"]
        params: list = []
        sets = []
        for c, v in values.items():
            if c not in cols:
                raise StoreError(f"{table} has no column {c}")
            params.append(self._enc(cols[c], v))
            sets.append(f"{c} = {self._ph(len(params) - 1)}")
        sql = f"UPDATE {self._table(table)} SET {', '.join(sets)}" + self._where(table, where, params)
        return self._again(lambda _: self._write(sql, params))

    def _write(self, sql: str, params: list) -> int | None:
        """Send one write and say how many rows it changed; None when the backend does not tell."""
        _mine.changed = None
        rows = self._run(sql, params)
        if rows and "num_affected_rows" in rows[0]:         # what a Delta UPDATE or MERGE returns
            return int(rows[0]["num_affected_rows"])
        return _mine.changed

    def claim(self, table: str, where: dict, values: dict, token_column: str, tries: int = 4) -> bool:
        """Compare and set: move the rows that match `where` to `values`, and say whether this caller did it.

        Two callers that try at once get one True and one False. `values` must change something `where` asks for,
        or both could succeed. `token_column` receives a token used once: give your own in `values` to keep it,
        or one is made. It settles the answer when the reply to the write is lost on the way."""
        if TABLES[table].get("append_only"):
            raise StoreError(f"{table} is append-only")
        where = _settled(where)
        if self._long(where):
            raise StoreError("a claim is one statement: its list may not be split")
        token = values.get(token_column) or util.new_id("tok")
        values = {**values, token_column: token}
        if not any(c in values and not _meets(cond, values[c]) for c, cond in where.items()):
            raise StoreError("a claim must change something its condition asks for")
        self._touched(table)
        cols, params = TABLES[table]["columns"], []
        sets = []
        for c, v in values.items():
            if c not in cols:
                raise StoreError(f"{table} has no column {c}")
            params.append(self._enc(cols[c], v))
            sets.append(f"{c} = {self._ph(len(params) - 1)}")
        sql = f"UPDATE {self._table(table)} SET {', '.join(sets)}" + self._where(table, where, params)
        for attempt in range(tries):
            try:
                changed = self._write(sql, params)
            except WriteConflict:
                # Another writer changed the same file, not always the same row. Lost only if the row has moved on.
                if attempt == tries - 1:
                    raise
                if not self.count(table, where):
                    return False
                time.sleep(random.random() * 0.2 * (attempt + 1))
                continue
            except Exception as exc:
                if not _reply_lost(exc):
                    if attempt == tries - 1 or not _lost_connection(exc):
                        raise
                    time.sleep(self.WAITS[min(attempt, len(self.WAITS) - 1)] * (1 + random.random()))      # it was never sent: send it now
                    continue
                # The token says whether it landed. If it did not, and the row still waits, the claim is made again.
                if self.count(table, {token_column: token}):
                    return True
                if attempt == tries - 1 or not self.count(table, where):
                    return False
                continue
            return changed > 0 if changed is not None else self.count(table, {token_column: token}) > 0
        return False

    def update_setting(self, key: str, fn, by: str, tries: int = 8):
        """Change one setting from its present value: `fn(value or None)` returns the new one. Returns what was stored.

        The row carries a version. If another writer changed it between the read and the write, `fn` runs again on
        the newer value, so two people adding to one list both land. `fn` may run more than once and may raise to stop."""
        for attempt in range(tries):
            self._touched("settings")
            now = self.select("settings", {"key": key}, limit=1)
            have = now[0] if now else None
            version = (have or {}).get("version")
            row = {"key": key, "value": fn(copy.deepcopy(have["value"]) if have else None), "updated_by": by, "updated_at": util.iso(), "version": (version or 0) + 1}
            _mine.changed = None
            try:
                if have is None:
                    changed = self._insert_absent("settings", list(TABLES["settings"]["columns"]), "key", [row])
                else:
                    params: list = []
                    sets = []
                    for c in ("value", "updated_by", "updated_at", "version"):
                        params.append(self._enc(TABLES["settings"]["columns"][c], row[c]))
                        sets.append(f"{c} = {self._ph(len(params) - 1)}")
                    changed = self._write(f"UPDATE {self._table('settings')} SET {', '.join(sets)}" + self._where("settings", {"key": key, "version": version}, params), params)
            except WriteConflict:
                changed = 0
            except Exception as exc:
                if _reply_lost(exc):
                    changed = None
                elif _lost_connection(exc) and attempt < self.TRIES - 1:       # it was never sent
                    changed = 0
                    time.sleep(self.WAITS[min(attempt, len(self.WAITS) - 1)] * (1 + random.random()))
                else:
                    raise
            self._touched("settings")
            if changed is None:         # not told, or the reply was lost: the row itself says who wrote last
                changed = int(self.select("settings", {"key": key}, limit=1) == [{**row, "value": json.loads(json.dumps(row["value"], default=str))}])
            if changed:
                return row["value"]
            time.sleep(random.random() * 0.02 * (attempt + 1))
        raise WriteConflict(f"setting {key} kept changing while it was being written")

    def upsert(self, table: str, row: dict) -> None:
        key = TABLES[table]["key"]
        if self.get(table, row[key]) is None:
            self.insert(table, row)
        else:
            self.update(table, {key: row[key]}, {k: v for k, v in row.items() if k != key})

    def upsert_many(self, table: str, rows: list[dict]) -> int:
        """Replace many whole rows, a batch in one statement: a row is never deleted without its replacement."""
        self._touched(table)
        if TABLES[table].get("append_only"):
            raise StoreError(f"{table} is append-only")
        cols, key = TABLES[table]["columns"], TABLES[table]["key"]
        names, latest = list(cols), list({r[key]: r for r in rows}.values())
        step = max(1, min(200, self.max_params // len(names)))
        for start in range(0, len(latest), step):
            params, groups = [], []
            for r in latest[start:start + step]:
                params += [self._enc(cols[c], r.get(c)) for c in names]
                groups.append("(" + ", ".join("?" for _ in names) + ")")
            sql = f"INSERT OR REPLACE INTO {self._table(table)} ({', '.join(names)}) VALUES {', '.join(groups)}"
            self._again(lambda _: self._run(sql, params))
        return len(latest)

    def delete(self, table: str, where: dict) -> None:
        self._touched(table)
        if TABLES[table].get("append_only"):
            raise StoreError(f"{table} is append-only")
        if not where:
            raise StoreError("refusing to delete without a condition")
        where = _settled(where)
        if long := self._long(where):
            for w in self._pieces(where, long):
                self.delete(table, w)
            return
        params: list = []
        sql = f"DELETE FROM {self._table(table)}" + self._where(table, where, params)
        self._again(lambda _: self._run(sql, params))

    def delete_left(self, table: str, parent: str, column: str = "turn_id") -> int:
        """Remove the rows whose parent is gone. Returns how many there were. The database finds them: both tables can be large."""
        for t in (table, parent):
            self._touched(t) if t == table else self._read(t)
            if column not in TABLES[t]["columns"]:
                raise StoreError(f"{t} has no column {column}")
        if TABLES[table].get("append_only"):
            raise StoreError(f"{table} is append-only")
        name, rest = self._table(table), f" WHERE {column} NOT IN (SELECT {column} FROM {self._table(parent)} WHERE {column} IS NOT NULL)"
        n = int(self._ask(f"SELECT COUNT(*) AS n FROM {name}{rest}", [])[0]["n"])
        if n:
            self._again(lambda _: self._run(f"DELETE FROM {name}{rest}", []))
        return n

    # -- sources: read-only ---------------------------------------------------
    def describe_source(self, location: str) -> list[dict]:
        raise NotImplementedError

    def read_source(self, location: str, time_column: str | None = None, since: str | None = None,
                    limit: int | None = None) -> list[dict]:
        check_location(location)
        params: list = []
        sql = f"SELECT * FROM {location}"
        if time_column and since:
            if not _NAME.fullmatch(time_column):
                raise StoreError("time column must be a top-level column")
            params.append(self._enc("ts", since))
            sql += f" WHERE {time_column} > {self._ph(0)}"
        if time_column and _NAME.fullmatch(time_column):
            sql += f" ORDER BY {time_column}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return self._ask(sql, params)

    def count_source(self, location: str) -> int:
        check_location(location)
        return int(self._ask(f"SELECT COUNT(*) AS n FROM {location}", [])[0]["n"])


def day_column(table: str) -> str | None:
    """The column that says when a row of this table happened."""
    return next((c for c in ("time", "opened_at", "created_at", "at") if c in TABLES[table]["columns"]), None)


class SqliteStore(Store):
    dialect = "sqlite"
    busy = False

    def __init__(self, path: str = ":memory:"):
        self.path = path
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")

    def _run(self, sql: str, params: list) -> list[dict]:
        with self._lock:
            self.statements += 1
            _mine.n = getattr(_mine, "n", 0) + 1
            try:
                cur = self._db.execute(sql, params)
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc) or "busy" in str(exc):          # another process holds the file: nothing was written
                    raise WriteConflict(type(exc).__name__) from exc
                raise
            rows = [dict(r) for r in cur.fetchall()] if cur.description else []
            _mine.changed = cur.rowcount if cur.rowcount >= 0 else None
            self._db.commit()
            return rows

    def _columns(self, table: str) -> list[str]:
        return [r["name"] for r in self._run(f"PRAGMA table_info({table})", [])]

    def copy_out(self, copy_id: str, tables: list[str]) -> None:
        with self._lock:                # one transaction: every table as it was at the same moment
            self._db.execute("BEGIN")
            try:
                for t in tables:
                    self._db.execute(f"DROP TABLE IF EXISTS {self._copy(copy_id, t)}")
                    self._db.execute(f"CREATE TABLE {self._copy(copy_id, t)} AS SELECT * FROM {self._table(t)}")
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise

    def _names(self) -> list[str]:
        return [r["name"] for r in self._ask("SELECT name FROM sqlite_master WHERE type = 'table'")]

    def _copy_columns(self, copy: str) -> list[str]:
        return self._columns(copy)

    def _replace(self, name: str, cols: str, copy: str) -> None:
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute(f"DELETE FROM {name}")
                self._db.execute(f"INSERT INTO {name} ({cols}) SELECT {cols} FROM {copy}")
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise

    def describe_source(self, location: str) -> list[dict]:
        check_location(location)
        rows = self._run(f"PRAGMA table_info({location})", [])
        if not rows:
            raise StoreError(f"table {location} not found")
        return [{"name": r["name"], "type": r["type"] or "TEXT"} for r in rows]

    def create_source(self, name: str, rows: list[dict]) -> None:
        """Fixtures only: load an invented source table."""
        check_location(name)
        cols = list(rows[0])
        self._run(f"DROP TABLE IF EXISTS {name}", [])
        self._run(f"CREATE TABLE {name} ({', '.join(c + ' TEXT' for c in cols)})", [])
        self.append_source(name, rows)

    def append_source(self, name: str, rows: list[dict]) -> None:
        cols = list(rows[0])
        enc = lambda v: json.dumps(v) if isinstance(v, (dict, list)) else v  # noqa: E731
        with self._lock:
            self._db.executemany(
                f"INSERT INTO {name} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                [[enc(r.get(c)) for c in cols] for r in rows])
            self._db.commit()


class DatabricksStore(Store):
    """Unity Catalog tables through a SQL warehouse.

    UNTESTED in a workspace. Authentication comes from the environment the code
    runs in (a Databricks App, a job, or a local CLI profile); no host name is
    written anywhere in this repository.
    """
    dialect = "databricks"
    max_params = 240        # the SQL connector allows about 255 parameter markers in one statement
    max_in = 200

    def __init__(self, cfg, access_token: str | None = None):
        self.cfg = cfg
        self.catalog = cfg.get("catalog")
        self.schemas = cfg.get("schemas")
        self._token = access_token
        self._pool()

    POOL = 8                # connections held at once: a warehouse answers them side by side, and one slow page must not hold up the others
    SLOT_WAIT = 60.0        # seconds to wait for a free one

    def _pool(self) -> None:
        self._lock = threading.Lock()                   # held to count, or to take or return a connection; never while a statement runs
        self._idle: list = []
        self._slots = threading.BoundedSemaphore(self.POOL)

    @property
    def busy(self) -> bool:
        """Whether every connection is at work at this moment."""
        if free := self._slots.acquire(blocking=False):
            self._slots.release()
        return not free

    def with_token(self, access_token: str) -> "DatabricksStore":
        """A store that reads with the signed-in person's own rights (restricted tier)."""
        return DatabricksStore(self.cfg, access_token)

    def close(self) -> None:
        with self._lock:
            idle, self._idle = self._idle, []
        for conn in idle:
            try:
                conn.close()
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def copy_out(self, copy_id: str, tables: list[str]) -> None:
        """Copy every table as it was at one moment, as nearly as Delta allows: the versions are all read first (seconds),
        then each table is cloned at its version, however long that takes and whoever writes meanwhile."""
        at = {t: int(self._ask(f"DESCRIBE HISTORY {self._table(t)} LIMIT 1")[0]["version"]) for t in tables}
        for t in tables:
            self._ask(f"CREATE OR REPLACE TABLE {self._copy(copy_id, t)} DEEP CLONE {self._table(t)} VERSION AS OF {at[t]}")

    def _copy_columns(self, copy: str) -> list[str]:
        return self._described(copy)

    def _names(self) -> list[str]:
        return [r["tableName"] for schema in dict.fromkeys(self.schemas.values()) for r in self._ask(f"SHOW TABLES IN `{self.catalog}`.`{schema}` LIKE '*__copy_*'")]

    def _replace(self, name: str, cols: str, copy: str) -> None:
        self._ask(f"INSERT OVERWRITE {name} ({cols}) SELECT {cols} FROM {copy}")       # one commit: the table is never seen empty

    def _connect(self):
        """A new connection."""
        from databricks import sql  # type: ignore
        from databricks.sdk.core import Config as SdkConfig  # type: ignore
        sdk = SdkConfig()
        wid = os.environ.get(self.cfg.get("warehouse_id_env", "DATABRICKS_WAREHOUSE_ID"), "")
        if not wid:
            raise StoreError("no SQL warehouse id in the environment")
        kw = {"server_hostname": sdk.host.replace("https://", ""), "http_path": f"/sql/1.0/warehouses/{wid}"}
        if self._token:
            kw["access_token"] = self._token
        else:
            kw["credentials_provider"] = lambda: sdk.authenticate
        # The connector would go on trying one request for 15 minutes, half a worker's lease. The store tries again itself.
        return sql.connect(**kw, _retry_stop_after_attempts_duration=60, _socket_timeout=300)

    @staticmethod
    def _bound(params: list):
        """The values as the connector takes them. Left to itself it sends a decimal number in single precision (0.7 arrives as
        0.699999988), so a number with decimals says that it is a double."""
        if not any(type(v) is float for v in params):
            return {f"p{i}": v for i, v in enumerate(params)}
        from databricks.sql.parameters import native  # type: ignore
        return [(native.DoubleParameter if type(v) is float else native.dbsql_parameter_from_primitive)(value=v, name=f"p{i}") for i, v in enumerate(params)]

    def _table(self, table: str) -> str:
        return f"`{self.catalog}`.`{self.schemas[TABLES[table]['tier']]}`.`{table}`"

    def _ph(self, i: int) -> str:
        return f":p{i}"

    def _text(self, column: str) -> str:
        return f"CAST(CONVERT_TIMEZONE('UTC', {column}) AS STRING)"         # whatever time zone the session is in

    def _run(self, sql: str, params: list) -> list[dict]:
        reading = sql.lstrip()[:8].upper().startswith(("SELECT", "DESCRIBE", "SHOW"))
        if not self._slots.acquire(timeout=self.SLOT_WAIT):
            raise StoreUnavailable("every connection is in use", maybe_applied=False)
        conn, sent, keep = None, False, True
        try:
            with self._lock:
                self.statements += 1
                conn = self._idle.pop() if self._idle else None
            _mine.n = getattr(_mine, "n", 0) + 1
            bound = self._bound(params)
            conn = conn or self._connect()
            with conn.cursor() as cur:
                sent = True
                cur.execute(sql, bound)
                if not cur.description:
                    return []
                names = [d[0] for d in cur.description]
                return [dict(zip(names, [self._plain(v) for v in row])) for row in cur.fetchall()]
        except Exception as exc:
            if conflict(exc):       # the commit lost a race with another writer and was not applied
                raise WriteConflict(type(exc).__name__) from exc
            if not _lost_connection(exc):
                raise
            # The warehouse restarted, the session expired or the network failed. The idle connections are as old as this one:
            # all of them are let go, and the next statement opens a new one. Only the kind of error is passed on, because its
            # text can quote the statement.
            keep = False
            self.close()
            raise StoreUnavailable(type(exc).__name__, maybe_applied=sent and not reading) from exc
        finally:
            if conn is not None:
                if keep:
                    with self._lock:
                        self._idle.append(conn)
                else:
                    try:
                        conn.close()
                    except Exception:
                        pass
            self._slots.release()

    def _columns(self, table: str) -> list[str]:
        return self._described(self._table(table))

    def _described(self, name: str) -> list[str]:
        out = []
        for r in self._ask(f"DESCRIBE TABLE {name}"):
            name = r.get("col_name") or ""
            if not name or name.startswith("#"):
                break
            out.append(name)
        return out

    def _protect(self, table: str) -> bool:
        rows = self._run(f"SHOW TBLPROPERTIES {self._table(table)}", [])
        if any(r.get("key") == "delta.appendOnly" and str(r.get("value")).lower() == "true" for r in rows):
            return False
        self._run(f"ALTER TABLE {self._table(table)} SET TBLPROPERTIES ('delta.appendOnly' = 'true')", [])
        return True

    def _typed(self, table: str, names: list[str], row: dict, params: list) -> str:
        from board.schema import DELTA_TYPES
        cols, parts = TABLES[table]["columns"], []
        for c in names:
            params.append(self._enc(cols[c], row.get(c)))
            parts.append(f"CAST({self._ph(len(params) - 1)} AS {DELTA_TYPES[cols[c]]}) AS {c}")
        return "SELECT " + ", ".join(parts)

    def _merge(self, table: str, names: list[str], rows: list[dict]) -> None:
        """One atomic statement: Delta has no primary keys, so insert-or-update must be a MERGE."""
        key, params = TABLES[table]["key"], []
        rows_sql = " UNION ALL ".join(self._typed(table, names, r, params) for r in rows)
        sets = ", ".join(f"t.{c} = s.{c}" for c in names if c != key)
        sql = (f"MERGE INTO {self._table(table)} t USING ({rows_sql}) s ON t.{key} = s.{key} "
               + (f"WHEN MATCHED THEN UPDATE SET {sets} " if sets else "")
               + f"WHEN NOT MATCHED THEN INSERT ({', '.join(names)}) VALUES ({', '.join('s.' + c for c in names)})")
        self._again(lambda _: self._run(sql, params))

    def _insert_absent(self, table, names, key, rows) -> int | None:
        params: list = []
        picked = " UNION ALL ".join(self._typed(table, names, r, params) for r in rows)
        return self._write(f"MERGE INTO {self._table(table)} t USING ({picked}) s ON t.{key} = s.{key} "
                  f"WHEN NOT MATCHED THEN INSERT ({', '.join(names)}) VALUES ({', '.join('s.' + c for c in names)})", params)

    def upsert(self, table: str, row: dict) -> None:
        self._touched(table)
        if TABLES[table].get("append_only"):
            raise StoreError(f"{table} is append-only")
        unknown = set(row) - set(TABLES[table]["columns"])
        if unknown:
            raise StoreError(f"{table}: unknown columns {sorted(unknown)}")
        self._merge(table, list(row), [row])

    def upsert_many(self, table: str, rows: list[dict]) -> int:
        self._touched(table)
        if TABLES[table].get("append_only"):
            raise StoreError(f"{table} is append-only")
        key, names = TABLES[table]["key"], list(TABLES[table]["columns"])
        latest = list({r[key]: r for r in rows}.values())
        step = max(1, self.max_params // len(names))
        for i in range(0, len(latest), step):
            self._merge(table, names, latest[i:i + step])
        return len(latest)

    @staticmethod
    def _plain(v):
        if hasattr(v, "asDict"):
            return v.asDict(recursive=True)
        if isinstance(v, datetime):
            return util.iso(v)
        return v

    def ensure_schema(self) -> list[str]:
        for schema in self.schemas.values():
            self._run(f"CREATE SCHEMA IF NOT EXISTS `{self.catalog}`.`{schema}`", [])
        return super().ensure_schema()

    def describe_source(self, location: str) -> list[dict]:
        check_location(location)
        rows = self._ask(f"DESCRIBE TABLE {location}")
        out = []
        for r in rows:
            name = r.get("col_name") or ""
            if not name or name.startswith("#"):
                break
            out.append({"name": name, "type": r.get("data_type") or ""})
        return out


def open_store(cfg) -> Store:
    if cfg.sim:
        path = os.environ.get("ARBITER_DB", str(cfg.path.parent.parent / ".arbiter" / "arbiter.db") if cfg.path else ":memory:")
        if path != ":memory:":
            os.makedirs(os.path.dirname(path), exist_ok=True)
        store: Store = SqliteStore(path)
    else:
        store = DatabricksStore(cfg)
    return store
