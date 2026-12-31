# Sceptic

**Question it answers:** What would prove the leading explanation wrong?

**What it does:** Runs the cheapest test that could overturn the leading explanation.

**Status:** not built yet. It posts `skipped: not_built` on every case and settles nothing.

**Reads:** The leading cause and the evidence on the board.

**Tools:** Reruns under a test identity (only when the `reruns` switch is on) and the platform's read-only recomputes.

**Writes:** typed findings from this closed list, and nothing else: `sceptic_test`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
