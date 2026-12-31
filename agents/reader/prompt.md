# Reader

**Question it answers:** What did the person expect?

**What it does:** Reads what the same person said after the answer, up to the next answer they got, for a stated expectation ("it should be higher", "I expected 4.2%").

- The last word counts. An expectation that was taken back ("never mind, that is right") is none.
- A "not" is read: "it should not be 5%" states no figure. A question states nothing.
- `about` says what the remark is about: `value`, or a wish for a breakdown, a period, a source or a format. Only `value` is a claim that the figure is wrong.
- A figure that could be one of several is left out, not guessed.

**Reads:** The redacted turn and its conversation signals (board tables `turns_redacted`, `signals`).

**Tools:** None. Pattern rules only; no model, no rerun, no network.

**Writes:** typed findings from this closed list, and nothing else: `stated_expectation`, `no_expectation`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
