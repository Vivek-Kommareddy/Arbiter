"""One small table store with two backends.

`SqliteStore` runs tests and the local demo on invented data. `DatabricksStore`
reads and writes Unity Catalog tables through a SQL warehouse. Both expose the
same few calls, so no other module contains SQL for the board.

The source tables (traces, annotations, audit logs) are only ever read.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from datetime import datetime

from board.schema import TABLES, ddl
from core import util

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LOCATION = re.compile(r"^`?[A-Za-z_][\w\-]*`?(\.`?[A-Za-z_][\w\-]*`?){0,2}$")
_OPS = {"=", "!=", "<", "<=", ">", ">=", "in", "like"}


class StoreError(RuntimeError):
    pass


def check_location(location: str) -> str:
    """A source location must be a plain one-, two- or three-part table name."""
    if not location or not _LOCATION.match(location):
        raise StoreError(f"not a valid table location: {location!r}")
    return location


class Store:
    dialect = "sqlite"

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
    def ensure_schema(self) -> None:
        for t in TABLES:
            self._run(ddl(t, self.dialect, self._table(t)), [])

    def insert(self, table: str, rows: list[dict] | dict) -> int:
        rows = [rows] if isinstance(rows, dict) else list(rows)
        if not rows:
            return 0
        cols = TABLES[table]["columns"]
        names = list(cols)
        for start in range(0, len(rows), 200):
            params: list = []
            groups = []
            for r in rows[start:start + 200]:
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

    def select(self, table: str, where: dict | None = None, order: str | None = None,
               limit: int | None = None, columns: list[str] | None = None) -> list[dict]:
        cols = TABLES[table]["columns"]
        names = columns or list(cols)
        params: list = []
        sql = f"SELECT {', '.join(names)} FROM {self._table(table)}" + self._where(table, where, params)
        if order:
            col, _, direction = order.partition(" ")
            if col not in cols or direction.lower() not in ("", "asc", "desc"):
                raise StoreError(f"bad order {order!r}")
            sql += f" ORDER BY {col} {direction}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [{c: self._dec(cols[c], r.get(c)) for c in names} for r in self._run(sql, params)]

    def get(self, table: str, key) -> dict | None:
        rows = self.select(table, {TABLES[table]["key"]: key}, limit=1)
        return rows[0] if rows else None

    def count(self, table: str, where: dict | None = None) -> int:
        params: list = []
        rows = self._run(f"SELECT COUNT(*) AS n FROM {self._table(table)}" + self._where(table, where, params), params)
        return int(rows[0]["n"])

    def update(self, table: str, where: dict, values: dict) -> None:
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

    def delete(self, table: str, where: dict) -> None:
        if TABLES[table].get("append_only"):
            raise StoreError(f"{table} is append-only")
        if not where:
            raise StoreError("refusing to delete without a condition")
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
            cur = self._db.execute(sql, params)
            rows = [dict(r) for r in cur.fetchall()] if cur.description else []
            self._db.commit()
            return rows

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
        with self._lock:
            with self._connect().cursor() as cur:
                cur.execute(sql, {f"p{i}": v for i, v in enumerate(params)})
                if not cur.description:
                    return []
                names = [d[0] for d in cur.description]
                return [dict(zip(names, [self._plain(v) for v in row])) for row in cur.fetchall()]

    @staticmethod
    def _plain(v):
        if hasattr(v, "asDict"):
            return v.asDict(recursive=True)
        if isinstance(v, datetime):
            return util.iso(v)
        return v

    def ensure_schema(self) -> None:
        for schema in self.schemas.values():
            self._run(f"CREATE SCHEMA IF NOT EXISTS `{self.catalog}`.`{schema}`", [])
        super().ensure_schema()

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
