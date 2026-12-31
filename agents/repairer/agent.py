"""Repairer: Which single change to the query gives the right figure?

Undoes one part of the query at a time through a read-only recompute on certified sources, and splits the gap
between the answer and the certified figure into parts. What it cannot recompute it reports as unexplained.
NOT BUILT YET. It holds its seat and its charter, posts `skipped: not_built` and settles nothing.
"""
from __future__ import annotations

from agents.base import Stub


class Repairer(Stub):
    name = "repairer"
    question = "Which single change to the query gives the right figure?"
