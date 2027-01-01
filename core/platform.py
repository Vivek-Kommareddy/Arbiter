"""Everything Arbiter asks of the Databricks platform, behind one interface.

Two implementations exist: `fixtures.sim.SimPlatform` (invented data, used by
tests and the local demo) and `core.databricks_platform.DatabricksPlatform`.
Agents only ever see this interface.

Two rules hold for every call. A call that cannot answer says "unknown" (None, an
empty list, `known=False`, `unknown`), never a guess: the defaults below do exactly
that. And `Unavailable` is always passed on, never turned into "nothing found".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from core.store import StoreUnavailable


class Unavailable(RuntimeError):
    """The platform did not answer (throttled, timed out, restarting). Nothing was learned about the case.

    This is not evidence and not an agent's fault: the work is retried later."""


class LostLease(RuntimeError):
    """The case is no longer this worker's: its lease ran out and another worker may hold it. Stop; write nothing more."""


TRANSIENT = (Unavailable, StoreUnavailable, TimeoutError, ConnectionError)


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
    # What the checker says it measured, where it says so. None means it did not say, never that it matched.
    unit: str | None = None
    period_start: str | None = None     # YYYY-MM-DD
    period_end: str | None = None       # YYYY-MM-DD
    segment: str | None = None
    source: str | None = None
    definition: str | None = None


@dataclass
class Asked:
    """What a person was asking for by this turn, with what they had already set earlier in the conversation."""
    question: str = ""                  # stands on its own; for a standalone question, the original text unchanged
    metric: str | None = None
    window: str | None = None
    window_start: str | None = None     # YYYY-MM-DD
    window_end: str | None = None       # YYYY-MM-DD
    segment: str | None = None
    grain: str | None = None
    turns_used: int = 1
    changed: bool = False               # an earlier turn changed what this one means


@dataclass
class Interval:
    """A period: from `start` up to, and not including, `end`."""
    start: date
    end: date


@dataclass
class CertifiedRoute:
    """How the certified figure for a question is computed. A field left None is not known; `unknown` names those that matter."""
    source: str | None = None
    measure: str | None = None
    aggregate: str | None = None
    window: Interval | None = None
    filters: dict = field(default_factory=dict)
    segment: str | None = None
    agent: str | None = None
    joins: list = field(default_factory=list)          # table names, or {table, keys, on, kind, optional}. With `base`, the view makes them itself
    unique_keys: dict = field(default_factory=dict)     # table -> the columns that identify one row
    provenance: str | None = None
    unknown: list = field(default_factory=list)
    time_column: str | None = None                      # the column the certified period is on
    base: str | None = None                             # the table under a certified metric view; reading it directly is no wrong source
    on_base: "CertifiedRoute | None" = None             # the same figure written on `base`: its columns, and the conditions the view adds by itself
    already: dict = field(default_factory=dict)         # column of `source` -> the value a certified view keeps by itself, None when how it does so was not read. Saying it again changes nothing


@dataclass
class Definition:
    id: str
    source: str | None = None
    measure: str | None = None
    aggregate: str | None = None
    owner: str | None = None
    is_default: bool = False


@dataclass
class RecomputeSpec:
    """A read-only query Arbiter builds itself over a certified source. Never text taken from a question or a model."""
    source: str
    measure: str
    aggregate: str
    window: Interval | None = None
    filters: dict = field(default_factory=dict)
    join: dict | None = None


OPERATIONS = ("data_load", "schema_change", "metadata", "restore", "unknown")
MECHANISMS = ("row_filter", "column_mask", "dynamic_view")


@dataclass
class HistoryEvent:
    at: str
    operation: str = "unknown"          # one of OPERATIONS
    rows: int | None = None
    version: int | None = None


@dataclass
class Edge:
    upstream: str
    downstream: str
    columns: list | None = None


