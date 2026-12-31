"""Access Steward: Could a policy have limited what the person saw?

Reads policy metadata only: row filters, column masks and dynamic views on the cited tables. It can say that a
policy exists. It can never say that this person was filtered, because only a hash of the person is stored.
NOT BUILT YET. It holds its seat and its charter, posts `skipped: not_built` and settles nothing.
"""
from __future__ import annotations

from agents.base import Stub


class AccessSteward(Stub):
    name = "access_steward"
    question = "Could a policy have limited what the person saw?"
