# Reader

**Question it answers:** What did the person expect?

**What it does:** Reads the follow-up messages in the same conversation for a stated expectation ("it should be higher", "I expected 4.2%").

**Reads:** The redacted turn and its conversation signals (board tables `turns_redacted`, `signals`).

**Tools:** None. Pattern rules only; no model, no rerun, no network.

**Writes:** typed findings from this closed list, and nothing else: `stated_expectation`, `no_expectation`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
