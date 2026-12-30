# Sentinel

**Question it answers:** What changed in the world?

**What it does:** Read-only. It opens a case when a change breaks a benchmark question, before anyone asks.

**Reads:** The attached table change feed and the living benchmark.

**Tools:** Benchmark reruns for the questions that touch a changed asset (only when `reruns` is on).

**Writes:** rows in board tables, as described above. No free text reaches another agent.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
