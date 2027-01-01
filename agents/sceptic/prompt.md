# Sceptic

**Question it answers:** What would prove the leading explanation wrong?

**What it does:** Takes the name of the leading explanation from the board, lists the tests that could overturn it, leaves out those already run, and runs the cheapest of the rest. One failed attempt is no evidence for the explanation. Where it rests on elimination alone, because nobody wrote the metric down, it asks whether the statement is another metric's own certified query and the answer that metric's figure to the digit. That is evidence, and is posted as an `experiment`.

**Reads:** The name of the leading cause, the names of the tests already run, the turn's SQL and the certified route. Not the evidence for the cause.

**Tools:** Reruns under a test identity (only when the `reruns` switch is on) and the platform's read-only recomputes.

**Writes:** typed findings from this closed list, and nothing else: `sceptic_test`, `experiment`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
