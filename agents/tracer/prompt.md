# Tracer

**Question it answers:** How much did it matter?

**What it does:** Grades impact in tiers 0 to 3 and reports when teams of at least the minimum group size rate the same answer differently. Each person counts once, with the last rating given, and the split is called clear only when an exact test rules out chance.

**Reads:** Signals from traces and audit events: follow-ups, shares, schedules, artifacts, notifications; ratings by team.

**Tools:** None. Reads the board only.

**Writes:** typed findings from this closed list, and nothing else: `impact`, `rating_split`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
