# Runbook

## Every day

- **Operations** shows the pulse. All checks green means intake is fresh and
  every dependency answered. A failing critical check puts Arbiter in safe
  mode by itself: reruns and outbound actions pause, intake continues.
- **Approval desk**: fixes wait here. Approve or reject each with a reason.
- **Cases, Needs review**: belief verdicts, unresolved cases and low-confidence
  verdicts wait for a reviewer.

## Stop everything

Operations, stop switch (admin, with a reason). Reruns stop, auto mode stops,
approved fixes are held. Intake keeps reading so nothing is lost. Release it
the same way; held fixes then go out if outbound is on.

## A fix made things worse

Approval desk, Decided, **Roll back** (with a reason). If the fix type was in
auto mode it has already returned to manual by itself and raised an alert. The
case reopens.

## A verdict was wrong

Open the case, **Review verdict**, Overturn, choose the right verdict and give
the reason. The overturn is counted against the rule that fired (Operations,
Auditor). If the overturn rate passes its threshold an alarm shows there.

## Auto mode suspended itself

Admin, Approval modes shows the type as suspended with the reason. Read the
case, fix the cause, then set the type back to auto by hand. It never
re-enables itself.

## Jobs

| Job | Schedule | Does |
|---|---|---|
| intake | every 15 minutes | intake, then investigate |
| hourly | hourly | pulse, sentinel, watch |
| nightly | 02:20 UTC | benchmark, ledger, librarian, auditor, retention |

Any job can be run by hand from Operations or with `python -m jobs.run <name>`.
Intake is idempotent: it reads from a watermark and running it twice adds nothing.

## Changing the rules

Edit `rules/challenger.yaml`, deploy, and press Compare in Operations. The
challenger is replayed over reviewed cases. Promote it (copy it over
`rules/rules.yaml` with a new version) only if it agrees with reviewers more
often than the champion.

## Privacy

- Raw questions, answers and SQL live in the restricted schema. Only named
  reviewers read it, with their own rights, and each view is logged.
- People are stored as salted hashes. Changing the salt unlinks all history.
- No screen shows a group smaller than `privacy.min_group_size` (5).
- Belief verdicts are shown by team and topic only. There is no per-person view
  and none should be added.
- The retention job deletes turns older than `privacy.retention_days`.
