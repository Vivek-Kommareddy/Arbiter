"""Reader — what did the person expect?

It reads what the same person said after the answer, up to the next answer they got. The last word counts: an expectation
that was taken back is none. A wish for a breakdown, another period, another source or another format is reported as such;
it is no claim that the figure is wrong."""
from __future__ import annotations

from agents.base import Agent, Ctx
from board.findings import Finding
from core import answer
from intake.signals import follow, is_answering


class Reader(Agent):
    name, version = "reader", "2"
    question = "What did the person expect?"

    def run(self, ctx: Ctx) -> list[Finding]:
        turn = ctx.turn
        later = [t for t in ctx.store.select("turns", {"conversation_id": turn.get("conversation_id")}, order="time asc")
                 if t["time"] > turn["time"] and t["person_hash"] == turn["person_hash"]][:3]
        given = answer.read(turn.get("answer"))
        said, where = None, None
        for t in later:
            said, spoke = follow(said, t.get("question"), ctx.answer_value(), given.unit)
            where = t if spoke else where
            if is_answering(t):       # what comes after is about that answer
                break
        if said:
            return [Finding(self.name, "stated_expectation", {"direction": said.direction, "expected_value": said.value, "about": said.about},
                            [{"table": "turns", "id": where["turn_id"]}], 0.85)]
        return [Finding(self.name, "no_expectation", {}, [{"table": "turns", "id": turn["turn_id"]}], 0.8)]
