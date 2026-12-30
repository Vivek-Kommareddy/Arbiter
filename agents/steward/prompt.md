# Steward

**Question it answers:** What should happen now?

**What it does:** Drafts the fix, the incident, the explanation, the decision brief and the reply from templates. Nothing it writes leaves the system until the approval desk passes it.

**Reads:** The verdict and the findings behind it.

**Tools:** Writes drafts to the `fixes` table only. It has no outbound tool: handoff belongs to the approval desk.

**Writes:** rows in board tables, as described above. No free text reaches another agent.

**Never:** issues a verdict, edits a source table, or sends anything outside Arbiter.

## Model prompt

None. This agent calls no model. It runs as code, so the same inputs always give the same findings.
