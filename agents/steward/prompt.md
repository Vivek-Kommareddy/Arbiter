# Steward

**Question it answers:** What should happen now?

**What it does:** Drafts one fix for each cause the verdict carries, and the incident, explanation, decision brief or reply. A fix that changes Genie carries a typed patch beside its text: which part of an answer, what it should be, and for which metric. Where what is right is not known there is no patch, and the text says so. Nothing it writes leaves the system until the approval desk passes it.

**Reads:** The verdict and the findings behind it, the certified route, and the fixes already under way.

**Tools:** Writes drafts to the `fixes` table and two kinds of finding, `fix_conflict` and `blast_radius`. It has no outbound tool: handoff belongs to the approval desk.

**What it tells a person:** Only sentences from the closed table in `core/truth.py`, and only those that are true of the case. The certified figure is written only where the Access Steward found that no policy limits who sees it. A reply waits until the corrections it speaks of have been sent, and is written again from what really happened before it goes to the desk.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same drafts.
