# Lineage

**Question it answers:** Were the tables behind the answer sound?

**What it does:** Checks the tables the figure was read from, and up to three levels of tables that feed its columns, as they were at the time of the answer. A table is blamed (`material: yes`) only when two figures were compared: the one it gives now, and the one from before anything changed in the last day, whatever was written after the damage. A suspicion that no figure could test says `material: unknown` and stays below the review threshold, so a person looks. `complete` is false when a table could not be read or when more than twelve tables feed the answer.

**Reads:** The turn's SQL and cited assets, table health, change history and lineage.

**Tools:** Table history and lineage as of the time of the answer, and at most $0.30 of read-only figures on two versions of a certified table.

**Writes:** typed findings from this closed list, and nothing else: `source_unhealthy`, `source_healthy`, `source_changed`, `source_unknown`, `experiment`, `could_not_check`, `skipped`. The shapes are in `board/findings.py`; a finding with free text is rejected.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
