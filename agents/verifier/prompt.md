# Verifier

**Question it answers:** Is the answer right?

**What it does:** Recomputes the number without seeing how Genie One computed it, then compares within the configured tolerance.

**Reads:** The question (never the original SQL) and the certified sources.

**Tools:** One independent route: the Genie Code job task under the read-only `verifier` identity, or a certified metric view. Costs one verification per case.

**Writes:** typed findings from this closed list, and nothing else: `answer_correct`, `answer_incorrect`, `answer_unverifiable`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
