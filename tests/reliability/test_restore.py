"""Bar criterion 17. A month is played, a copy is taken on some day, the month goes on, the copy is put back on a later
day, and the rest of the month is played. Nothing is sent again without a person, and every complaint has a case.

One input is a (day of the copy, day of the restore, whether the log survived) triple. The normal suite plays 4,
ARBITER_DEEP=1 plays 60.
"""
import collections
import random
from datetime import timedelta

import pytest

from board.schema import TABLES
from core import approvals, backup, controls, health, incidents, pipeline, reconcile, util
from core import fixes as fixlib
from core.log import set_setting, setting
from fixtures.generate import SOURCES, build
from intake import pipeline as intake
from tests.reliability import harness as H

TIME_OF = {"traces": "request_time", "annotations": "created_at", "audit": "event_time", "table_changes": "event_time"}
STEPS_A_DAY = 2


class Month:
    """The invented company's 30 days, fed to the sources as they happen."""

    def __init__(self):
        self.store = H.Faulty()
        self.store.ensure_schema()
        self.data = build()
        for kind, name in SOURCES.items():
            self.store.create_source(name, self.data[kind][:1] if kind in TIME_OF else self.data[kind])
            if kind in TIME_OF:
                self.store._run(f"DELETE FROM {name}", [])
        set_setting(self.store, "sources", {k: {"location": SOURCES[k], "mapping": H.BASE.get(f"sources.{k}.mapping")} for k in SOURCES}, "test")
        set_setting(self.store, "features", {"reruns": True, "outbound": True}, "test")
        set_setting(self.store, "budget", {"rerun_spend_cap_per_day": 5000}, "test")
        self.left = {k: sorted(self.data[k], key=lambda r, c=c: r[c]) for k, c in TIME_OF.items()}
        self.start = util.parse_ts(self.left["traces"][0]["request_time"]) - timedelta(hours=1)
        self.real = util.now() - (util._CLOCK_OFFSET or timedelta())
        self.platform = H.platform_for(self.store)
        self.sent: list[tuple] = []             # (when, fix id, case id, type), what the targets really received
        send = self.platform._platform.send
        self.platform.__dict__["delivered"] = collections.Counter()

        def counted(fix, case):
            ref = send(fix, case)
            self.sent.append((util.iso(), fix["fix_id"], case["turn_id"], fix["type"]))
            self.platform.delivered[fix["fix_id"]] += 1
            return ref
        self.platform._platform.send = counted

    def at(self, step: int) -> None:
        util._CLOCK_OFFSET = self.start + timedelta(hours=step * 24 / STEPS_A_DAY) - self.real

    def feed(self) -> None:
        for kind, col in TIME_OF.items():
            due = [r for r in self.left[kind] if r[col] <= util.iso()]
            self.left[kind] = self.left[kind][len(due):]
            if due:
                self.store.append_source(SOURCES[kind], due)

    def step(self, n: int, people: bool = True) -> None:
        self.at(n)
        self.feed()
        intake.run(self.store, H.BASE)
        for _ in range(2):
            pipeline.run(self.store, H.BASE, self.platform)
            H.later(16)
            if people and not controls.stopped(self.store):
                H.people(self.store, self.platform, [])
        fixlib.watch(self.store, H.BASE, self.platform)
        reconcile.run(self.store, H.BASE, self.platform)

    def complaints(self) -> set:
        """Every response that got a thumbs-down and has been seen."""
        return {a["trace_id"] for a in self.data["annotations"] if a["value"] == "thumbs_down" and a["created_at"] <= util.iso()}

    def in_a_case(self) -> set:
        return {t for c in self.store.select("cases") for t in c["turn_ids"] or []}


LAST = 30 * STEPS_A_DAY


def _trip(copied, back, lose_the_log=False, held=0):
    """Play, copy, play on, restore, look, release, play to the end. Yields the month and what the restore said."""
    m = Month()
    for n in range(copied + 1):
        m.step(n, people=not held or n < copied - held)     # with `held`, the desk is behind when the copy is made
    if held:        # approvals given while the stop switch was on wait to be sent: the copy holds them as approved
        controls.set_stop(m.store, True, "admin@example.invalid", "drill")
        for f in m.store.select("fixes", {"state": "awaiting_approval"}):
            approvals.decide(m.store, H.BASE, m.platform, f["fix_id"], "approver@example.invalid", "approved", "Proof reviewed and the draft is correct.")
        made = backup.backup(m.store, H.BASE)
        controls.set_stop(m.store, False, "admin@example.invalid", "drill over")
    else:
        made = backup.backup(m.store, H.BASE)
    for n in range(copied + 1, back + 1):
        m.step(n)
    before = len(m.sent)
    if lose_the_log:        # the worst case: everything since the copy is gone, the log with it
        for t in TABLES:
            if TABLES[t].get("append_only"):
                key, copy = TABLES[t]["key"], m.store._copy(made["backup_id"], t)
                m.store._run(f"DELETE FROM {t} WHERE {key} NOT IN (SELECT {key} FROM {copy}) AND NOT (action = 'backup.made')" if t == "activity_log" else f"DELETE FROM {t} WHERE {key} NOT IN (SELECT {key} FROM {copy})", [])
    H.later(20)
    out = backup.restore(m.store, H.BASE, made["backup_id"], by="admin@example.invalid")
    return m, made, out, before


PAIRS = ([(3, 9, False), (20, 31, True), (37, 38, False), (30, 52, True)] if not H.DEEP else
         [(a, min(LAST - 2, a + gap), lost) for a, gap, lost in [(random.Random(s).randrange(2, 50), random.Random(s + 1000).randrange(1, 20), bool(s % 2)) for s in range(60)]])


