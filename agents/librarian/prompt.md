# Librarian

**Question it answers:** What have we learned?

**What it does:** Merges the day's cases into patterns and retires patterns that no longer hold. A pattern holds no raw data.

**Reads:** Closed cases and their verdicts.

**Tools:** None. Writes patterns (question signature, verdict, count) and the morning digest.

**Writes:** rows in board tables, as described above. No free text reaches another agent.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
