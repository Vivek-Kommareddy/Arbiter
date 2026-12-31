# Diagnoser

**Question it answers:** If it is wrong, what caused it?

**What it does:** Proves a cause by experiment: remove one asset, match a different time window, match a neighbouring metric.

**Reads:** The turn, its cited assets, the ontology context, and the findings of the Verifier and the Forensic agent.

**Tools:** Reruns through the Genie One MCP route under test identities (only when the `reruns` switch is on); the ontology lookup.

**Writes:** typed findings from this closed list, and nothing else: `context_cause`, `no_context_cause`, `intermittent`, `identity_differs`, `experiment`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