@pytest.mark.parametrize("copied,back,lost", PAIRS)
def test_nothing_is_sent_twice_and_no_complaint_is_lost(copied, back, lost):
    with H.clock():
        m, _, out, before = _trip(copied, back, lost, held=2 if copied % 3 else 0)
        restored_at = util.iso()
        assert controls.stopped(m.store) and not m.store.count("fixes", {"state": ("in", ["approved", "sending"])})
        for n in range(1, 4):           # the jobs go on running while nobody has looked
            m.step(back + n, people=False)
        assert len(m.sent) == before, "something left before a person had looked"
        # A person settles what may have been delivered, then releases the stop.
        store = m.store
        doubt = store.select("fixes", {"state": "check_at_target"})
        assert {f["fix_id"] for f in doubt} <= set(out["check_at_target"])
        incident = next(i for i in incidents.derive(store, H.BASE) if i["kind"] == "recovery")
        assert incident["status"] == "open" and incident["severity"] == "critical"
        H.people(store, m.platform, [])
        controls.set_stop(store, False, "admin@example.invalid", "Every send was checked at its target.")
        for n in range(back + 4, LAST + 8):
            m.step(n)
        for _ in range(3):          # a watch that ended in the last step may have reopened a case: let the workers finish
            pipeline.run(store, H.BASE, m.platform)
            H.people(store, m.platform, [])
            H.later(16)

        twice = [f for f, n in m.platform.delivered.items() if n > 1]
        assert not twice, "a fix left twice"
        approved = {a["fix_id"]: a["time"] for a in store.select("approvals", {"decision": "approved"}, order="time asc")}
        for when, fix_id, turn, ftype in m.sent[before:]:
            assert approved.get(fix_id, "") > restored_at, f"{ftype} for {turn} left after the restore without a new decision"
        missing = m.complaints() - m.in_a_case()
        assert not missing, f"{len(missing)} complaints have no case"
        assert not [c for c in store.select("cases") if c["state"] != "learn"], "a case is stuck"
        # What was sent and has no row any more is named, so that whoever approves the new draft knows.
        if not lost:
            assert set(out["sent_but_no_longer_on_record"]) == {i for _, i, _, _ in m.sent[:before]} - {f["fix_id"] for f in store.select("fixes")}


def test_a_fix_the_log_knows_was_sent_is_recorded_as_sent():
    with H.clock():
        m, _, out, _ = _trip(10, 11, held=6)
        assert out["marked_as_sent"] and not out["check_at_target"]
        for f in m.store.select("fixes", {"fix_id": ("in", out["marked_as_sent"])}):
            assert f["state"] in ("handed_off", "watching") and f["handed_off_at"] and m.platform.delivered[f["fix_id"]] == 1


def test_without_the_log_a_person_is_asked():
    with H.clock():
        m, _, out, _ = _trip(10, 11, lose_the_log=True, held=6)
        assert out["check_at_target"] and not out["marked_as_sent"]
        assert {f["state"] for f in m.store.select("fixes", {"fix_id": ("in", out["check_at_target"])})} == {"check_at_target"}
        assert health.snapshot(m.store, H.BASE)["check_at_target"] == len(out["check_at_target"])


def test_the_copy_is_the_tables_and_the_log_only_grows():
    with H.clock():
        m = Month()
        for n in range(6):
            m.step(n)
        tables = [t for t in backup.tables() if t not in ("settings", "work", "breakers", "migrations")]
        was = {t: sorted(map(str, m.store.select(t))) for t in tables}
        made = backup.backup(m.store, H.BASE)
        for n in range(6, 9):
            m.step(n)
        log = {a["activity_id"] for a in m.store.select("activity_log")}
        set_setting(m.store, "features", {"reruns": True, "outbound": True, "auto_mode": True}, "admin@example.invalid")
        backup.restore(m.store, H.BASE, made["backup_id"])
        for t in tables:
            now = sorted(map(str, m.store.select(t)))
            if TABLES[t].get("append_only"):
                assert set(was[t]) <= set(now)
            elif t != "fixes":
                assert now == was[t], t
        assert log <= {a["activity_id"] for a in m.store.select("activity_log")}
        assert not (setting(m.store, "features") or {}).get("auto_mode")
        assert backup.restore(m.store, H.BASE, made["backup_id"])["backup_id"] == made["backup_id"], "a restore that was cut short can be run again"


def test_only_finished_copies_are_offered_and_old_ones_go(monkeypatch):
    with H.clock():
        m = Month()
        m.step(0)
        monkeypatch.setattr(m.store, "copy_count", lambda *a: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            backup.backup(m.store, H.BASE)
        monkeypatch.undo()
        assert backup.listing(m.store) == []
        with pytest.raises(backup.RestoreError):
            backup.restore(m.store, H.BASE, "b20260101000000zzzz")
        assert not controls.stopped(m.store), "a wrong id changes nothing"
        for _ in range(backup.KEEP + 2):
            backup.backup(m.store, H.BASE)
            H.later(24 * 60)
        kept = backup.listing(m.store)
        assert len(kept) <= backup.KEEP
        left = {r["name"].split("__copy_")[1] for r in m.store._run("SELECT name FROM sqlite_master WHERE name LIKE '%\\_\\_copy\\_%' ESCAPE '\\'", [])}
        assert {b["backup_id"] for b in kept} <= left and len(left) <= backup.KEEP + 1      # + the one that never finished
