# Lineage

**Question it answers:** Were the tables behind the answer sound?

**What it does:** Checks every cited table for freshness, quality and a change just before the answer.

**Status:** cited tables only. Upstream tables, the kind of change and whether it moved the figure are not checked yet.

**Reads:** The turn's cited assets, table health and change history.

**Tools:** Table history, as of the time of the answer.

**Writes:** typed findings from this closed list, and nothing else: `source_unhealthy`, `source_healthy`, `source_changed`, `source_unknown`, `experiment`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
