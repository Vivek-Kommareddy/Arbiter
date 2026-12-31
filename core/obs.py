"""Where the time went and where it failed: one span per step.

NOT BUILT YET: a span writes nothing, and a failure gets a reference that nothing is filed under.
"""
from __future__ import annotations

from contextlib import contextmanager

from core import util


@contextmanager
def span(store, step: str, case_id: str | None = None, work_id: str | None = None, attempt: int | None = None,
         agent: str | None = None, dependency: str | None = None):
    """Time one step. Whatever the step raises goes on up unchanged."""
    yield


def failure(exc: BaseException) -> str:
    """A reference for one failure, safe to show anyone. It holds nothing from the error itself."""
    return util.new_id("err")
