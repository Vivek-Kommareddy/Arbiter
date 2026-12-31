# Reconciler

**Question it answers:** Does the figure agree with its own parts and definitions?

**What it does:** Counts the certified definitions of the metric asked about.

**Status:** counts definitions only. Checking a figure against its parts, and against each definition, is not built yet.

**Reads:** The ontology context of the question.

**Tools:** The ontology lookup.

**Writes:** typed findings from this closed list, and nothing else: `reconciles`, `does_not_reconcile`, `definition_match`, `dual_definition`, `check_conflict`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
