"""A small board for one case: its question, its verdict and its fixes, with a target that can be told to fail. Invented data."""
from datetime import datetime, timedelta, timezone

from core import util
from core.config import Config
from core.store import SqliteStore

START = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)
BASE = Config.load()
WHO = "approver@example.invalid"
WHY = "Read the draft and its proof."


class Target:
    """What outbound reaches. `error` is raised by a send; `undoes` is what an undo says, or the error it raises."""
    def __init__(self):
        self.sent, self.undone, self.error, self.undoes = [], [], None, True

    def send(self, fix, case):
        self.sent.append((fix["fix_id"], fix["draft"], case["case_id"]))
        if self.error:
            raise self.error
        return {"ref": f"ref-{len(self.sent)}", "undo": {"row": len(self.sent)}}

    def undo(self, fix):
        self.undone.append(fix["fix_id"])
        if isinstance(self.undoes, BaseException):
            raise self.undoes
        return self.undoes


class Board:
    def __init__(self, **flags):
        self.store = SqliteStore(":memory:")
        self.store.ensure_schema()
        self.target, self.n = Target(), 0
        self.cfg = Config({**BASE.data, "features": {**BASE.data["features"], **flags}}) if flags else BASE
        util.set_now(START)

    def later(self, **kw):
        util.set_now(util.now() + timedelta(**(kw or {"minutes": 1})))
        return self

    def _id(self, kind):
        self.n += 1
        return f"{kind}_{self.n}"

    def add(self, table, **row):
        from board.schema import TABLES
        spec = TABLES[table]
        row = {spec["key"]: self._id(table[:4]), **{c: util.iso() for c in ("created_at", "updated_at", "time", "opened_at") if c in spec["columns"]}, **row}
        self.store.insert(table, {**{c: None for c in spec["columns"]}, **row})
        return self.store.get(table, row[spec["key"]])

    def case(self, state="act", person="asker", question="What was net revenue for EMEA last month?", **more):
        turn = self.add("turns_redacted", question=question, person_hash=person, conversation_id="c", channel="chat", pattern_key="revenue", status="ok")
        return self.add("cases", **{"state": state, "turn_id": turn["turn_id"], "turn_ids": [turn["turn_id"]], "domain": "finance", "trigger": "thumb_down", "reopened": 0, "planted": False, "pattern_key": "revenue", "assets": [], "related_cases": [], **more})

    def verdict(self, case, verdict="ai_wrong", sub_cause="wrong_source", confidence=0.9, **more):
        self.store.update("verdicts", {"case_id": case["case_id"]}, {"superseded": True})
        return self.add("verdicts", case_id=case["case_id"], **{"verdict": verdict, "sub_cause": sub_cause, "confidence": confidence, "rule": "r", "superseded": False, "contributing": [], "precedents": [], "support": [], **more})

    def fix(self, case, type="ontology_page", state="drafted", **more):
        return self.add("fixes", case_id=case["case_id"], type=type, state=state, **{"title": "Write down the source", "draft": "Net revenue is read from the gold table.", "target": "page", "proof": {"status": "passed"}, "undo": {}, "mode": "manual", **more})

    def get(self, row, table="fixes"):
        from board.schema import TABLES
        return self.store.get(table, row[TABLES[table]["key"]])

    def log(self, action, subject=None):
        return [a for a in self.store.select("activity_log", {"action": action}, order="time asc") if subject in (None, a["subject"])]

    def alerts(self, kind=None):
        return [a for a in self.store.select("alerts", order="time asc") if kind in (None, a["kind"])]
