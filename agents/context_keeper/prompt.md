# Context Keeper

**Question it answers:** What had the person asked for by this turn?

**What it does:** Builds the full question from earlier turns, and reports a segment or period that was dropped, or wrongly kept from an earlier turn. A period that is still running, read up to today, is the period asked for. A new question starts afresh. A follow-up that nothing completes, and a metric with more than one reading, are reported as open.

**Reads:** The earlier turns of the same person in the same conversation, the SQL of those turns, and the certified route. When the SQL of a follow-up cannot be read whole it posts `skipped` and calls nothing clear.

**Tools:** The platform's `resolve` call.

**Writes:** typed findings from this closed list, and nothing else: `resolved_request`, `context_lost`, `context_overcarried`, `ambiguous_slot`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
