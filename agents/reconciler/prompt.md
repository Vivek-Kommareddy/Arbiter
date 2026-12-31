# Reconciler

**Question it answers:** Does the figure agree with its own parts and definitions?

**What it does:** Computes the figure under each certified definition when the answer is not the checked figure. Holds both the answer and the check against the arithmetic an admin declared for the metric. A metric view is cut by a column or by time only where the admin wrote `adds_up: true`. Reports a conflict when the SQL follows the certified route in every part and the check still disagrees, when two routes differ, or when it is the check that breaks the arithmetic.

**Reads:** The findings of the Verifier and Forensic, the certified definitions, and `verify.metric_identities`.

**Tools:** The ontology lookup, and Arbiter's own read-only query on certified sources, within the cost its charter allows. A test it cannot finish within that is not begun.

**Writes:** typed findings from this closed list, and nothing else: `reconciles`, `does_not_reconcile`, `definition_match`, `dual_definition`, `check_conflict`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
