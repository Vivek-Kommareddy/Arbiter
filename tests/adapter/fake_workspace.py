"""A small invented workspace on 127.0.0.1, for the adapter's tests. It is not Databricks and proves nothing about it.

It speaks the shapes the adapter expects (MCP tools/call, Jobs, model serving, SQL Statements, table metadata), answers
from plain Python tables, and can be told to fail: `fail(route, kind, after, times)`. SQL that Arbiter builds is run for
real, on SQLite, so its meaning is checked and not only its text. Reply shapes are guesses until a real workspace is
seen (docs/untested.md U3, U5, U6, U19, U24, U41 to U46).
"""
from __future__ import annotations

import json
import re
import socket
import sqlite3
import struct
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import sqlglot
from sqlglot import exp

from core.store import SqliteStore

ROUTES = {"/api/2.0/mcp/genie-one": "genie", "/api/2.0/mcp/ontology": "ontology", "/api/2.2/jobs": "jobs", "/serving-endpoints": "models", "/api/2.0/sql": "sql", "/hook": "hook"}
OUTAGES = ("http_429", "http_503", "hang", "drip", "reset", "cut_short", "cut_stream", "bad_json", "wrong_shape", "http_524", "told")       # none of these is an answer


class FakeWorkspace:
    def __init__(self):
        self.log: list[dict] = []               # every request, in order
        self.failures: list[dict] = []
        self.seen: dict[str, int] = {}
        self.genie = lambda question, who: {"content": [{"type": "text", "text": "Net revenue was $10."}], "structuredContent": {"cited_assets": [], "agent": None}}
        self.ontology = lambda query: {"content": [], "structuredContent": {}}
        self.checker = lambda parameters: '{"value": 10}'
        self.model = lambda prompt: "{}"
        self.runs: dict[int, dict] = {}
        self.polls = 1                          # how many polls a run takes to finish
        self.ends = ("TERMINATED", "SUCCESS")
        self.stream = False                     # reply to MCP calls as an event stream
        self.sql = SqlTables()
        self.statement_polls = 0
        self.statements: dict[str, dict] = {}
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                outer._serve(self)

            do_POST = do_GET
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *a: None
        self.host = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def reset(self):
        self.log, self.failures, self.seen = [], [], {}

    def fail(self, route: str, kind: str, after: int = 0, times: int = 10 ** 6, retry_after: str | None = None):
        """From request number `after` (from 0) on this route, fail `times` requests in a row."""
        self.failures.append({"route": route, "kind": kind, "from": after, "to": after + times, "retry_after": retry_after})

    def calls(self, route: str) -> list[dict]:
        return [r for r in self.log if r["route"] == route]

    # -- serving -------------------------------------------------------------------
    def _serve(self, h):
        body = json.loads(h.rfile.read(int(h.headers.get("Content-Length") or 0)) or b"null")
        route = next((r for p, r in ROUTES.items() if h.path.startswith(p)), "other")
        with self._lock:
            n = self.seen[route] = self.seen.get(route, -1) + 1
            self.log.append({"route": route, "method": h.command, "path": h.path, "body": body, "who": (h.headers.get("Authorization") or "")[7:], "headers": dict(h.headers)})
        bad = next((f for f in self.failures if f["route"] == route and f["from"] <= n < f["to"]), None)
        kind = bad["kind"] if bad else None
        if kind and kind.startswith("http_"):
            more = {"Retry-After": bad["retry_after"]} if bad["retry_after"] else {"Location": self.host + "/elsewhere"} if kind.startswith("http_3") else {}
            return self._write(h, int(kind[5:]), '{"message": "invented failure"}', more)
        if kind == "hang":
            h.close_connection = True
            time.sleep(1.2)
            return None
        if kind == "reset":
            h.close_connection = True
            h.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            h.connection.close()
            return None
        status, out = (200, self._told(route, h.path, body)) if kind == "told" else self._answer(route, h.path, body, (h.headers.get("Authorization") or "")[7:])
        if kind == "wrong_shape":
            out = [out]
        elif kind == "isError":
            out["result"] = {"content": [{"type": "text", "text": bad["retry_after"] or "Error: rate limit exceeded"}], "isError": True}
        text = json.dumps(out)
        if kind == "bad_json":
            text = text[: len(text) // 2]
        if route in ("genie", "ontology") and (self.stream or kind == "cut_stream"):
            started = "event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 1}}) + "\n\n"
            return self._write(h, 200, started if kind == "cut_stream" else started + f"event: message\ndata: {text}\n\n", {"Content-Type": "text/event-stream"})
        if kind in ("cut_short", "cut_stream"):
            return self._write(h, 200, text, cut=True)
        if kind == "drip":
            return self._write(h, 200, text, drip=True)
        return self._write(h, status, text)

    @staticmethod
    def _told(route, path, body):
        """An outage reported inside a reply that is well formed and says 200."""
        if route in ("genie", "ontology"):
            text = "The request timed out. Please try again." if route == "genie" else "Internal server error (500)"
            return {"jsonrpc": "2.0", "id": body["id"], "result": {"content": [{"type": "text", "text": text}], "isError": True}}
        if route == "sql":
            return {"statement_id": "stmt-0", "status": {"state": "FAILED", "error": {"error_code": "BAD_REQUEST", "message": "[SERVICE_TEMPORARILY_UNAVAILABLE] Try again."}}}
        if route == "jobs" and "runs/get?" in path:
            return {"status": {"state": "TERMINATED", "termination_details": {"code": "CLOUD_FAILURE"}}}
        return {"error": "internal error", "metadata": {}}

    @staticmethod
    def _write(h, status, text, headers=None, cut=False, drip=False):
        data = text.encode()
        try:
            h.send_response(status)
            for k, v in {"Content-Type": "application/json", **(headers or {}), "Content-Length": str(len(data))}.items():
                h.send_header(k, v)
            h.end_headers()
            if drip:
                for b in data[:8]:
                    h.wfile.write(bytes([b]))
                    h.wfile.flush()
                    time.sleep(0.15)
                h.close_connection = True
                return
            h.wfile.write(data[: len(data) // 2] if cut else data)
            h.wfile.flush()
            if cut:
                h.close_connection = True
        except OSError:
            h.close_connection = True

    def _answer(self, route, path, body, who):
        if route in ("genie", "ontology"):
            args = body["params"]["arguments"]
            result = self.genie(args["question"], who) if route == "genie" else {"structuredContent": {"page_id": "page-1"}} if "title" in args else self.ontology(args["query"])
            return 200, {"jsonrpc": "2.0", "id": body["id"], "result": result} if not isinstance(result, Exception) else {"jsonrpc": "2.0", "id": body["id"], "error": {"code": result.args[0], "message": "x"}}
        if route == "models":
            return 200, {"choices": [{"message": {"role": "assistant", "content": self.model(body["messages"][0]["content"])}}]}
        if route == "jobs":
            return self._jobs(path, body)
        if route == "sql":
            return self._sql(path, body)
        return 200, {}

    def _jobs(self, path, body):
        if path.endswith("run-now"):
            token = body.get("idempotency_token")
            with self._lock:
                for i, r in self.runs.items():
                    if token and r["token"] == token:
                        return 200, {"run_id": i}
                i = len(self.runs) + 1
                self.runs[i] = {"token": token, "parameters": body["job_parameters"], "polls": 0, "cancelled": False}
            return 200, {"run_id": i, "number_in_job": i}
        if path.endswith("cancel"):
            self.runs[body["run_id"]]["cancelled"] = True
            return 200, {}
        run = self.runs[int(re.search(r"run_id=(\d+)", path).group(1))]
        about = {"job_id": 1, "overriding_parameters": {"job_parameters": run["parameters"]}}       # a real reply repeats the parameters too
        if "get-output" in path:
            return 200, {"metadata": about, "notebook_output": {"result": self.checker(run["parameters"]), "truncated": False}}
        run["polls"] += 1
        done = run["polls"] >= self.polls
        ends = self.ends(run) if callable(self.ends) else self.ends
        return 200, {**about, "status": {"state": ends[0], "termination_details": {"code": ends[1]}} if done else {"state": "RUNNING"}, "tasks": [{"run_id": int(re.search(r"run_id=(\d+)", path).group(1))}]}

    def _sql(self, path, body):
        if path.endswith("/cancel"):
            self.statements[path.split("/")[-2]]["cancelled"] = True
            return 200, {}
        if path.endswith("/statements"):
            i = f"stmt-{len(self.statements) + 1}"
            self.statements[i] = {"body": body, "polls": 0, "cancelled": False}
        else:
            i = path.split("/")[-1]
            self.statements[i]["polls"] += 1
        s = self.statements[i]
        if s["polls"] < self.statement_polls:
            return 200, {"statement_id": i, "status": {"state": "RUNNING"}}
        try:
            rows = self.sql.run(s["body"]["statement"], s["body"].get("parameters") or [])
        except SqlError as e:
            return 200, {"statement_id": i, "status": {"state": "FAILED", "error": {"error_code": e.args[0], "message": e.args[1]}}}
        return 200, {"statement_id": i, "status": {"state": "SUCCEEDED"}, "manifest": {"truncated": False}, "result": {"data_array": rows}}


class SqlError(Exception):
    pass


class SqlTables:
    """Certified tables and metric views, run on SQLite. `versions` holds a table as it stood from a time on."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)       # a column that is not there is an error here, too
        self.lock = threading.Lock()
        self.versions: dict[str, list[tuple[str, str]]] = {}
        self.views: dict[str, dict] = {}        # full name -> {"base", "measures": {name: expr}, "yaml"}

    def table(self, name: str, columns: dict, rows: list[tuple], since: str | None = None):
        real = name.replace(".", "__") + (f"__{len(self.versions.get(name, []))}" if since else "")
        self.db.execute(f"DROP TABLE IF EXISTS {real}")
        self.db.execute(f"CREATE TABLE {real} ({', '.join(f'{c} {t}' for c, t in columns.items())})")
        if rows:
            self.db.executemany(f"INSERT INTO {real} VALUES ({', '.join('?' * len(columns))})", rows)
        if since:
            self.versions.setdefault(name, []).append((since, real))

    def view(self, name: str, base: str, measures: dict, yaml: str = ""):
        self.views[name] = {"base": base, "measures": measures, "yaml": yaml}

    def run(self, sql: str, params: list[dict]) -> list[list]:
        about = re.fullmatch(r"DESCRIBE TABLE EXTENDED (\S+) AS JSON", sql)
        if about:
            name = about.group(1).replace("`", "")
            if name not in self.views:
                raise SqlError("BAD_REQUEST", "[TABLE_OR_VIEW_NOT_FOUND]")
            return [[json.dumps({"table_name": name, "type": "METRIC_VIEW", "view_text": self.views[name]["yaml"]})]]
        found = sqlglot.parse(sql, dialect="databricks")
        assert len(found) == 1 and isinstance(found[0], exp.Select), "one SELECT and nothing else"
        tree = found[0]
        values = {p["name"]: {"BIGINT": int, "DOUBLE": float, "BOOLEAN": lambda v: int(v == "true")}.get(p["type"], str)(p["value"]) for p in params}
        measures: dict = {}
        for t in list(tree.find_all(exp.Table)):
            name = ".".join(p for p in (t.catalog, t.db, t.name) if p)
            real, version = name.replace(".", "__"), t.args.get("version")
            if name in self.views:
                measures, real = self.views[name]["measures"], self.views[name]["base"].replace(".", "__")
            elif name in self.versions:
                as_of = values.get(version.find(exp.Placeholder).name) if version else "9999"
                past = [r for since, r in self.versions[name] if since <= as_of]
                if not past:
                    raise SqlError("BAD_REQUEST", "[DELTA_TIMESTAMP_EARLIER_THAN_COMMIT_RETENTION]")
                real = past[-1]
            new = exp.table_(real, alias=t.alias or None)
            if t.args.get("joins"):
                new.set("joins", t.args["joins"])
            t.replace(new)
        for f in list(tree.find_all(exp.Anonymous)):
            if f.name.upper() == "MEASURE":
                f.replace(sqlglot.parse_one(measures[f.expressions[0].name]))
        with self.lock:
            try:
                rows = self.db.execute(tree.sql(dialect="sqlite"), {k: v for k, v in values.items() if f":{k}" in tree.sql(dialect="sqlite")}).fetchall()
            except sqlite3.Error as e:
                raise SqlError("BAD_REQUEST", str(e)) from None
        return [[None if v is None else str(v) for v in r] for r in rows]


class Lakehouse(SqliteStore):
    """Arbiter's own tables on SQLite, and beside them the metadata a warehouse would give: table history,
    information_schema, lineage and policies, each from plain rows."""

    def __init__(self, path=":memory:"):
        super().__init__(path)
        self.meta = sqlite3.connect(":memory:", check_same_thread=False)
        self.meta.row_factory = sqlite3.Row
        for name, cols in {"tables": "table_catalog, table_schema, table_name, table_type", "views": "table_catalog, table_schema, table_name, view_definition",
                           "row_filters": "table_catalog, table_schema, table_name, filter_name", "column_masks": "table_catalog, table_schema, table_name, column_name, mask_name",
                           "table_lineage": "source_table_full_name, target_table_full_name, event_time",
                           "column_lineage": "source_table_full_name, target_table_full_name, target_column_name, event_time"}.items():
            self.meta.execute(f"CREATE TABLE {name} ({cols})")
        self.commits: dict[str, list[dict]] = {}
        self.policies: dict[str, list[dict]] | None = {}        # None: this workspace does not know the statement
        self.errors: dict[str, Exception] = {}                  # a word in a statement -> what it raises
        self.asked: list[str] = []

    def add(self, table: str, *rows):
        for r in rows:
            self.meta.execute(f"INSERT INTO {table} VALUES ({', '.join('?' * len(r))})", r)

    def _run(self, sql, params):
        if not re.match(r"DESCRIBE HISTORY|SHOW EFFECTIVE|SELECT .* FROM (`?\w[\w-]*`?\.information_schema|system\.access)\.", sql):
            return super()._run(sql, params)
        self.asked.append(sql)
        for word, exc in self.errors.items():
            if word in sql:
                raise exc
        if sql.startswith("DESCRIBE HISTORY"):
            name, limit = re.fullmatch(r"DESCRIBE HISTORY (\S+) LIMIT (\d+)", sql).groups()
            name = name.replace("`", "")
            if name not in self.commits:
                raise RuntimeError("ServerOperationError [TABLE_OR_VIEW_NOT_FOUND]")
            return sorted(self.commits[name], key=lambda c: -c["version"])[: int(limit)]
        if sql.startswith("SHOW EFFECTIVE"):
            if self.policies is None:
                raise RuntimeError("ServerOperationError [PARSE_SYNTAX_ERROR]")
            return self.policies.get(sql.split(" ON TABLE ")[1].replace("`", ""), [])
        plain = re.sub(r"(?:`?[\w-]+`?\.information_schema|system\.access)\.", "", sql)
        return [dict(r) for r in self.meta.execute(plain, params).fetchall()]


def install_sdk(monkeypatch, host: str):
    """A stand-in for the workspace client library: a host, and a header that names who is calling."""
    class Config:
        def __init__(self, host=None, client_id=None, client_secret=None):
            self.host, self.client_id = host or globals()["_HOST"], client_id

        def authenticate(self):
            return {"Authorization": f"Bearer {self.client_id or 'job'}"}
    globals()["_HOST"] = host
    core = types.ModuleType("databricks.sdk.core")
    core.Config = Config
    sdk, top = types.ModuleType("databricks.sdk"), types.ModuleType("databricks")
    sdk.core, top.sdk = core, sdk
    for name, mod in {"databricks": top, "databricks.sdk": sdk, "databricks.sdk.core": core}.items():
        monkeypatch.setitem(sys.modules, name, mod)


def commit(version: int, at: str, op: str, rows: int | None = 100, /, **parameters) -> dict:
    metrics = {} if rows is None else {"numTargetRowsInserted": str(rows), "numTargetRowsUpdated": "0", "numTargetRowsDeleted": "0", "numOutputRows": "99999"} if op == "MERGE" else {"numOutputRows": str(rows)}
    return {"version": version, "timestamp": at, "operation": op, "operationParameters": parameters, "operationMetrics": metrics}
