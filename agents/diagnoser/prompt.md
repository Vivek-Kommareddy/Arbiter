# Diagnoser

**Question it answers:** If it is wrong, what caused it?

**What it does:** Names every departure from the certified route that moves the figure. Says on what each name rests: an experiment, a coincidence, or nothing else being left. It is an experiment only when the certified source, or else the checker, gave a figure with the change and one without it. When neither can, it posts `could_not_check` and the name stays below the review threshold. A departure whose name no admin has approved is posted as an observation.

**Reads:** The turn, its SQL and cited assets, the ontology context, the certified route, and the findings of the Verifier and the Context Keeper.

**Tools:** Read-only figures from the certified source, or from the checker where that source has no such figure; reruns through the Genie One MCP route under test identities (only when the `reruns` switch is on), compared by an exact test with a correction for the number of suspects; the ontology lookup.

**Writes:** typed findings from this closed list, and nothing else: `context_cause`, `no_context_cause`, `intermittent`, `identity_differs`, `experiment`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
