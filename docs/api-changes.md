# What changed in the API: decisions, changes that take two people, privacy

For whoever works on the interface. Everything else is as it was.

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
