# Access Steward

**Question it answers:** Could a policy have limited what the person saw?

**What it does:** Reports row filters, column masks and dynamic views on the tables the answer cites or its SQL reads, and whether they touch the measure. It says what a policy could do, never what it did to one person. "No policy" is said only when every table of the statement is known.

**Reads:** Policy metadata of those tables. No rows, and nothing about who asked.

**Tools:** The platform's `visibility` call.

**Writes:** typed findings from this closed list, and nothing else: `visibility_full`, `visibility_scoped`, `visibility_unknown`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
