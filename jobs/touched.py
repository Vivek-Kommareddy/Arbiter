"""Which lines of the product each test runs, and how long it takes. A pytest plugin that `jobs.suite` and `jobs.mutate` load.

    python -m pytest -p jobs.touched tests/wiring      with ARBITER_TOUCHED=out.json: write what each test touched
                                                       with ARBITER_ONLY=ids.json: run these tests, or test files, only

Lines are noted through `sys.monitoring`, once per test, which costs a few percent. What a shared fixture runs counts for
every test that uses it, though it runs once. What a cache answers counts only for the test that filled it, and what a test
starts in another process is not seen. Time is processor time, so a busy machine does not change it much; time spent waiting is kept beside it.
"""
from __future__ import annotations

import inspect
import json
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = ("core", "agents", "rules", "board", "intake", "app", "jobs", "migrations")
TOOL = sys.monitoring.PROFILER_ID
OUT, ONLY = os.environ.get("ARBITER_TOUCHED"), os.environ.get("ARBITER_ONLY")

_names: dict[str, str | None] = {}
_hits: dict[str, set] = defaultdict(set)        # owner -> {(file, line)}. An owner is a test, a shared fixture, or "import"
_owner: list[str] = ["import"]
_tests: dict[str, dict] = {}
_failed: set[str] = set()
_setup: dict[str, float] = {}                   # processor time of each shared fixture, which is not counted for the test that came first


def product(path: str) -> str | None:
    """The file's name in the repository when it is product code, else None."""
    if path not in _names:
        try:
            name = Path(path).resolve().relative_to(ROOT).as_posix()
        except (ValueError, OSError):
            name = ""
        _names[path] = name if name.startswith(tuple(p + "/" for p in PRODUCT)) and not name.rsplit("/", 1)[-1].startswith("test_") else None
    return _names[path]


def _start(code, offset):
    if product(code.co_filename):
        sys.monitoring.set_local_events(TOOL, code, sys.monitoring.events.LINE)
    return sys.monitoring.DISABLE


def _line(code, line):
    _hits[_owner[-1] if code.co_flags & inspect.CO_OPTIMIZED else "import"].add((product(code.co_filename), line))
    return sys.monitoring.DISABLE


def _hand_over(owner: str | None) -> None:
    """From here on lines belong to `owner`, or to whoever had them before when it is None."""
    _owner.append(owner) if owner else _owner.pop()
    sys.monitoring.restart_events()


def _shared(fixturedef) -> bool:
    return fixturedef.scope != "function"


def _key(fixturedef) -> str:
    return f"fixture {fixturedef.baseid}:{fixturedef.argname}"


def pytest_configure(config):
    if OUT:
        m = sys.monitoring
        m.use_tool_id(TOOL, "arbiter-touched")
        m.register_callback(TOOL, m.events.PY_START, _start)
        m.register_callback(TOOL, m.events.LINE, _line)
        m.set_events(TOOL, m.events.PY_START)


def pytest_collection_modifyitems(config, items):
    if ONLY:
        want = set(json.loads(Path(ONLY).read_text()))
        wanted = lambda i: i.nodeid in want or i.nodeid.split("::")[0] in want  # noqa: E731
        config.hook.pytest_deselected(items=[i for i in items if not wanted(i)])
        items[:] = [i for i in items if wanted(i)]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    if not OUT:
        return (yield)
    _hand_over(item.nodeid)
    cpu, wall, shared = time.process_time(), time.perf_counter(), sum(_setup.values())
    try:
        return (yield)
    finally:
        fixtures = {_key(d[-1]) for d in getattr(item, "_fixtureinfo").name2fixturedefs.values() if _shared(d[-1])}
        _tests[item.nodeid] = {"cpu": round(max(0.0, time.process_time() - cpu - (sum(_setup.values()) - shared)), 3), "wall": round(time.perf_counter() - wall, 3), "fixtures": sorted(fixtures), "failed": item.nodeid in _failed}
        _hand_over(None)


def pytest_runtest_logreport(report):
    if report.failed:
        _failed.add(report.nodeid)


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(fixturedef, request):
    if not OUT or not _shared(fixturedef):
        return (yield)
    key, cpu, inner = _key(fixturedef), time.process_time(), sum(_setup.values())
    _hand_over(key)
    try:
        return (yield)
    finally:
        _hand_over(None)
        _setup[key] = _setup.get(key, 0.0) + time.process_time() - cpu - (sum(_setup.values()) - inner)        # less those it asked for itself


def pytest_sessionfinish(session, exitstatus):
    if OUT:
        sys.monitoring.set_events(TOOL, 0)
        files = lambda owner: {f: sorted(line for g, line in _hits[owner] if g == f) for f in {g for g, _ in _hits[owner]}}  # noqa: E731
        Path(OUT).write_text(json.dumps({"exit": int(exitstatus), "tests": {t: {**v, "lines": files(t)} for t, v in _tests.items()},
                                         "fixtures": {k: files(k) for k in list(_hits) if k.startswith("fixture ")}, "setup": {k: round(v, 3) for k, v in _setup.items()}, "import": files("import")}))
