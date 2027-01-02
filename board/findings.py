"""The fixed shape of a finding.

Agents meet only through typed fields. A finding's value may hold numbers,
booleans, closed-list words and identifiers. It may never hold free text, so an
instruction hidden in a user's question or a tool result cannot travel from one
agent to the next.

A value from a SQL statement never enters a finding: a segment is echoed only when
it equals the certified one, and is `other_value` otherwise. A period is shown as dates, or
by name when it has one of a few fixed forms (`last_quarter`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from board.schema import SUB_CAUSES

SLOT = "enum:metric|window|segment|unit|grain"
IDENTITY = "enum:sum_of_parts|numerator_over_denominator|roll_forward|sub_periods"
ANSWER = {"verified_value": "num", "answer_value": "num", "route": "enum:genie_code|metric_view|second_agent|sim", "difference": "num", "tolerance": "num",
          "unit": "token", "period_start": "date", "period_end": "date", "routes_agree": "int"}

# claim type -> {field: kind}. Kinds: num, int, bool, enum:<a|b|c>, name and names (a table, column or agent: no spaces),
# token (one lower-case word), date (YYYY-MM-DD), id and ids (wider, may hold spaces: older claims only)
CLAIMS: dict[str, dict[str, str]] = {
    # Reader
    "stated_expectation": {"direction": "enum:higher|lower|different|none", "expected_value": "num",
                           "about": "enum:value|period|breakdown|source|format"},
    "no_expectation": {},
    # Verifier
    "answer_correct": ANSWER,
    "answer_incorrect": ANSWER,
    "answer_unverifiable": {"reason": "enum:no_route|no_number|route_failed|not_cleared|ambiguous_number|shape|scale|period_mismatch|segment_mismatch"},
    "unit_or_scale_mismatch": {"factor": "num", "unit": "token", "stated": "enum:wrong|missing"},      # the figure is right and its unit or scale is not
    # Diagnoser
    "context_cause": {"sub_cause": "enum:" + "|".join(SUB_CAUSES), "asset": "id", "experiment": "enum:access_removed|window_match|metric_match|ambiguity|status|ontology_lookup|sql_forensics|deep_dive",
                      "basis": "enum:experiment|coincidence|elimination", "derived_from": "enum:none|sql_forensics|status|lineage"},
    "no_context_cause": {"experiments": "int", "observation": "enum:none|filter|join|aggregate|rows|unit|unclear_sql"},
    "intermittent": {"passes": "int", "runs": "int", "low": "num", "high": "num"},      # the same question, asked again, does not always answer the same
    "identity_differs": {"identity": "id"},
    # One row per experiment an agent ran, whatever it showed: the trail a reviewer reads. The rules do not read it.
    "experiment": {"name": "enum:source_health|status|ambiguity|baseline|access_removed|sql_forensics|window_match|metric_match|ontology_lookup"
                           "|clause_repair|value_as_of|rate_comparison",
                   "outcome": "enum:supports|refutes|inconclusive", "points_to": "id", "subject": "id", "runs": "int", "passed": "int",
                   "value": "num", "compared_with": "num"},
    # Lineage: the state of the tables behind the answer, at the time of the answer
    "source_unhealthy": {"asset": "id", "check": "enum:freshness|quality|changed_just_before|schema_change|partial_load|null_spike|duplicate_keys",
                         "age_hours": "num", "depth": "int", "cited": "name", "material": "enum:yes|no|unknown", "at_turn": "bool", "figure_before": "num", "figure_after": "num"},
    "source_healthy": {"assets": "ids", "depth": "int", "complete": "bool"},
    "source_changed": {"asset": "name", "operation": "enum:data_load|schema_change|metadata|restore|unknown", "hours_before": "num"},      # a lead only
    "source_unknown": {"asset": "name", "reason": "enum:no_history|no_access|not_a_table|unreachable"},
    # Reconciler: does the figure agree with its own parts, and with the other certified definitions?
    "dual_definition": {"metric": "id", "definitions": "int"},
    "reconciles": {"identity": IDENTITY, "gap": "num"},
    "does_not_reconcile": {"identity": IDENTITY, "side": "enum:answer|verified|unknown", "gap": "num"},
    "certified_definition": {"definition": "name", "source": "name", "measure": "name", "aggregate": "name", "owner": "name", "is_default": "bool", "value": "num"},      # where there are two: what each is, and its figure. No rule reads it
    "definition_match": {"definition": "name", "value": "num", "matches": "bool", "is_default": "bool"},      # one row per certified definition
    "check_conflict": {"between": "enum:sql_matches_route|second_route|reconciliation", "gap": "num"},
    # Context Keeper: what the person had asked for by this turn
    "resolved_request": {"metric": "token", "window": "token", "window_start": "date", "window_end": "date", "grain": "token",
                         "has_segment": "bool", "turns_used": "int", "changed": "bool"},
    "context_lost": {"slot": SLOT},             # Genie One dropped something the person had set
    "context_overcarried": {"slot": SLOT},      # Genie One kept something the person had changed
    "ambiguous_slot": {"slot": SLOT, "candidates": "int"},
    # Access Steward: policy metadata only. It can say a policy exists, never that this person was filtered
    "visibility_full": {"assets": "names"},
    "visibility_scoped": {"asset": "name", "mechanism": "enum:row_filter|column_mask|dynamic_view", "affects_measure": "enum:yes|no|unknown"},
    "visibility_unknown": {"assets": "names"},
    # Repairer: which single change to the query gives the certified figure, and how much of the gap each part explains
    "minimal_repair": {"clause": "enum:window|filter|measure|aggregate|join|source", "matches": "bool", "value": "num", "target": "num", "alternatives": "int"},
    "no_single_repair": {"tried": "int"},
    "gap_part": {"part": "enum:window|filter|measure|aggregate|join|source|unexplained", "share": "num", "value": "num"},
    # Sceptic: one attempt to break the leading cause. Never evidence for a cause
    "sceptic_test": {"against": "token", "test": "enum:clause_repair|second_route|value_as_of|repeat_baseline|definition",
                     "outcome": "enum:survived|broke|could_not_test"},
    # Hunter
    "failure_region": {"tested": "int", "failed": "int", "failing_keys": "ids", "passing_keys": "ids",
                       "failing_kinds": "ids", "assets": "ids", "rounds": "int"},
    # Tracer
    "impact": {"tier": "int", "follow_ups": "int", "shared": "bool", "scheduled": "bool",
               "artifact": "bool", "notified": "bool", "similar_turns": "int"},
    "rating_split": {"teams_up": "ids", "teams_down": "ids", "ratings": "int", "follows_team_lines": "bool",
                     "strength": "enum:clear|unclear|none", "p_value": "num"},
    # Forensic: what the SQL Genie One ran actually did, against the certified definition
    "sql_diff": {"kind": "enum:source|measure|aggregate|window|segment|extra_filter|missing_filter|fan_out|grain|partial_rows|agent|none|unclear", "expected": "id", "found": "id", "tables": "ids", "joins": "int",
                 # the whole comparison, one pair per dimension, so a reviewer sees what matched as well as what did not
                 "expected_source": "id", "found_source": "id", "expected_measure": "id", "found_measure": "id", "expected_window": "id",
                 "found_window": "id", "expected_segment": "id", "found_segment": "id", "expected_agent": "id", "found_agent": "id",
                 "aggregates": "ids", "filters": "int", "quality": "enum:exact|partial|unreadable", "differences": "int",
                 "expected_start": "date", "expected_end": "date", "found_start": "date", "found_end": "date"},
    "sql_part": {"part": "enum:source|measure|aggregate|window|filter|join|grain|rows|agent", "outcome": "enum:same|different|cannot_tell",
                 "relation": "enum:other|missing|extra|negated|shifted|wider|narrower|off_by_one_day|unbounded|fan_out|fan_out_possible|none",
                 "expected": "name", "found": "name", "expected_start": "date", "expected_end": "date", "found_start": "date", "found_end": "date"},
    "sql_unavailable": {"reason": "enum:no_sql|no_definition|unparsed|unknown_syntax|bound_parameter|dynamic_table|not_a_query|too_large"},
    # Analyst: a hypothesis proposed by a hosted model and then tested on the platform
    "deep_dive": {"hypothesis": "id", "probe": "enum:recompute|compare_window|compare_neighbor|lineage_freshness|definition_lookup|rating_review|none",
                  "outcome": "enum:supports|refutes|inconclusive", "rank": "int", "model": "id"},
    # Steward
    "fix_conflict": {"asset": "name", "with_definition": "name"},
    "blast_radius": {"questions": "int", "at_risk": "int", "covered": "int"},
    # Any agent that could not look at something it needed, or that did not run
    "could_not_check": {"what": "enum:model|ontology|history|lineage|visibility|route|quality", "reason": "enum:unreachable|no_access|not_configured|malformed"},
    "skipped": {"reason": "enum:flag_off|budget|quiet_hours|stopped|no_identity|not_applicable|suspended|settled|not_built"},
}

_ID = re.compile(r"^[A-Za-z0-9_.:\-/ ]{0,160}$")
_NAME = re.compile(r"(agent:)?[A-Za-z0-9_$\-]+(\.[A-Za-z0-9_$\-]+){0,3}")
_TOKEN = re.compile(r"[a-z0-9_]{1,64}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def is_name(v) -> bool:
    return isinstance(v, str) and len(v) <= 160 and bool(_NAME.fullmatch(v))


def _is_date(v) -> bool:
    if not isinstance(v, str) or not _DATE.fullmatch(v):
        return False
    try:
        return bool(date.fromisoformat(v))
    except ValueError:
        return False


class FindingError(ValueError):
    pass


def _check(kind: str, name: str, v):
    if v is None:
        return
    if kind in ("num", "int"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise FindingError(f"{name}: expected a number")
    elif kind == "bool":
        if not isinstance(v, bool):
            raise FindingError(f"{name}: expected a boolean")
    elif kind == "id":
        if not isinstance(v, str) or not _ID.fullmatch(v):
            raise FindingError(f"{name}: expected an identifier, not free text")
    elif kind == "ids":
        if not isinstance(v, list) or any(not isinstance(x, str) or not _ID.fullmatch(x) for x in v):
            raise FindingError(f"{name}: expected a list of identifiers")
    elif kind == "name":
        if not is_name(v):
            raise FindingError(f"{name}: expected a table, column or agent name")
    elif kind == "names":
        if not isinstance(v, list) or not all(is_name(x) for x in v):
            raise FindingError(f"{name}: expected a list of table, column or agent names")
    elif kind == "token":
        if not isinstance(v, str) or not _TOKEN.fullmatch(v):
            raise FindingError(f"{name}: expected one lower-case word")
    elif kind == "date":
        if not _is_date(v):
            raise FindingError(f"{name}: expected a date as YYYY-MM-DD")
    elif kind.startswith("enum:"):
        if v not in kind[5:].split("|"):
            raise FindingError(f"{name}: {v!r} is not in the closed list")
    else:
        raise FindingError(f"{name}: unknown field type {kind!r}")


@dataclass
class Finding:
    agent: str
    claim: str
    value: dict = field(default_factory=dict)
    evidence: list = field(default_factory=list)   # pointers: {"table": ..., "id": ...}
    confidence: float = 1.0
    cost: float = 0.0
    agent_version: str = "1"

    def validate(self) -> "Finding":
        if self.claim not in CLAIMS:
            raise FindingError(f"unknown claim type {self.claim!r}")
        shape = CLAIMS[self.claim]
        for k, v in self.value.items():
            if k not in shape:
                raise FindingError(f"{self.claim}: unexpected field {k!r}")
            _check(shape[k], k, v)
        for p in self.evidence:
            if not isinstance(p, dict) or set(p) - {"table", "id"} or any(not _ID.fullmatch(str(x)) for x in p.values()):
                raise FindingError("evidence must be pointers of the form {table, id}")
        if not 0.0 <= float(self.confidence) <= 1.0:
            raise FindingError("confidence must be between 0 and 1")
        return self
