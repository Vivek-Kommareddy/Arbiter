# Repairer

**Question it answers:** Which single change to the query gives the right figure?

**What it does:** Puts one clause of the query back to the certified form at a time, asks the certified source for the figure, and splits the gap into parts that add up to it. What no certified figure can show stays `unexplained`. It does so for a clause whose cause no administrator has approved as well: the person who decides is shown which clause it was and that nothing else is left to explain.

**Reads:** The turn's SQL, the certified route for the question and the Verifier's finding.

**Tools:** The platform's `recompute` call, under the read-only verifier identity.

**Writes:** typed findings from this closed list, and nothing else: `minimal_repair`, `no_single_repair`, `gap_part`, `experiment`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
