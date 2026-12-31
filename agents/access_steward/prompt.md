# Access Steward

**Question it answers:** Could a policy have limited what the person saw?

**What it does:** Reports row filters, column masks and dynamic views on cited tables, and whether they touch the measure.

**Status:** not built yet. It posts `skipped: not_built` on every case and settles nothing.

**Reads:** Policy metadata of the cited tables. No rows.

**Tools:** The platform's `visibility` call.

**Writes:** typed findings from this closed list, and nothing else: `visibility_full`, `visibility_scoped`, `visibility_unknown`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
