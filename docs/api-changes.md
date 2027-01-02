# What changed in the API

For whoever works on the interface. The second wave comes first; what the first wave changed (errors, deciding,
changes that take two people, privacy) follows it and still holds. A later change to a shape is added under
**Changes to this page** with its date.

## Changes to this page

- 2026-12-31: first version of the second wave.
- 2026-12-31, later the same day, once the code was there:
  - `my-feedback`: two more statuses. `question_for_you`: one question was sent to this person and `may_say_still_wrong` is true
    while the case is still open: the form is how they answer. `fix_sent`: something was sent and whether it helped is not known.
    `watching`, `fix_sent` and `fixed` are three different things: do not show the first two as fixed.
  - After `still-wrong`, read `GET /api/my-feedback` again rather than showing the reply: for staff the reply passes the privacy gate.
  - Desk rows have `waiting_since`: when the fix came to the desk. `due_at` is counted from it. `assignee=me` includes the work of
    people who delegated to this person. `halted` is a sentence or null.
  - `item.proof.runs` is the number of runs with the fix. `low` and `high` belong to `after`; `gain_low` and `gain_high` to `gain`.
  - `POST /api/quality/rule-set` takes the `version` as `rule_sets` gives it (for example `2027.01-4`) and answers 202, as does `/back`.
    Offer the way back only when `may_go_back`. In a workspace `accept-evidence` answers 202 and a job does it (below).
  - Governance items have `domains` (every subject area). `metric` is null where it is not known; `label` is then the question.
    A ruling on a metric nobody disputes is 404.
  - `evidence.would_change.others`: up to three more sentences, each a single other change that would alter the verdict too.
  - `GET /api/contested` and `GET /api/inbox` stop at 200 rows a list, the open and weightiest first. `contested` has `total`; each
    owner of the inbox has `case_count` and `incident_count`: show these, not the length of the list. The governance page itself
    reads `GET /api/governance/metrics`.
  - Search: a fix leads to `/desk/{fix_id}`, and the second line of a hit is in words, not codes.
  - A bulk decision writes one approval row for each fix. `results[].detail` is a full sentence when `ok` is false.
  - The body of a delegation takes `role`: `reviewer` or `approver`.
- 2026-12-31, after the review:
  - `still-wrong`: `expected_value` that is not a plain number up to 1,000,000,000,000,000 either way is 400, and nothing is recorded.
  - A recall under `my-feedback` and on the register says "This answer was wrong" only where a check gave another figure. Otherwise:
    "This answer was read from data that was not right. Whether the figure itself was wrong is not known."
  - Desk rows form a group only when their case names a table and the target is the same as well.
  - Figures below a thousand are shown with four digits that count (`0.042`, not `0.0`). A client that rounds should do the same.
  - A case can have more than one data incident: one for each table that was wrong.

