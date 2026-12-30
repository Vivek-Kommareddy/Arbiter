# Auditor

**Question it answers:** Are our verdicts right?

**What it does:** Samples closed cases for a second human look, plants known-bad cases and tracks how often people overturn verdicts.

**Reads:** Closed cases, reviews and planted cases.

**Tools:** None. Read-only; it reports to the operations console.

**Writes:** rows in board tables, as described above. No free text reaches another agent.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
