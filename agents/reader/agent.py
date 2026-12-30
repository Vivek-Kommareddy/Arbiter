"""Reader — what did the person expect?"""
from __future__ import annotations

from agents.base import Agent, Ctx
from board.findings import Finding
from core import util
from intake.signals import EXPECTATION, HIGHER, LOWER


class Reader(Agent):
    name, version = "reader", "1"
    question = "What did the person expect?"

    def run(self, ctx: Ctx) -> list[Finding]:
        turn = ctx.turn
        later = [t for t in ctx.store.select("turns", {"conversation_id": turn.get("conversation_id")}, order="time asc")
                 if t["time"] > turn["time"] and t["person_hash"] == turn["person_hash"]][:3]
        for t in later:
            remark = t.get("question") or ""
            if not EXPECTATION.search(remark):
                continue
            expected = util.extract_number(remark)
            direction = "lower" if LOWER.search(remark) else "higher" if HIGHER.search(remark) else "different"
            answer = ctx.answer_value()
            if direction == "different" and expected is not None and answer is not None:
                direction = "higher" if expected > answer else "lower"
            return [Finding(self.name, "stated_expectation", {"direction": direction, "expected_value": expected},
                            [{"table": "turns", "id": t["turn_id"]}], 0.85)]
        return [Finding(self.name, "no_expectation", {}, [{"table": "turns", "id": turn["turn_id"]}], 0.8)]
