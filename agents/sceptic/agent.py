"""Sceptic: What would prove the leading explanation wrong?

Picks the cheapest test that could overturn the leading explanation, and runs it. Its result can send a case to a
person. It is never evidence for a cause.
NOT BUILT YET. It holds its seat and its charter, posts `skipped: not_built` and settles nothing.
"""
from __future__ import annotations

from agents.base import Stub


class Sceptic(Stub):
    name = "sceptic"
    question = "What would prove the leading explanation wrong?"