- 2026-12-31, third wave:
  - `GET /api/ops/records` (admin, reviewer, approver): `reconciler` `{"last_run", "repaired", "broken", "overdue"}` (the hourly check of the records),
    `seals` `{"state", "seals", "last", "newer_lines", "alert", "sentence"}` (never how many lines: that tells what became of a small group's case) and `watches`
    `{"running", "ended_not_read", "next_ends", "helped", "did_not_help"}`. `last_run` and `last` are null where the job has not run.
  - `GET /api/second-looks` (staff): the verdicts drawn for a second look: `cases`, `total`, `page`, `page_size`, `pages`, `escapes`, and
    `may_look`: whether this person may give one. Governance may read it.
  - `GET /api/desk/items/{fix_id}` takes the filters of the list as query parameters. `before_id` and `next_id` are then the
    neighbours in that list, and `place` is `{"list", "at", "of"}`. `item.policy` is `{"mode", "undoable"}`; `item.auto_checks` is what an automatic
    approval would have asked, one row a check.
  - `GET /api/changes`: a request about a proposal carries the `proposal` itself, with its `sentence`.
  - `GET /api/overview`: `first[]` has one row for each metric and cause, with `metric` and `alike` (how many more cases are like it).
    `controls.shipped` is how the switches are delivered, and `controls.demo` whether the demo turned some on.
  - The agent board: `live` is `{"now", "waiting", "held_up", "usual_ms"}`, the investigations that run at this moment. One investigation has `story`:
    `turns`, `exchanges`, `turning` (where another explanation came to stand out, above 30% and ten points ahead of the next, and through what), `ends` (a sentence when nothing stands out at the end, or nothing changed) and `quiet` (agents with nothing to report, and what they looked at).
  - `GET /api/friday`: `contribution` for each agent: `cases`, `used`, `against`, `turned`, `claims`.
    `runs` for each agent is now the number of cases it worked (a case worked again counts once), counted from the messages it sent, and `strikes` and `violations` are counted from the recorded events.
  - `GET /api/learning`: `learned.from` (the cases something was learned from, each with a `sentence`, `taught` and `since`), `learned.effects`, and a
    `sentence` for each of `priors`.
  - `GET /api/governance/metrics`: `questions_settled`: rulings on one exact question, which leave the metric open.
  - `my-feedback`: `note` says that a reply was held back or is older than the last time the case was opened, or null. New statuses: `wrong_again`, a correction
    had left before this person asked; `known_before`, only an access request or an incident had; `not_fixed`, what was sent since did not help or was taken back.
  - `GET /api/learning`: in `learned.from[]`, `said` is the code of the verdict that a person replaced (`unresolved`, `belief_wrong`, `ai_wrong:wrong_source`), not the
    name it is counted under.
  - `GET /api/ops/records`: `seals.state` stays `broken`, with its `alert`, once a full check found a difference. Marking the alert as read changes nothing here.
  - The client holds every answer against `app/frontend/src/shapes.json`, which is made from the app's own answers:
    `ARBITER_MODE=sim PYTHONPATH=.:tests python -m interface.shapes`. Make it again when a field is added or changes its type.
- 2027-01-01, fourth wave:
  - A fix has `taken_back` wherever one is shown (`/api/desk/items`, one item and its `siblings`, `/api/cases/{id}`): null unless its state is `reverted`, else
    `{"live", "sentence", "by", "at"}`. `live` is true when Arbiter could not undo the fix at its target, null when nobody knows, false when it is undone there.
    "Rolled back" by itself is not true to a reader while `live` is true or null: show the sentence. `by` and `at` name the person who undid it by hand.
  - New: `POST /api/fixes/{fix_id}/undone-by-hand` (approver, admin) `{"reason": "..."}`: the change is gone at its target because a person took it away there.
    400 for a fix that was not rolled back, 409 when it is on record as undone. It ends the alert, and the log has `fix.undone_by_hand`.
  - `GET /api/ops/records`: `seals.state` has a fifth value, `settled`: a difference an admin explained. New beside it: `checked` `{"time", "ok", "differences"}` (the last
    full check, null before the first), `settled` `{"time", "by", "differences", "note"}` or null, `open` `{"check_id", "time", "differences", "earlier"}` or null (the check
    nobody has explained, and how many others before it found something else), and `may_settle`: true when that check read the log to its end.
  - New: `POST /api/ops/records/settle` (admin) `{"reason": "...", "check_id": "..."}`, with the `open.check_id` the person had before them when they began to write: answers what
    `GET /api/ops/records` does. 409 when there is nothing to explain, when a later check found something else, when the check could not read the whole log, and in a
    workspace when the app was not given the key it signs explanations with (docs/setup.md). No line of the log changes.
  - `corrected_value` of a recall in `GET /api/recalls` and `GET /api/cases/{id}` is null while the certified figure is in doubt, for every role. In the register
    `sentence` says why. `reason` is still `corrected`: null alone does not mean that no figure is known.
  - `evidence.next` of a case: when a fix may still be live at its target and something else waits for a person, `sentence` says both, and `to` leads to what waits.
  - `POST /api/quality/accept-evidence`: 200 `{"cases", "sentence"}` in the simulator, **202** `{"cases": null, "sentence"}` in a workspace, where the job of the nightly evaluation
    carries it out. `GET /api/quality` has `evidence_asked` `{"by", "at"}` until then, else null: show it in place of the button.
  - `item.proof.benchmark.unsettled`: how many benchmark questions vary so much that the runs did not settle whether they got worse. They stop nothing: the approver has to read it.
  - `PUT /api/admin/sources` answers 400 with a sentence when the table cannot be read. It was 500.
  - A certified figure is left out of every reply, recall and notice, and of the page a person reads, when two checks of it gave different figures or a table it is worked out from was
    wrong at the time. The sentence says which. That holds after a person agreed with the verdict as well.
- 2027-01-02, fifth wave:
  - `GET /api/cases/{id}`: `case.may_review` is true only when this person's ruling would be taken now. Otherwise `case.review_note` is the sentence that
    says why not and what would bring the case back, or null. Show the review button only with `may_review`. Beside `restricted` there may be
    `restricted_missing`: which right this person lacks to read the original question. The rest of the page stands (it was a 500). In the same way
    `GET /api/cases/{id}/investigation` may have `notes_missing`. `evidence.sources[].material`: whether a problem of that table changes the figure
    (`yes`, `no`, `unknown`).
  - `PUT /api/admin/sources`: a later change of the table, or of the column for the person or the team, answers **202** and waits for a second admin.
    The body takes `reason`. The answer has `rows_tried` and `people`: how many different people the column names in those rows. 400 when the column for
    the person holds the same as an id of the row.
  - `POST /api/admin/privacy/hold` and `/erase`: 409 when nothing is on record for the address; `confirm_none: true` goes on all the same. The answer has
    `questions` and `cases`: what is on record. Lifting a hold that is not there is 409. Once an erasure has been approved, `request.result` of
    `POST /api/changes/{id}/decide` is `{"state", "questions", "cases", "waiting_for_a_hold"}`. `state` is `erased`, `waits` (a hold on somebody else covers the
    cases in `waiting_for_a_hold`) or `queued` (the erasure job does it). `cases_nobody_can_place` stands there only when there are some.
  - `GET /api/governance/metrics`: `definitions[]` are what the catalog says now, else what the agents wrote down, each with its `value`. `ready` is false, and
    `look_in` a sentence, when fewer than two could be read: then do not present a ruling as ready.
  - `GET /api/friday` is about a window: `measured` `{"days", "investigations", "most"}`.
  - `watch_result.sent_together`: how many cases the same change was sent for. They are judged as one.
  - `GET /api/health`: `targets[].note` says why a target has no reading, such as too few investigations. `GET /api/livez` answers ok while every
    connection to the warehouse is busy: busy is not down.
  - `GET /api/quality`: `current.metrics` is null where the last evaluation has no figures this viewer may see.

# Second wave: the screens

Conventions. Every time is ISO text in UTC or null. Every list that can grow is paged:
`page`, `page_size` (at most 200), `total`, `pages`. A `sentence` is ready to show as it stands.
A code (`status`, `state`, `cause`) has its display text in `GET /api/meta`; do not write one into the interface.
**A figure that is not known is null and has a sentence beside it that says why. Never print an empty figure.**

## `GET /api/meta` (everyone)

As before, and `labels`: for every code the API can send, what to print.

```json
{"labels": {
  "verdict":  {"ai_wrong": "The answer was wrong", "...": "..."},
  "cause":    {"wrong_source": "It read the wrong table", "ai_wrong:wrong_source": "...", "data_wrong": "..."},
  "claim":    {"answer_incorrect": "The answer does not match the certified figure", "...": "..."},
  "case_state": {"open": "Waiting to be looked at", "settled": "...", "...": "..."},
  "fix_state":  {"awaiting_approval": "Waiting for a decision", "...": "..."},
  "fix_type":   {"ontology_page": "Definition page", "...": "..."},
  "proof":    {"passed": "Passed", "failed": "Failed", "inconclusive": "Not settled", "skipped": "Not run", "none": "No proof"},
  "watch":    {"helped": "...", "harmed": "...", "inconclusive": "..."},
  "sent_back": {"wrong_target": "...", "...": "..."},
  "recall_state": {"withdrawn": "...", "...": "..."}, "recall_reason": {"corrected": "...", "source_was_stale": "...", "unknown": "..."},
  "sql_part": {"source": "Table", "...": "..."}, "sql_outcome": {"same": "Same", "different": "Different", "cannot_tell": "Not read"},
  "gap_part": {"window": "Period", "...": "..."},
  "feedback": {"looking": "...", "...": "..."},
  "still_wrong": {"period": "It covers the wrong period", "...": "..."},
  "proposal": {"rule_set": "...", "metric_ruling": "...", "threshold": "...", "rule_review": "..."},
  "run_kind": {"current": "...", "what_if": "...", "proposal": "...", "evidence": "..."},
  "action":   {"verdict.ruling_unclear": "...", "...": "..."}}}
```

A code with no entry is a fault: show it with `_` replaced by a space and nothing else.

## Approval desk

`GET /api/desk` stays as it is (the old page uses it). It holds at most 500 rows. The new page uses these.

### `GET /api/desk/items` (staff)

Query: `list` = `waiting` (default) | `held` | `decided` | `check_at_target`; `type`, `verdict`, `cause`, `proof`, `asset`;
`assignee` = `me` | `nobody` | an address; `overdue=true`; `order` = `priority` (default) | `due`; `page`, `page_size` (25).

```json
{"items": [{"fix_id": "fix_1", "case_id": "case_1", "type": "ontology_page", "title": "...", "target": "...", "state": "awaiting_approval",
            "cause": "wrong_source", "verdict": "ai_wrong", "sub_cause": "wrong_source", "confidence": 0.95, "priority": 4.2,
            "question": "...", "assets": ["main.x.y"], "proof": "passed", "created_at": "...", "due_at": "...", "overdue": false,
            "assignee": null, "assigned_for": null, "decided_at": null, "decided_by": null, "decision": null,
            "digest": "...", "group": "a1b2c3d4", "group_size": 3}],
 "total": 812, "page": 1, "page_size": 25, "pages": 33,
 "counts": {"waiting": 812, "held": 0, "decided": 40, "check_at_target": 0, "overdue": 12, "mine": 3, "approved_by_person": 9, "approved_auto": 0, "rejected": 2, "sent_back": 1},
 "choices": {"type": ["ontology_page"], "verdict": ["ai_wrong"], "cause": ["wrong_source"], "proof": ["passed", "none"]},
 "outbound": false, "auto_mode": false, "halted": null, "decide_hours": 48,
 "sent_back_reasons": ["wrong_target", "..."], "some_withheld": false}
```

- `total` counts what matches the filters, `counts` everything. Every waiting fix is on exactly one page.
- `group` is null where a fix may only be decided by itself (a recall notice, an explanation, nobody else like it).
  Fixes with the same `group` may be decided together.
- `assigned_for`: the person who handed their work to `assignee` (a delegation).

### `GET /api/desk/items/{fix_id}` (staff). The address `/desk/:fix_id`

404 when there is no such fix, or it belongs to a case this person may not see.

```json
{"item": {"...every field of a row above": "", "draft": "the full text", "patch": {"part": "source", "to": "main.x.y", "metric": "revenue"}, "patch_sentence": "Answers about revenue read main.x.y",
          "approver": null, "reason": null, "handed_off_at": null, "watch_until": null},
 "case": {"...a row of /api/cases": ""},
 "proof": {"status": "passed", "sentence": "4 of 5 repeats were right with the fix, 0 of 5 without it.", "before": 0.0, "after": 0.8, "runs": 5,
           "low": 0.38, "high": 0.96, "gain": 0.8, "gain_low": 0.2, "gain_high": 0.99, "p_value": 0.02,
           "benchmark": {"total": 20, "before": 18, "after": 18, "regressions": 0, "unclear": 1, "unsettled": 0}, "reason": null, "caution": null, "questions": 3, "cost": 1.4},
 "watch": {"verdict": "inconclusive", "sentence": "...", "note": "...", "before": 0.4, "after": 0.7, "control_before": 0.9, "control_after": 0.9, "other_fixes": 0, "final": false},
 "claims": [{"sentence": "The data owner has been told.", "true": false, "why": "The incident for the data owner has not been sent."}],
 "unmet": ["The data owner has been told."],
 "conflicts": [{"asset": "main.x.y", "with_definition": "def_2", "sentence": "..."}],
 "blast_radius": {"questions": 14, "at_risk": 2, "covered": 9, "sentence": "..."},
 "siblings": [{"fix_id": "fix_2", "type": "reply", "title": "...", "state": "drafted", "cause": null}],
 "after": "If you approve, ...", "may_decide": true, "why_not": null, "before_id": "fix_0", "next_id": "fix_3"}
```

- `proof`, `watch` and `blast_radius` are null when there is none. Any number in them may be null; `sentence` never is.
- `claims` is filled for texts that tell a person something (reply, explanation, recall notice). `true` is null when a
  sentence states nothing that can be checked. **`unmet` is what stops the text from leaving**: show it beside the buttons.
- `may_decide` is false when this person may not decide on this fix (their role, their own complaint, a verdict they
  overturned) or when it is not waiting. `why_not` says which.
- `before_id` and `next_id` follow the default order of the waiting list. Null at the ends.

### `POST /api/desk/decide-group` (approver, admin)

```json
{"items": [{"fix_id": "fix_1", "digest": "..."}, {"fix_id": "fix_4", "digest": "..."}], "decision": "approved", "reason": "..."}
```

`decision` is `approved` or `rejected`. 2 to 50 items. 400, with nothing decided, unless they are all of one `group`:
identical type, verdict, cause, asset and proof status, and neither recall notices nor explanations. Each fix gets its own approval
row and its own checks, so one can be refused while the others pass:

```json
{"results": [{"fix_id": "fix_1", "ok": true, "state": "approved", "detail": null}, {"fix_id": "fix_4", "ok": false, "state": "awaiting_approval", "detail": "This draft has changed since you opened it."}],
 "decided": 1, "refused": 1}
```

One fix is decided with `POST /api/fixes/{id}/decide`, unchanged. Send `opened` with what the person really opened.

### Assignment and delegation

`POST /api/assignments` (reviewer, approver, admin): `{"item_type": "fix", "item_id": "fix_1", "assignee": "someone@...", "due_at": null}`.
`item_type` is `fix` or `case`. `assignee: null` takes the assignment away. Without `due_at` it is due when the desk says.
Reply `{"assignment": {"item_type", "item_id", "assignee", "assigned_by", "due_at", "state", "updated_at"}}` (`state`: `open` or `released`).

`GET /api/delegations` (reviewer, approver, admin):
`{"delegations": [{"delegation_id", "person", "delegate", "role", "starts_at", "ends_at", "granted_by", "state", "now": true, "yours": true}]}`.
`POST /api/delegations`: `{"delegate": "someone@...", "role": "approver", "starts_at": null, "ends_at": "2027-01-10T00:00:00Z"}`. A person hands over
their own work; an admin may name another `person`. At most 60 days.
`POST /api/delegations/{delegation_id}/end`: no body. Reply of both: `{"delegation": {...}}`.

A delegation moves work between lists. **It gives nobody a right**: a delegate who is not an approver still cannot approve,
and an approval is always in the name of who gave it. Say so beside the form.

## Case page

`GET /api/cases/{case_id}` is as before, with these added.

- `fixes[]`: `cause`, `patch`, `claims` and `unmet` (as on the desk).
- `evidence.causes`: every cause the verdict carries, the headline first.
  `[{"cause": "ai_wrong:wrong_source", "headline": true, "asset": "main.x.y", "confidence": 0.95, "basis": "sql_diff", "fix_id": "fix_1", "fix_state": "handed_off", "sentence": "..."}]`.
  `fix_id` null means no fix is drafted for it, and `sentence` says so.
- `evidence.sql_parts`: every part of the SQL that was compared.
  `[{"part": "window", "outcome": "cannot_tell", "expected": null, "found": null, "relation": null, "sentence": "Not read: ..."}]`.
  Mark `cannot_tell` as not read. It is neither a match nor a difference. Empty when no part was reported: `evidence.sql` still holds the older comparison.
- `evidence.gap`: `{"answer": 120.0, "verified": 100.0, "difference": 20.0, "parts": [{"part": "window", "share": 0.75, "value": 15.0, "sentence": "..."}], "unexplained": 5.0}` or null.
- `evidence.visibility`: `{"state": "full" | "scoped" | "unknown", "sentence": "..."}`. Figures are shown to staff either way; the sentence says what a reply may state.
- `evidence.next`: what happens now. `{"sentence": "...", "who": "approver" | "reviewer" | "governance" | "owner" | "arbiter" | null, "to": "/desk/fix_1" | null, "steps": [{"sentence": "...", "done": true}]}`.
- `evidence.would_change`: the shortest change that would alter the verdict, found by running the fixed rules again.
  `{"changes": [{"finding_id": "f1", "claim": "answer_incorrect", "how": "gone", "sentence": "If the figure had not been found wrong"}], "verdict": "unresolved", "sub_cause": null, "review": true, "sentence": "..."}`.
  Null when the case has no verdict, or a person gave it (`sentence` is then in `evidence.would_change_note`).

## What people told us: `GET /api/my-feedback` (everyone, own data)

```json
{"feedback": [{"turn_id": "t1", "time": "...", "question": "...", "thumb": "down",
               "status": "with_person", "sentence": "A person decides on your case next.", "next": "You will find the outcome here.",
               "reply": null, "reply_at": null, "case_id": "case_1", "state": "review", "verdict": null,
               "may_say_still_wrong": false, "still_wrong": null}],
 "recalls": [{"recall_id": "r1", "turn_id": "t2", "question": "...", "state": "notified", "reason": "source_was_stale", "wrong_value": 12.0, "corrected_value": null,
              "sentence": "The table behind this answer was out of date. Whether the figure itself was wrong is not known. Ask the question again before you use the figure.", "notified_at": "..."}],
 "about": ["period", "filter", "source", "definition", "figure", "unanswered"]}
```

- `status` is one of `thanks`, `received`, `looking`, `with_person`, `fixing`, `watching`, `fixed`, `answer_was_right`, `table_was_wrong`,
  `definitions_differ`, `not_settled`, `no_action`, `looking_again`, `question_for_you`, `fix_sent`, `wrong_again`, `known_before`, `not_fixed`. Print `sentence`, then `next` when there is one.
- **Do not link to `/cases/{case_id}` unless the person has a role**: it would be refused. Do not say "reply here": nobody reads a reply. Offer the form below.
- `reply` is the text that was sent about this very question, or null. For somebody whose question was grouped with
  another, `sentence` gives the outcome and there is no `reply`.
- A recall always has a sentence. Show `corrected_value` only when it is not null.

`POST /api/my-feedback/{turn_id}/still-wrong` (everyone; 404 for a turn that is not theirs)

```json
{"about": "period", "direction": "higher", "expected_value": 1200.0}
```

`about` is required, one of the list. `direction` (`higher` | `lower` | null) is what the right figure should be. There is no free text.
409 when the case is still open or this was said already. 400 when `expected_value` is no figure anybody could mean. Reply: the entry of `feedback` as it now stands. The case opens again.

## Governance: `GET /api/governance/metrics` (staff)

One item per metric, whatever the number of cases. `GET /api/contested` stays as it is for the old page.

```json
{"metrics": [{"metric": "net_revenue", "label": "net revenue", "domain": "finance", "cases": ["case_1"], "case_count": 13, "open_cases": 4,
              "definitions": [{"id": "def_1", "source": "main.x.y", "measure": "net_revenue", "aggregate": "sum", "owner": "...", "is_default": true, "value": 100.0}],
              "definitions_sentence": "2 certified definitions exist.",
              "teams": [{"team": "finance", "accepts": true, "rejects": false}], "teams_sentence": "Fewer than 5 raters: not named.",
              "last_seen": "...", "ruling": null, "waiting": null,
              "ruling_scope": {"kind": "metric", "cases_now": 4, "sentence": "A ruling applies to ..."}}],
 "floor": 5, "some_withheld": false}
```

- `cases` holds the first 20. A team that rated both ways is one row with both true, not in two lists.
- `ruling`: `{"precedent_id", "decision", "domain", "effective_from", "expires_at", "decided_at"}`; `waiting`: `{"proposal_id", "decision", "proposed_by", "created_at"}`.
- `ruling_scope.kind` is `metric`, or `pattern` where the metric of the cases is not known: then only the exact question is
  settled, and the form must say so. Print the sentence above the form.

`POST /api/governance/rulings` (governance, admin)

```json
{"metric": "net_revenue", "domain": "finance", "decision": "Net revenue is after refunds.", "reason": "...", "effective_from": null, "expires_at": null}
```

`domain: null` covers every subject area. Reply 202: `{"state": "waiting", "precedent_id": "prec_1", "proposal_id": "prop_1", "sentence": "An admin has to approve it before it decides anything."}`.
400 when one is waiting already. An admin decides it on the learning page (`metric_ruling`).
For `kind: "pattern"` use `POST /api/contested/{case_id}/decide` with `decision`, `reason` and, if the ruling is to end, `expires_at`. The reply
is the same as above, with status 200: a ruling on one question waits for an admin too. In the proposal, `change.case_id` names the case it was made on.

`POST /api/governance/rulings/{precedent_id}/end` (admin): `{"reason": "..."}` takes a ruling of either kind out of force. Reply `{"ended": "prec_1", "sentence": "..."}`, where the sentence says which other ruling applies from then on, if one does;
400 when it is not in force. `questions_settled` now has `precedent_id` and `expires_at`.

## Overview: `GET /api/overview` (staff)

As before, with these changes. Print `windows[key]` beside each figure; do not write a period into the interface.

```json
{"windows": {"turns": "last 30 days", "open_cases": "now", "closed": "last 30 days", "...": "..."},
 "first": ["six rows of /api/cases, open, highest priority first"],
 "recent": ["six rows, most recently changed first"],
 "kpis": {"closed": 12, "closed_ever": 340, "approved_by_person": 9, "approved_auto": 0, "...as before": 0},
 "value": {"days": 30, "recall_notices_sent": 4, "recall_notices_read": 1, "...": 0}}
```

`first` is what the old page called "highest priority" while it showed `recent`.

## Learning, quality and operations

- `GET /api/quality`: `history[].kind` is `current`, `what_if`, `proposal` or `evidence`. An `evidence` run says whether the
  agents still read stored turns the same way; it is no candidate, and its `accuracy` may be null. `rule_sets`: `[{"version": "2", "file": "rules_v2", "in_use": false}]`, `may_go_back: true`.
- `POST /api/quality/rule-set` (admin) `{"version": "2"}`, `POST /api/quality/rule-set/back` (admin, no body): scored and put before
  an admin. Reply `{"proposed": true, "sentence": "..."}`; false when it is waiting already.
- `POST /api/quality/accept-evidence` (admin) `{"reason": "..."}`: reply `{"cases": 3, "sentence": "..."}`, or 202 `{"cases": null, "sentence": "..."}` in a workspace. 400 with the reason when it is refused: show it.
- `GET /api/learning`: `proposals[].sentence` says what would change, for every kind.
- `GET /api/ops`: `audit.escapes`: `{"sampled", "decided", "wrong", "rate", "low", "high", "target", "needs", "sentence"}`: how many verdicts nobody read are wrong,
  from random second looks. `rate` is null until one is decided. `overturn_rate` is about verdicts a person did read: do not show one as the other.
- `GET /api/recalls`: `recalls[].reason`, and `sentence` for the corrected figure.

# First wave: decisions, changes that take two people, privacy

Everything else is as it was.

## Errors

The body is `{"detail": "a sentence to show"}`, except for 422.

| Code | Means |
|---|---|
| 400 | The request makes no sense: a reason is too short, a value is out of range. |
| 401 | Nobody is signed in, or the sign-in does not match the forwarded name. |
| 403 | This role may not, **or this person may not because of what they did before**, or another site started the request. |
| 409 | Somebody was first, or it has changed since. Load it again and show `detail`: it says who decided. |
| 413, 415 | Over 64 KB. Not `application/json`. |
| 422 | A field is missing, unknown or of the wrong kind. `detail` is a list. `true` and `false` must be booleans. |
| 429 | Too many requests. `Retry-After` is in seconds. |
| 503 | The workspace did not say who is signed in. Try again. |

Reasons need 10 characters and may have 4,000. The id of a note (`note_…`) is not a reason.

## Deciding on a draft

`GET /api/desk`: each fix has `digest`. New beside the lists: `sent_back_reasons`,
and `check_at_target` with `counts.check_at_target`. A small group's fix is not in any
of the lists or counts for somebody who may not see its verdict; `some_withheld` says
that this happened. An approver sees it while it waits, and not after it is decided.

`POST /api/fixes/{id}/decide`

```json
{"decision": "approved", "reason": "...", "digest": "the digest that came with the draft", "opened": ["proof", "evidence"]}
{"decision": "rejected", "reason": "..."}
{"decision": "sent_back", "reason": "...", "sent_back": "unclear_wording"}
```

- `digest` is required to approve: 400 without it, 409 when the draft has changed.
- `sent_back` is required with that decision, and is one of `wrong_target`,
  `unclear_wording`, `figure_not_supported`, `too_broad`, `proof_too_weak`,
  `verdict_in_doubt`, `overlaps_another_fix`. The case goes to a reviewer. When
  the verdict is confirmed or corrected, a new draft is made.
- `opened` is optional: what the person opened first. It is kept with the approval.
- Reply: `{"fix": {...}, "case_state": "..."}`.

`POST /api/fixes/{id}/at-target` for a fix in state `check_at_target`: a send ended
without an answer and a person looked.
`{"found": true, "reason": "..."}` finishes it as sent; `false` sends it again.
Reply as above. `retry-handoff` answers 409 for such a fix. Every error status of the
target now ends here, not in `failed`: only a target that was not there is `failed`.

A fix may be `rejected` with a `reason` that starts with `withdrawn: ` and no person
behind it: the verdict was corrected or its fix was rolled back before it was sent. A
recall notice that goes this way puts its row in `/api/recalls` in state `withdrawn`.

## Reviewing

`POST /api/cases/{id}/review` is unchanged, except that naming the verdict the case
already has is refused.

`POST /api/cases/{id}/second-look`

```json
{"agrees": true, "reason": "..."}
{"agrees": false, "reason": "...", "verdict": "ai_wrong", "sub_cause": "wrong_source"}
```

409 when the Auditor did not draw the case. 403 for whoever reviewed it or decided
on its fix. `verdict` is required to disagree: the case opens again under it.

## Changes that may wait for a second admin

These routes take a `reason` and answer with these fields beside what they
answered before:

```json
{"state": "applied" , "request_id": null, "applied": {}, "waiting": {}, "why": []}
{"state": "waiting", "request_id": "chg_...", "applied": {"flags": {"reruns": false}}, "waiting": {"flags": {"outbound": true}}, "why": ["outbound would be turned on"]}
```

200 when all of it is done; **202 when part of it waits**. `reason` is needed only
when something has to wait (400 without it).

| Route | Body | Waits |
|---|---|---|
| `PUT /api/admin/features` | `{"flags": {"outbound": true}, "reason"}` | outbound and auto mode, on |
| `PUT /api/approval-modes/{type}` | `{"mode", "min_confidence", "unlocked", "reason"}` | auto, a lower threshold, an unlock |
| `PUT /api/admin/gate` | `{"dependencies": {}, "other_checks": {}, "reviewed_by", "reviewed_on", "reason"}` | anything cleared |
| `POST /api/ops/stop` | `{"on": true}` or `{"on": false, "reason"}` | releasing. Any staff role may press it, without a reason. The reply also has `stopped`. |
| `POST /api/learning/proposals/{id}/decide` | `{"decision": "approved", "reason"}` | approving what sends fewer verdicts to a person. The fields are under `change`. |
| `POST /api/admin/privacy/erase` | `{"person": "address or p_ hash", "reason"}` | always. 409 under a legal hold. |

The incident remedy `release_stop` waits too: `done[0].result` holds these fields.

`GET /api/changes?state=waiting` (admin, governance; without `state`, all of them):

```json
{"requests": [{"request_id": "chg_...", "action": "features", "subject": "", "change": {"flags": {"outbound": true}}, "requested_by": "...", "reason": "...",
               "state": "waiting", "created_at": "...", "expires_at": "...", "decided_by": null, "decision_reason": null, "decided_at": null, "yours": false}],
 "waiting": 1, "two_person": true}
```

`state` is `waiting`, `approved`, `applied`, `rejected`, `expired`, `stale` or
`failed`. With `yours` true, offer to withdraw it, not to approve it.

`POST /api/changes/{id}/decide` (admin): `{"decision": "approved" | "rejected", "reason"}`,
reply `{"request": {...}}`. 403 for the admin who asked. 409 when it was decided,
has expired, or what it would change has changed.

## A person's records

`GET /api/admin/privacy` (admin, governance): `{"hold_everyone": null, "held_people": 0, "to_erase": 0}`.
`POST /api/admin/privacy/hold`: `{"on": true, "reason": "...", "person": "address or p_ hash"}`.
Without `person` it covers everyone. An admin or governance places a hold; only
governance lifts one.

## What may be null now

- `team`, `channel` and `conversation_id` beside a case are null for everyone but
  the reviewer working it. `answered_at` and the time of a turn are a date or null.
- `"withheld": "small_group"` on a case: too few people had asked about the subject.
  `state` is `settled` once it has a verdict; everything else that follows from the
  verdict is null or empty, `reach`, `impact`, `priority`, `reopened`, `updated_at` and
  `closed_at` included. Show "Withheld: a small group", never "no verdict". `settled` is
  not a value of the `state` filter.
- Fixes, recalls, messages and log entries of such a case are left out of every list.
  `/api/audit` says so with `some_withheld`, the export with the header
  `X-Arbiter-Export-Withheld`, and `/api/audit/entry/{id}` answers 404.
- `/api/beliefs`: `count`, `confirmed` and `people` are rounded down to a multiple of
  `rounded_down_to`. `hidden_small_groups` is null.
- `patterns` is no longer in the digest of `/api/inbox`. `awaiting_approval` there may be
  null, and so may an owner's `open` and `closed`, with `top` empty. A pattern in `/api/ops` may lack `last_seen`.
- `people` in the demand figures (`/api/overview`, `/api/ledger`) is "at least": it is
  never more than five.
- `/api/learning`: `truth` of a playbook, and `counts` of a prior, may be null.
- `/api/ops` shows entries about access and settings to admins only.

## Every request

JSON bodies need `Content-Type: application/json`. A page on another site cannot
change anything. The content policy allows the app's own scripts only, and the one
inline script that is in `index.html` when the app starts.
