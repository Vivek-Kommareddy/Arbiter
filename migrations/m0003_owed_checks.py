"""The Sentinel used to run its checks itself and kept them under states of its own. The queue's workers run them now and look
only for `queued` rows. Without this the checks owed on the day of the upgrade would wait for good, and nobody would count them."""
from core import util


def run(store) -> int:
    where = {"kind": "sentinel_check", "state": ("in", ["owed", "checking"])}
    n = store.count("work", where)
    if n:
        store.update("work", where, {"state": "queued", "lease_owner": None, "lease_until": None, "updated_at": util.iso()})
    return n
