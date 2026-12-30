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
from datetime import datetime

from board.schema import TABLES, ddl
from core import util

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PART = r"(?:[A-Za-z_][A-Za-z0-9_]*|`[A-Za-z0-9_][A-Za-z0-9_\- ]*`)"
_LOCATION = re.compile(rf"^{_PART}(?:\.{_PART}){{0,2}}$")
_mine = threading.local()
_OPS = {"=", "!=", "<", "<=", ">", ">=", "in", "like"}


class StoreError(RuntimeError):
    pass


class WriteConflict(StoreError):
    """Another writer changed the same rows first. Nothing was written by this statement."""


_CONFLICTS = ("ConcurrentAppend", "ConcurrentDelete", "ConcurrentWrite", "ConcurrentTransaction", "MetadataChanged", "ProtocolChanged",
              "DELTA_CONCURRENT", "concurrent update", "database is locked")
_LOST = ("invalid session", "session closed", "session expired", "sessionhandle", "connection closed", "connection reset", "connection aborted",
         "connection refused", "cursor is closed", "operationalerror", "temporarily_unavailable", "reset by peer", "broken pipe")


def conflict(exc: Exception) -> bool:
    text = f"{type(exc).__name__} {exc}"
    return isinstance(exc, WriteConflict) or any(m.lower() in text.lower() for m in _CONFLICTS)


def _lost_connection(exc: Exception) -> bool:
    text = f"{type(exc).__name__} {exc}".lower()
    return any(m in text for m in _LOST)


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
        raise NotImplementedError

    def _table(self, table: str) -> str:
        return table

    def _ph(self, i: int) -> str:
        return "?"

    # -- encoding -------------------------------------------------------------
    def _enc(self, kind: str, v):
        if v is None:
            return None
        if kind == "json":
            return json.dumps(v, separators=(",", ":"), default=str)
        if kind == "bool":
            return bool(v) if self.dialect != "sqlite" else int(bool(v))
        if kind == "ts":
            return util.parse_ts(v) if self.dialect != "sqlite" else util.iso(v)
        if kind == "int":
            return int(v)
        if kind == "float":
            return float(v)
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
            self._run(ddl(t, self.dialect, self._table(t)), [])
            have = {c.lower() for c in self._columns(t)}
            for col, kind in TABLES[t]["columns"].items():
                if have and col.lower() not in have:
                    self._run(f"ALTER TABLE {self._table(t)} ADD COLUMN {col} {types[kind]}", [])
                    changes.append(f"{t}.{col}")
        return changes

    def _columns(self, table: str) -> list[str]:
        return []

    def insert(self, table: str, rows: list[dict] | dict) -> int:
        self._touched(table)
        rows = [rows] if isinstance(rows, dict) else list(rows)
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
            self._run(f"INSERT INTO {self._table(table)} ({', '.join(names)}) VALUES {', '.join(groups)}", params)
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
            self._insert_absent(table, names, key, rows[start:start + step])

    def _insert_absent(self, table, names, key, rows) -> None:
        cols, params, groups = TABLES[table]["columns"], [], []
        for r in rows:
            marks = []
            for c in names:
                params.append(self._enc(cols[c], r.get(c)))
                marks.append(self._ph(len(params) - 1))
            groups.append("(" + ", ".join(marks) + ")")
        self._run(f"INSERT OR IGNORE INTO {self._table(table)} ({', '.join(names)}) VALUES {', '.join(groups)}", params)

    def total(self, table: str, column: str, where: dict | None = None) -> float:
        if TABLES[table]["columns"].get(column) not in ("int", "float"):
            raise StoreError(f"{table}.{column} is not a number")
        params: list = []
        rows = self._run(f"SELECT SUM({column}) AS n FROM {self._table(table)}" + self._where(table, where, params), params)
        return float(rows[0]["n"] or 0)

    def select(self, table: str, where: dict | None = None, order: str | None = None,
               limit: int | None = None, columns: list[str] | None = None, offset: int | None = None) -> list[dict]:
        cols = TABLES[table]["columns"]
        names = columns or list(cols)
        long = next((c for c, cond in (where or {}).items() if isinstance(cond, tuple) and cond[0] == "in" and len(list(cond[1])) > self.max_in), None)
        if long:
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
        return [{c: self._dec(cols[c], r.get(c)) for c in names} for r in self._run(sql, params)]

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
            rows = self.select(table, {"key": key}, limit=1)
            cache[key] = (time.time(), rows[0] if rows else None)
            return copy.deepcopy(cache[key][1])
        rows = self.select(table, {TABLES[table]["key"]: key}, limit=1)
        return rows[0] if rows else None

    def _touched(self, table: str) -> None:
        if table == "settings":
            self.__dict__.setdefault("_settings", {}).clear()

    def count(self, table: str, where: dict | None = None) -> int:
        params: list = []
        rows = self._run(f"SELECT COUNT(*) AS n FROM {self._table(table)}" + self._where(table, where, params), params)
        return int(rows[0]["n"])

    def update(self, table: str, where: dict, values: dict) -> None:
        self._touched(table)
        if TABLES[table].get("append_only"):
            raise StoreError(f"{table} is append-only")
        cols = TABLES[table]["columns"]
        params: list = []
        sets = []
        for c, v in values.items():
            if c not in cols:
                raise StoreError(f"{table} has no column {c}")
            params.append(self._enc(cols[c], v))
            sets.append(f"{c} = {self._ph(len(params) - 1)}")
        self._run(f"UPDATE {self._table(table)} SET {', '.join(sets)}" + self._where(table, where, params), params)

    def upsert(self, table: str, row: dict) -> None:
        key = TABLES[table]["key"]
        if self.get(table, row[key]) is None:
            self.insert(table, row)
        else:
            self.update(table, {key: row[key]}, {k: v for k, v in row.items() if k != key})

    def upsert_many(self, table: str, rows: list[dict]) -> int:
        """Replace many whole rows in three statements, however many rows there are."""
        key, rows = TABLES[table]["key"], list(rows)
        if not rows:
            return 0
        latest = {r[key]: r for r in rows}
        self.delete(table, {key: ("in", list(latest))})
        return self.insert(table, list(latest.values()))

    def delete(self, table: str, where: dict) -> None:
        self._touched(table)
        if TABLES[table].get("append_only"):
            raise StoreError(f"{table} is append-only")
        if not where:
            raise StoreError("refusing to delete without a condition")
        long = next((c for c, cond in where.items() if isinstance(cond, tuple) and cond[0] == "in" and len(list(cond[1])) > self.max_in), None)
        if long:
            values = list(dict.fromkeys(where[long][1]))
            for i in range(0, len(values), self.max_in):
                self.delete(table, dict(where, **{long: ("in", values[i:i + self.max_in])}))
            return
        params: list = []
        self._run(f"DELETE FROM {self._table(table)}" + self._where(table, where, params), params)

    # -- sources: read-only ---------------------------------------------------
    def describe_source(self, location: str) -> list[dict]:
        raise NotImplementedError

    def read_source(self, location: str, time_column: str | None = None, since: str | None = None,
                    limit: int | None = None) -> list[dict]:
        check_location(location)
        params: list = []
        sql = f"SELECT * FROM {location}"
        if time_column and since:
            if not _NAME.match(time_column):
                raise StoreError("time column must be a top-level column")
            params.append(self._enc("ts", since))
            sql += f" WHERE {time_column} > {self._ph(0)}"
        if time_column and _NAME.match(time_column):
            sql += f" ORDER BY {time_column}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return self._run(sql, params)

    def count_source(self, location: str) -> int:
        check_location(location)
        return int(self._run(f"SELECT COUNT(*) AS n FROM {location}", [])[0]["n"])


