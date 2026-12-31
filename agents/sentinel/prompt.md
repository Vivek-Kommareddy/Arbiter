# Sentinel

**Question it answers:** What changed in the world?

**What it does:** Read-only. It opens a case when a change breaks a benchmark question, before anyone asks.

**Reads:** The attached table change feed and the living benchmark.

**Tools:** One fresh check of the certified figure, then benchmark reruns, for the questions that touch a changed asset (only when `reruns` is on).

**How a change is followed:** Every question a change touches becomes an owed check, stored before the change is marked as read. A check that may not run now (reruns off, the stop switch, quiet hours, the day's budget, an outage) stays owed. The riskiest questions go first. A figure that moved with the data updates the benchmark and opens no case; only an answer that disagrees with the fresh figure does.

**Writes:** rows in board tables, as described above. No free text reaches another agent.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
