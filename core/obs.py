"""Where the time went and where it failed: one span per step, one structured line per failure.

An exception's own text is never kept or logged, because it can quote a question or a statement. What is kept leads
to the fault without it: the kind of error, the file, line and function of each frame, and which case, step and
dependency it happened on. Every failure has a reference (`err_...`) that is on the work item, on the attempt, in the
log line and in `spans`, so an operator can go from the case to the frame that failed.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from core import util
from core.platform import LostLease, Unavailable

_log = logging.getLogger("arbiter.failure")
_ROOT = str(Path(__file__).resolve().parent.parent) + "/"
_here = threading.local()
MAX_FRAMES = 12


def _trace() -> dict | None:
    return getattr(_here, "trace", None)


def frames(exc: BaseException) -> list[str]:
    """The failing path as `file:line function`, innermost last. No values and no source text."""
    out, tb = [], exc.__traceback__
    while tb is not None:
        code = tb.tb_frame.f_code
        name = code.co_filename
        name = name[len(_ROOT):] if name.startswith(_ROOT) else "/".join(Path(name).parts[-2:])
        out.append(f"{name}:{tb.tb_lineno} {code.co_name}")
        tb = tb.tb_next
    return out[-MAX_FRAMES:]


def _kind(exc: BaseException) -> str:
    return re.sub(r"[^A-Za-z0-9_.]", "", type(exc).__name__)[:80]


def failure(exc: BaseException) -> str:
    """Log one failure and give it a reference that is safe to show anyone. Asked again about the same error it
    returns the same reference and logs nothing more."""
    known = getattr(exc, "error_ref", None)
    if known:
        return known
    ref, t = util.new_id("err"), _trace() or {}
    causes, seen = [], exc.__cause__ or exc.__context__
    while seen is not None and len(causes) < 4:
        causes.append(_kind(seen))
        seen = seen.__cause__ or seen.__context__
    try:
        exc.error_ref = ref
    except AttributeError:
        pass
    _log.error(json.dumps({"event": "failure", "error_ref": ref, "error": _kind(exc), "caused_by": causes, "dependency": getattr(exc, "dependency", None),
                           "case_id": t.get("case_id"), "work_id": t.get("work_id"), "attempt": t.get("attempt"), "trace_id": t.get("trace_id"),
                           "step": getattr(exc, "step", None) or t.get("step"), "frames": frames(exc)}))
    return ref


@contextmanager
def attempt(store, item: dict):
    """One attempt at one case. The spans inside it are kept in memory and written in one statement at the end."""
    t = _here.trace = {"trace_id": item.setdefault("trace_id", util.new_id("trc")), "case_id": item.get("subject"), "work_id": item.get("work_id"), "attempt": item.get("attempts") or 1, "step": None, "rows": []}
    try:
        yield t
    finally:
        _here.trace = None
        if t["rows"]:
            try:
                store.insert("spans", t["rows"])
            except Exception:       # the record of the work must never undo the work
                _log.warning(json.dumps({"event": "spans_lost", "trace_id": t["trace_id"], "spans": len(t["rows"])}))


def _failed(exc: BaseException, row: dict, step: str, agent: str | None, dependency: str | None) -> None:
    if not getattr(exc, "step", None):
        try:
            exc.step = step
        except AttributeError:
            pass
    path = frames(exc)
    who = next((m.group(1) for f in reversed(path) if (m := re.match(r"agents/(\w+)/", f)) and m.group(1) != "friday"), None)
    row |= {"outcome": "failed", "error_type": _kind(exc), "frames": path, "error_ref": failure(exc), "agent": agent or who,
            "dependency": dependency or getattr(exc, "dependency", None)}


@contextmanager
def span(store, step: str, case_id: str | None = None, work_id: str | None = None, attempt: int | None = None,
         agent: str | None = None, dependency: str | None = None):
    """Time one step. Whatever the step raises goes on up unchanged."""
    t, at, began = _trace(), util.iso(), time.time()
    outer = t["step"] if t else None
    if t:
        t["step"] = step
    row = {"span_id": util.new_id("spn"), "trace_id": t["trace_id"] if t else None, "case_id": case_id or (t or {}).get("case_id"),
           "work_id": work_id or (t or {}).get("work_id"), "attempt": attempt or (t or {}).get("attempt"), "step": step, "agent": agent,
           "dependency": dependency, "outcome": "ok", "started_at": at}
    try:
        yield
    except (Unavailable, LostLease) as exc:
        if isinstance(exc, LostLease) or getattr(exc, "not_called", False):     # the work was handed on, nothing went wrong
            row["outcome"] = "stopped"
            row["dependency"] = dependency or getattr(exc, "dependency", None)
        else:
            _failed(exc, row, step, agent, dependency)
        raise
    except BaseException as exc:
        _failed(exc, row, step, agent, dependency)
        raise
    finally:
        if t:
            t["step"] = outer
        row["duration_ms"] = int((time.time() - began) * 1000)
        if t:
            t["rows"].append(row)
        else:
            try:
                store.insert("spans", row)
            except Exception:
                _log.warning(json.dumps({"event": "spans_lost", "trace_id": None, "spans": 1}))
