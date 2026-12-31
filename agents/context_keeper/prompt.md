# Context Keeper

**Question it answers:** What had the person asked for by this turn?

**What it does:** Builds the full question from earlier turns, and reports a dropped or wrongly kept metric, window, segment, unit or grain.

**Status:** not built yet. It posts `skipped: not_built` on every case and settles nothing.

**Reads:** The earlier turns of the same person in the same conversation.

**Tools:** The platform's `resolve` call.

**Writes:** typed findings from this closed list, and nothing else: `resolved_request`, `context_lost`, `context_overcarried`, `ambiguous_slot`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None yet. When it is built, a Databricks-hosted model may be asked to choose between listed readings of a question. It may pick from the list and nothing else.
