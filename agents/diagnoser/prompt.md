# Diagnoser

**Question it answers:** If it is wrong, what caused it?

**What it does:** Proves a cause by experiment: remove one asset, match a different time window, match a neighbouring metric.

**Reads:** The turn, its cited assets, table health and change history, and the Verifier's finding.

**Tools:** Reruns through the Genie One MCP route under test identities (only when the `reruns` switch is on); table history; the ontology lookup.

**Writes:** typed findings from this closed list, and nothing else: `context_cause`, `no_context_cause`, `source_unhealthy`, `source_healthy`, `dual_definition`, `identity_differs`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