class SqliteStore(Store):
    dialect = "sqlite"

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
            cur = self._db.execute(sql, params)
            rows = [dict(r) for r in cur.fetchall()] if cur.description else []
            self._db.commit()
            return rows

    def _columns(self, table: str) -> list[str]:
        return [r["name"] for r in self._run(f"PRAGMA table_info({table})", [])]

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
        self._lock = threading.RLock()
        self._conn = None

    def with_token(self, access_token: str) -> "DatabricksStore":
        """A store that reads with the signed-in person's own rights (restricted tier)."""
        return DatabricksStore(self.cfg, access_token)

    def close(self) -> None:
        with self._lock:
            conn, self._conn = self._conn, None
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _connect(self):
        if self._conn is None:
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
            self._conn = sql.connect(**kw)
        return self._conn

    def _table(self, table: str) -> str:
        return f"`{self.catalog}`.`{self.schemas[TABLES[table]['tier']]}`.`{table}`"

    def _ph(self, i: int) -> str:
        return f":p{i}"

    def _run(self, sql: str, params: list) -> list[dict]:
        reading = sql.lstrip()[:8].upper().startswith(("SELECT", "DESCRIBE", "SHOW"))
        for attempt in (1, 2):
            with self._lock:
                self.statements += 1
                _mine.n = getattr(_mine, "n", 0) + 1
                try:
                    with self._connect().cursor() as cur:
                        cur.execute(sql, {f"p{i}": v for i, v in enumerate(params)})
                        if not cur.description:
                            return []
                        names = [d[0] for d in cur.description]
                        return [dict(zip(names, [self._plain(v) for v in row])) for row in cur.fetchall()]
                except Exception as exc:
                    if conflict(exc):
                        # The commit lost a race with another writer and was not applied, so sending it again is
                        # safe. A conditional update that lost its race will then simply match no row.
                        if attempt == 1 and not reading:
                            time.sleep(0.2 + random.random() * 0.6)
                            continue
                        raise WriteConflict(type(exc).__name__) from exc
                    if not _lost_connection(exc):
                        raise
                    # The warehouse restarted or the session expired. Open a new connection next time.
                    # A read is tried once more; a write is not, because it may already have been applied.
                    self._conn = None
                    if not reading or attempt == 2:
                        raise
        return []

    def _columns(self, table: str) -> list[str]:
        out = []
        for r in self._run(f"DESCRIBE TABLE {self._table(table)}", []):
            name = r.get("col_name") or ""
            if not name or name.startswith("#"):
                break
            out.append(name)
        return out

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
        self._run(f"MERGE INTO {self._table(table)} t USING ({rows_sql}) s ON t.{key} = s.{key} "
                  + (f"WHEN MATCHED THEN UPDATE SET {sets} " if sets else "")
                  + f"WHEN NOT MATCHED THEN INSERT ({', '.join(names)}) VALUES ({', '.join('s.' + c for c in names)})", params)

    def _insert_absent(self, table, names, key, rows) -> None:
        params: list = []
        picked = " UNION ALL ".join(self._typed(table, names, r, params) for r in rows)
        self._run(f"MERGE INTO {self._table(table)} t USING ({picked}) s ON t.{key} = s.{key} "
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
        rows = self._run(f"DESCRIBE TABLE {location}", [])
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
