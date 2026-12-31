"""A step written down before it is taken, so that a step cut short can be finished instead of lost or repeated.

NOT BUILT YET: `apply` runs the effects at once and in order, and nothing is written to the `intents` table, so
`replay` has nothing to finish. An effect is data, never a function, so that it can be stored later on:
{"do": <a name in EFFECTS>, ...arguments}.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from core import util

EFFECTS: dict = {}          # name -> fn(store, **arguments). An effect must be safe to run twice.


@dataclass
class Intent:
    kind: str
    subject: str
    target: str | None              # the state the subject is in once every effect has run
    effects: list = field(default_factory=list)
    intent_id: str = field(default_factory=lambda: util.new_id("int"))
    done: list = field(default_factory=list)


def begin(store, kind: str, subject: str, target: str | None, effects: list[dict]) -> Intent:
    unknown = [e.get("do") for e in effects if e.get("do") not in EFFECTS]
    if unknown:
        raise ValueError(f"unknown effect {unknown[0]!r}")
    return Intent(kind, subject, target, list(effects))


def apply(store, intent: Intent) -> Intent:
    """Run what is left of an intent. A second call runs nothing again."""
    for i, effect in enumerate(intent.effects):
        if i not in intent.done:
            EFFECTS[effect["do"]](store, **{k: v for k, v in effect.items() if k != "do"})
            intent.done.append(i)
    return intent


def replay(store) -> int:
    """Finish the intents a stopped worker left behind. Returns how many."""
    return 0
