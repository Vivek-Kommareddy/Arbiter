"""The played fortnight of build.py against its record. A difference is not a fault by itself: it is something nobody has looked at."""
from tests.record import build


def test_nothing_a_fortnight_leaves_or_shows_has_changed_unseen():
    now = build.record()
    assert sum(map(len, now.values())) > 50_000 and len({s for s in now if " GET " in s}) > 150, "a record of almost nothing proves nothing"
    found = build.differences(build.load(), now)
    assert not found, f"{len(found)} lines differ. If they are right: python -m tests.record.build --write\n" + "\n".join(found[:60])