@dataclass
class Visibility:
    """Whether a policy limits who sees what in a table. It can never say that one person was limited."""
    asset: str
    mechanism: str | None = None        # one of MECHANISMS
    affects_measure: str = "unknown"    # yes | no | unknown
    known: bool = False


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

    def gaps(self) -> list[dict]:
        """What this thread could not read since the last call, each handed over once: {"what", "reason"}, with an asset where one is meant."""
        return []

    # Genie One MCP server: the route for reruns.
    def ask(self, question: str, identity: dict | None = None, candidate_fix: dict | None = None) -> Answer:
        raise NotImplementedError

    # Genie Code job task, or a certified metric view: the independent checker.
    def verify(self, question: str, at: str | None = None, asked: Asked | None = None) -> Verified:
        return Verified(None, "sim", "no_route")

    # The conversation: earlier turns of the same person, oldest first, the question itself last.
    def resolve(self, turns: list[dict]) -> Asked:
        return Asked((turns[-1].get("question") or "") if turns else "")

    # The certified side: how the figure is defined, and read-only recomputes on allow-listed certified sources.
    def certified_route(self, question: str, at: str | None = None) -> CertifiedRoute | None:
        return None

    def definitions(self, question: str) -> list[Definition]:
        return []

    def recompute(self, spec: RecomputeSpec, at: str | None = None) -> Verified:
        return Verified(None, "metric_view", "no_route")

    def value_as_of(self, spec: RecomputeSpec, version_at: str) -> Verified:
        """The same recompute on the table as it stood at a time (table time travel)."""
        return Verified(None, "metric_view", "no_route")

    # The tables: what happened to them, what feeds them, who may see them.
    def history(self, asset: str, until: str | None = None) -> list[HistoryEvent] | None:
        return None

    def lineage(self, asset: str, depth: int = 3) -> list[Edge] | None:
        return None

    def visibility(self, assets: list[str]) -> list[Visibility]:
        return [Visibility(a) for a in assets]

    def join_max_rows(self, table: str, keys: list[str]) -> int | None:
        """The most rows one key value has: above 1, a join on these keys repeats rows."""
        return None

    # Ontology tools: context for a question, and its variants.
    def describe(self, question: str) -> QuestionContext:
        return QuestionContext()

    def asset_health(self, asset: str, at: str | None = None) -> Health:
        """The state of a table as of `at`, never as of now, when `at` is given."""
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


def asked(store, platform, turn: dict) -> Asked:
    """What one stored turn asks for. A question that stands alone comes back with its own text unchanged."""
    earlier = []
    if turn.get("conversation_id") and turn.get("person_hash") and turn.get("time"):
        earlier = store.select("turns", {"conversation_id": turn["conversation_id"], "person_hash": turn["person_hash"], "time": ("<", turn["time"])}, order="time asc")
    found = platform.resolve(earlier + [turn])
    return found if found.question else Asked(turn.get("question") or "")


def stated(cfg, want: Asked, text: str | None, unit: str | None = None) -> float | None:
    """The one figure an answer states to what was asked, or None. It is read as the Verifier reads it: with the question, the
    metric and its unit at hand, so that a second figure beside it, or another way to write it, does not hide or replace it."""
    from agents.verifier import reading
    from core import certified
    known = certified.metrics(cfg).get(want.metric or "")
    return reading.read(text, want.question, want.metric, (known.unit if known else None) or unit, want.segment).value


def compared(cfg, want: Asked, text: str | None, v: Verified, scale_is_wrong: bool = False) -> tuple[bool | None, float | None, float | None]:
    """An answer beside a check of the same question: (does it state that figure, its own figure, the check's figure in the
    same terms). "12.5%" and a check of 0.125 held as a fraction are one figure. None, as with the Verifier: nothing can be read,
    the digits agree only when they are grouped another way, or the two differ by a bare change of scale that nobody confirmed (`scale_is_wrong`: somebody did, for this question)."""
    from agents.verifier import reading
    from agents.verifier.agent import SCALES
    from core import answer, certified, util
    tol, known = cfg.threshold("judge_tolerance", 0.02), certified.metrics(cfg).get(want.metric or "")
    said = reading.read(text, want.question, want.metric, (known.unit if known else None) or v.unit, want.segment)
    if said.value is None or v.value is None:
        return None, said.value, v.value
    held = answer.unit_name(v.unit) or answer.unit_name(known.unit if known else None)
    here = said.beside(v.value, held)
    same = lambda x: util.same_number(x, v.value, tol) is True  # noqa: E731
    unclear = held is None and here.unit == "percent" and 0 < abs(v.value) < 1          # "0.5%" and a check of 0.5: half a percent, or a half?
    agrees = same(here.value)
    if unclear if agrees else any(map(same, here.other)) or not scale_is_wrong and any(same(here.value * f) for f in SCALES if here.value):
        agrees = None
    return agrees, said.value, v.value if here.value == said.value or not here.value else v.value * said.value / here.value


def get_platform(cfg, store) -> Platform:
    if cfg.sim:
        from fixtures.sim import SimPlatform
        return SimPlatform(cfg, store)
    from core.databricks_platform import DatabricksPlatform
    return DatabricksPlatform(cfg, store)
