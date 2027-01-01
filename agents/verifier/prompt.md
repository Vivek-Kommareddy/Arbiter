# Verifier

**Question it answers:** Is the answer right?

**What it does:** Recomputes the number without seeing how Genie One computed it, then compares within the configured tolerance. A check that covered another period, segment or metric than the person asked for is thrown away. A figure that agrees only when its digits are grouped another way settles nothing. When check and answer differ, Arbiter's own query on the certified route decides between them. A figure off by a power of ten is reported as a wrong unit or scale, and only when that second route confirms the size.

**Reads:** The question as resolved from the conversation (never the original SQL), the text of the answer, and the certified sources.

**Tools:** One independent route: the Genie Code job task under the read-only `verifier` identity, or a certified metric view. Costs one verification per case, and one recompute where the two differ or the check was of no use.

**Writes:** typed findings from this closed list, and nothing else: `answer_correct`, `answer_incorrect`, `answer_unverifiable`, `unit_or_scale_mismatch`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
