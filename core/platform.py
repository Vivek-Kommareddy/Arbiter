"""Everything Arbiter asks of the Databricks platform, behind one interface.

Two implementations exist: `fixtures.sim.SimPlatform` (invented data, used by
tests and the local demo) and `core.databricks_platform.DatabricksPlatform`.
Agents only ever see this interface.
"""
from __future__ import annotations

from dataclasses import dataclass, field


class Unavailable(RuntimeError):
    """The platform did not answer (throttled, timed out, restarting). Nothing was learned about the case.

    This is not evidence and not an agent's fault: the work is retried later."""


class LostLease(RuntimeError):
    """The case is no longer this worker's: its lease ran out and another worker may hold it. Stop; write nothing more."""


TRANSIENT = (Unavailable, TimeoutError, ConnectionError)


@dataclass
class Answer:
    text: str = ""
    value: float | None = None
    cited_assets: list = field(default_factory=list)
    agent: str | None = None
    status: str = "ok"            # ok | error | cancelled
    error: str | None = None
    clarifying: bool = False       # Genie One asked the person a question first
    cost: float = 0.0


@dataclass
class Verified:
    value: float | None = None
    route: str = "sim"
    reason: str | None = None      # set when value is None: no_route | no_number | route_failed | not_cleared
    cost: float = 0.0


@dataclass
class Variant:
    kind: str                      # rewording | time_window | segment | neighbor_metric
    question: str


@dataclass
class QuestionContext:
    metric: str | None = None
    domain: str | None = None
    owner: str | None = None                     # the owning team or group of the main asset
    ambiguous: bool = False                      # more than one metric fits and none was named
    has_definition_page: bool | None = None
    certified_definitions: int = 1
    variants: list = field(default_factory=list)  # list[Variant]
    # The certified route for this question, where the ontology can say: used by SQL forensics.
    source: str | None = None                    # the certified table or metric view
    measure: str | None = None                   # the certified measure column
    window: str | None = None                    # the time window the question names, as the ontology spells it
    segment: str | None = None
    agent: str | None = None                     # the agent that should answer it


@dataclass
class Health:
    known: bool = False
    fresh: bool | None = None
    age_hours: float | None = None
    quality_ok: bool | None = None
    changed_hours_before: float | None = None    # hours between the last change and the turn
    asset_type: str = "table"
    owner: str | None = None
    domain: str | None = None


class Platform:
    name = "none"

    def __init__(self, cfg, store):
        self.cfg, self.store = cfg, store

    # Genie One MCP server: the route for reruns.
    def ask(self, question: str, identity: dict | None = None, candidate_fix: dict | None = None) -> Answer:
        raise NotImplementedError

    # Genie Code job task, or a certified metric view: the independent checker.
    def verify(self, question: str, at: str | None = None) -> Verified:
        return Verified(None, "sim", "no_route")

    # Ontology tools: context for a question, and its variants.
    def describe(self, question: str) -> QuestionContext:
        return QuestionContext()

    def asset_health(self, asset: str, at: str | None = None) -> Health:
        return Health()

    def changes(self, since: str | None) -> list[dict]:
        """Table, pipeline, page and instruction changes from the attached change feed."""
        from core import util
        from intake.extract import mapped
        src = self.cfg.get("sources.table_changes") or {}
        if not (src.get("location") or "").strip():
            return []
        rows = [mapped(r, src.get("mapping") or {}) for r in self.store.read_source(src["location"])]
        rows = [r for r in rows if r.get("asset") and r.get("time")]
        for r in rows:
            r["time"] = util.iso(r["time"])
        return sorted([r for r in rows if not since or r["time"] > since], key=lambda r: r["time"])

    def test_identities(self, assets: list[str]) -> list[dict]:
        """Narrowed identities, each lacking one of the given assets."""
        wanted = set(assets)
        return [i for i in (self.cfg.get("identities.test") or []) if wanted & set(i.get("lacks", []))]

    def complete(self, prompt: str, endpoint: str | None = None) -> str | None:
        """One call to a Databricks-hosted model endpoint. None when no model is available."""
        return None

    def investigate(self, question: str, probe: str, at: str | None = None) -> dict:
        """A deep probe run by Genie Code under the read-only identity. Returns {outcome, cost}."""
        return {"outcome": "inconclusive", "cost": 0.0}

    # Outbound connectors. Called only after an approval is recorded.
    def send(self, fix: dict, case: dict) -> dict:
        raise NotImplementedError

    def undo(self, fix: dict) -> bool:
        return False

    def pulse(self) -> dict:
        """Health of each dependency: {name: {ok, detail}}."""
        return {}


def get_platform(cfg, store) -> Platform:
    if cfg.sim:
        from fixtures.sim import SimPlatform
        return SimPlatform(cfg, store)
    from core.databricks_platform import DatabricksPlatform
    return DatabricksPlatform(cfg, store)
