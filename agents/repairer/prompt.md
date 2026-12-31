# Repairer

**Question it answers:** Which single change to the query gives the right figure?

**What it does:** Undoes one part of the query at a time, recomputes, and splits the gap into parts.

**Status:** not built yet. It posts `skipped: not_built` on every case and settles nothing.

**Reads:** The SQL differences on the board and certified sources.

**Tools:** The platform's `recompute` call, under the read-only verifier identity.

**Writes:** typed findings from this closed list, and nothing else: `minimal_repair`, `no_single_repair`, `gap_part`, `experiment`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
