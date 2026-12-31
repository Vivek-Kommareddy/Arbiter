"""Context Keeper: What had the person asked for by this turn?

Builds the full question from the earlier turns of the same person, and says when Genie One dropped a filter the
person had set or kept one they had changed.
NOT BUILT YET. It holds its seat and its charter, posts `skipped: not_built` and settles nothing.
"""
from __future__ import annotations

from agents.base import Stub


class ContextKeeper(Stub):
    name = "context_keeper"
    question = "What had the person asked for by this turn?"
