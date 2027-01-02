# Runbook

## Every day

- **Operations** shows the pulse. Green means the warehouse answered and
  intake is fresh. Genie One, the verifier and the model endpoints read
  "switched on, not checked": the pulse does not call them. **System health**
  is the screen that tells you whether work is flowing. A failing critical check puts Arbiter in safe
  mode by itself: reruns and outbound actions pause, intake continues.
- **Approval desk**: fixes wait here. Approve or reject each with a reason.
- **Cases, Needs review**: belief verdicts, unresolved cases and low-confidence
  verdicts wait for a reviewer.

## Stop everything

Operations, stop switch. Anyone on staff may press it, with a reason, and it
works at once. No case is investigated while it is on, reruns and auto mode stop,
and approved fixes are held. A case that is being worked stops after the step it
is in. Feedback is still read, so nothing is lost.

Releasing it takes two admins: one asks, another approves the request. Held
fixes then go out if outbound is on. (With `duties.two_person: false` in the
configuration file one admin can release it; that is logged and shown as an
incident.)

## A fix made things worse

Approval desk, Decided, **Roll back** (with a reason). The fix is marked
reverted and its case goes back to a reviewer. Arbiter can undo at the target
only what its connector can undo. When it cannot, or when the step was cut
short and nobody knows, the fix reads **Taken back here, may still be live** and an
incident stays open. Look at the target, undo the change there, then open the
fix on the desk and press **I undid it by hand** (an approver or an admin, with a
reason). That is logged, and it ends the incident. Marking the alert as seen closes
the incident too, but not the matter: the fix keeps saying that the change may be live. (No connector for a real
workspace can undo anything yet, so there every rollback ends this way.)

If the fix type was in auto mode it has already returned to manual by itself and
raised an alert.

## A verdict was wrong

Open the case, **Review verdict**, Overturn, choose the right verdict and give
the reason. The overturn is counted against the rule that fired (Operations,
Auditor). If the overturn rate passes its threshold an alarm shows there.

## FRIDAY suspended an agent

An alert shows on Operations and the agent's card on the FRIDAY page turns
red. The guardrail log on that page says what the agent did. While it is
suspended, cases that need it go to a person. Fix the cause (usually a prompt
or a platform change), run the agent's tests, then **Reinstate** with a reason.

## FRIDAY proposed a change

Learning, Proposed changes. Each proposal shows its replay on past verdicts:
how many wrong verdicts it would have caught and how many extra reviews it
costs. Approve or reject with a reason. Nothing changes until you approve.

## Auto mode suspended itself

Admin, Approval modes shows the type as suspended with the reason. Read the
case, fix the cause, then set the type back to auto by hand. It never
re-enables itself.

## Jobs

| Job | Schedule | Tasks, in order |
|---|---|---|
| setup | by hand, after each deploy | setup (creates tables, adds new columns, records the schema version), gate |
| intake | every 15 minutes | intake |
| workers | every 10 minutes | `worker_1`, `worker_2`, `worker_3` side by side; each takes no new case after 8 minutes |
| hourly | hourly, at :07 | pulse, sentinel, watch, reconcile, health. `sentinel` only puts the benchmark questions that are due in the queue. A worker takes one only when no case is due |
| nightly | 02:20 UTC | benchmark, ledger, then two branches: learning, evals; and librarian, auditor, retention, backup |
| seal | hourly, at :45 | seal. Runs under its own identity (`seal_sp`) with its own secret scope |
| verify_audit | 04:15 UTC | verify_audit: reads the whole log again and checks every seal and every decision. Same identity |
| erasure | 03:30 UTC | erasure: removes the records of people whose erasure two admins approved. Runs under its own identity (`erasure_sp`) |
| restore | by hand only, with a `backup_id` | restore |

The workers are a job of their own, so a long queue never holds up intake. In
the hourly job, watch, reconcile and health run even when the task before them
failed; in the nightly job, so do retention and backup (`run_if: ALL_DONE`).

Every schedule ships paused. `python -m jobs.run <name>` runs one job by hand.
Intake is safe to run twice and safe to run again after it failed half-way.

A job that finishes but needs a person **shows red on purpose**, so its failure
mail goes out: the gate is not passed, a service target is missed, the nightly
evaluation is worse than its reference, a case was set aside, or the directory
table could not be read, the store did not come back within a worker's time,
or the reconciler found something it cannot repair. An outage of Genie One, the
verifier or another service does **not** turn a worker red: the cases wait, and
the alert says so. Until notices are wired to a channel, this mail (bundle
variable `notify`) is the only thing that reaches you without opening the app.

## What you are told, and what you are not

| Event | In the app | Pushed to you |
|---|---|---|
| A job crashed | Jobs screen | failure mail |
| Something Arbiter depends on is down | alert, once per outage; System health; Incidents | **nothing**, unless a case waits longer than `queue.max_wait_hours` (12): then failure mail from the hourly job |
| The records do not agree and could not be repaired | alert, once a day per rule; Incidents | failure mail from the hourly job |
| A case or a check was set aside after every retry | System health, Set aside; alert | failure mail from the worker task |
| A service target was missed | System health; alert, once a day per target | failure mail from the hourly job |
| The nightly evaluation got worse | Quality; alert | failure mail from the nightly job |
| A fix could not be sent, or a send was interrupted | alert; the fix shows `failed` | **nothing** |
| A fix was taken back and may still be live at its target | alert; Incidents | **nothing** |
| An agent or an auto mode was suspended | alert; FRIDAY, Approval modes | **nothing** |
| A fix is waiting for approval, a verdict for review | Approval desk, Cases | **nothing** |

Rows marked **nothing** need someone to open the app. Where notices should go
was left open on purpose and is the first thing to settle before production.

## A case or a check was set aside

System health, Set aside. The list holds cases and the nightly checks of
benchmark questions; the row says which. A set-aside check has no case to open:
press **Retry** once the cause is put right, and until then only that one
benchmark question is not being watched.

A case lands here after four failed attempts, or
after its worker died four times while holding it. An outage does not bring a
case here: an attempt that failed because something did not answer is not
counted. The row shows the kind of error and its reference (`err_...`). The
text of an error is kept nowhere, because it can quote a question.

1. Open the worker task's log in the Jobs screen and search for the reference.
   The line holds the case, the step, the kind of error and the files and lines
   it went through.
2. If that was put right since, press **Retry**. The case starts again with a
   clean count.
3. If the same case fails again, leave it set aside and open it: a person can
   still review and close it by hand. Report the error; it is a bug.

Nothing is lost while a case is set aside. It is simply not being worked.

## A service target was missed

| Target | Usual cause | What to do |
|---|---|---|
| Oldest case waiting to be worked | The workers job is paused or failing; or more distinct problems than three workers can clear | Check the workers job's last runs. If it is healthy and the queue keeps growing, add `worker_4`, `worker_5` in `databricks.yml` and deploy. |
| Time to a verdict (cases an outage held up are shown but not counted: the outage has its own alert) | Slow reruns or a slow warehouse | System health, "Working time of one investigation". If one investigation takes minutes, see `docs/scale.md`, "If the warehouse is too slow". |
| Cases set aside; checks of benchmark questions set aside | See "A case or a check was set aside" | |
| Longest a case has waited for something outside Arbiter | An outage of more than 12 hours, or one case whose own request always times out | System health names the service. If it answers others, open the case and review it by hand. |
| Longest a check of a benchmark question has waited | The workers have more cases than they can clear, the checker does not answer, or no checker may run | System health, Checks, says what they wait for. `no_checker`: reruns are on and no checker is switched on or cleared (Admin, Feature switches). The checks go on by themselves within the hour after that is put right. With reruns off, or the day's budget spent, they wait on purpose and this target is not counted. |
| Longest a fix has waited for its result after its watch ended | The `watch` task fails for one fix | Search its log for the fix. The job stays red and one alert names the fix until it is solved. |
| Records that do not agree and could not be repaired | See "The records do not agree" | |
| Share held for a person | Evidence is missing (reruns off, an agent suspended) or the review threshold is high | FRIDAY page for suspensions; Admin, Feature switches for reruns. |
| Peak responses in one hour | Real volume passed the design rate | Nothing breaks at once. Re-run the load test at the new rate before trusting the targets. |

## The nightly evaluation got worse

Quality shows the run, what it was compared with, and the cases it got wrong.
The reference is the best accepted run of the last thirty, so a slow slide is
caught, and a failed night never becomes the new reference.

1. Look at "Cases the rules got wrong". New labels that disagree with the rules
   mean people are overturning a kind of verdict: that is the signal.
2. If one rule is behind it, put it under standing review (Learning proposes
   this by itself) or change `rules/challenger.yaml` and compare.
3. Do not relax the reference. It moves only when a better run is accepted.

After an upgrade that reads statements or answers better, the stored turns read
differently and the evaluation waits for an admin: Quality, **Accept the new
reading**. In a workspace the app writes the request down and a job carries it
out, the nightly one or at once `databricks bundle run arbiter_accept_evidence`
(`python -m jobs.run accept_evidence`). It is refused when an agent crashed on
a stored turn, and when the request is more than two days old; the job is then
red and says why. It is **not** refused because the rules decide worse on the
new reading: look at the comparison on Quality before you ask. Accepting hides
nothing, though: the night after still compares with the runs accepted before,
and is red when cases they got right are now wrong.

## A fix could not be sent

The fix shows `failed`. Arbiter tries three times by itself, then raises an
alert and stops. Fix the connector, then press **Send again** on the fix
(Approval desk, Decided) as an approver or admin. A worker sends it at its next
run and its case then moves on by itself.

`interrupted` means the worker stopped in the middle of sending. Arbiter does
**not** send it again by itself, because the target may already have it. Look
at the target first. If it is not there, press **Send again**. If it is there,
leave the fix as it is and review the case by hand. (When Arbiter knows the
send was delivered and only its own record failed, it finishes the record by
itself and you see none of this.)

## Something Arbiter depends on is down

Genie One, the verifier, the ontology, the Genie Code job, table health and the
model endpoints each have a breaker (`core/breaker.py`). After
`breaker.failures` failures in a row (5), or three in a row that reach over a
quarter of an hour, the breaker opens and nothing calls that service until a
pause is over. The count is kept in the `breakers` table, so it goes on from
one worker run to the next. Then one case tries. If it gets an answer, every
waiting case is released; if not, the pause doubles, up to 15 minutes.

- One alert is raised per outage. A service that fails again within two hours of
  recovering comes and goes: that is the same outage, and only the log says so.
- An outage that fewer calls than that ran into raises no alert. The cases it
  met were tried again and went on.
- A case that ran into the outage goes back to the queue with its attempts
  untouched. No agent is struck and no verdict is reached on half the evidence.
- Work goes on by itself. **There is nothing to retry.** System health shows
  which service is out and how many cases wait for it.

**The warehouse.** It holds Arbiter's own tables, so while it is away nothing
can be written, not even an alert. Every statement is tried three times within
a second, so a short break is not noticed. After that a worker waits, within
its 8 minutes, and goes on when the warehouse is back; otherwise its run ends
red with `store_away`. The next run takes over. A worker that could not hand
back its case leaves it until the lease runs out (30 minutes), and that costs
the case one attempt, because it looks the same as a worker that died.

## The records do not agree

There are no transactions across statements on Delta, so each step is written
down before it is taken (`intents`) and the next run finishes one that was cut
short. Every hour the **reconcile** task checks ten rules about the tables
(`core/reconcile.py`). What follows from the record it repairs, and logs as
`reconcile.repaired`. What does not, it reports and leaves alone:

| Rule | What a breach means | What to do |
|---|---|---|
| `no_send_is_left_undecided` | A fix has been `sending` for over an hour | Look at the target, then settle it on the approval desk |
| `cases_move_on` | A case should be moving and nothing moves it | Open the case; review it by hand if it does not move at the next run |
| any other | The repair itself failed | Search the job's log for the reference on the alert, and report it |

A repair now and then is normal after an outage. The same rule every hour is a bug.

## The activity log does not verify

`verify_audit` shows red and an alert names the first thing it found. It is red
for three reasons:

1. **A seal no longer fits the log.** Rows were changed, removed or added in a
   stretch that had been sealed. Treat it as an incident: compare with a
   backup copy and with the table history (`DESCRIBE HISTORY`), and find out who
   wrote. Nothing repairs this by itself, on purpose.
2. **A decision has no matching entry**, or the other way round: the
   `approvals` table and the log disagree.
3. **The decisions could not be checked at all**, because the seal identity
   may not read `approvals`. Run the grants the setup job prints.

**When you know how it came about,** write it down: Operations, "Is the log
unchanged?", **Write down how it came about** (an admin, with a reason). The page then says
"explained" with the name and the words, and the daily job is no longer red for it. Nothing in the log is
repaired or hidden. It counts only for the differences that were on your screen, as those lines stood then: when a later check finds
anything else, or the same line changed once more, the page says broken again. If another check has found something else while the
form was open, it is refused: read what was found and begin again. Marking the alert as seen settles nothing.

**When the check could not read the log to its end** (`unreadable` in its output), it cannot be explained: nobody knows what else
was changed. Put a readable value into the row it names and run `verify_audit` again. That row then shows as a changed line, which can be explained.

**An explanation that did not come through the app** is found by the next check (`explanation_not_from_the_app`) and explains nothing. Somebody
wrote it into the table by hand: treat it as an incident. Explanations from before they were signed are named as well, once: write the explanation
again. **One that is signed and that no admin remembers writing** means that somebody runs code as the app or has read its key.

`seal` refuses to go on when a head kept in the folder `seal_heads` is no longer
in the chain of the table. After a restore that is expected: the copy is older
than the folder. Anything else means that somebody removed seals. Look into it
first; only then move the head files that are missing from the chain out of the
folder **by hand**, keep them with the incident, and run `seal` again. No job
moves them.

Without `seal_heads`, somebody who removes the newest seals together with the
newest log rows is not noticed. Set it (`docs/setup.md`, step 1).

## Put a backup back

The nightly job copies every table beside itself (`<table>__copy_<id>`) and
keeps seven copies. Copies are for a bad release, a bad change or a bad
deletion. **They do not protect against losing the schema or the catalog**, and
they hold question text for up to seven days longer than the retention period.
Only if backups stop altogether is the newest copy kept longer, until it is as
old as the retention period itself. A copy that was cut short is never offered,
and the next backup or retention run removes it.
**None of this has been tried in a workspace: rehearse it on dev first.**

1. Pause every schedule.
2. Find the copy: run the **restore** job without a `backup_id`. It lists the
   copies that can be put back, changes nothing, and shows red to say so. This
   reads the copies themselves, so it works when the log is gone.
3. Run the **restore** job with that `backup_id`. It refuses an unknown id and
   changes nothing. If it stops half-way, run it again with the same id.
4. Arbiter is now in recovery mode. The **stop switch is on**, and an incident
   lists what needs a person:
   - fixes the log knows were sent are marked as sent;
   - fixes the log knows were rolled back since stay rolled back, and their
     cases wait for a reviewer;
   - fixes that may have been sent show `check_at_target`. Look at each target,
     then settle the fix on the approval desk;
   - if the log since the copy was lost as well, or has a gap, every draft
     waiting for approval says that it may have been sent. Look before you
     approve. A rollback the log lost cannot be known: ask the approvers;
   - what people have set since the copy stays: roles, delegations, thresholds,
     approval modes, a legal hold, suspended agents. A feature switch is on only
     if it was on both in the copy and just before the restore, and auto mode is
     off. The incident names what was switched off: switch it on again if it is
     still wanted. Settings that were gone come from the copy; if that includes
     the roles, check who holds one before you go on.
5. Unpause intake. It reads again everything since the copy, so every complaint
   gets its case back. Decisions people made since the copy are gone from the
   tables and are made again; the log still shows them.
6. When every `check_at_target` is settled, release the stop switch with a
   reason and unpause the rest.
7. If someone's data was erased after the copy was made, erase it again. The
   incident says how many erasures the log holds since then.
8. The next `seal` run refuses when the copy is older than the newest head in
   `seal_heads`. See "The activity log does not verify".

To take a copy before a risky change, run `python -m jobs.run backup`.

## Rolling back a deploy

1. Pause every schedule.
2. `git checkout <previous tag> && databricks bundle deploy -t <target>`.
3. Unpause.

Tables are never dropped and columns are never removed, so older code runs on a
newer schema, and the jobs allow it. The reverse is refused: a job that finds an
older schema version than it needs stops with "run the setup job first". The one schema change that
cannot be undone by redeploying is a new column, and it is harmless.

## Upgrading

Deploy, run the **setup** job, then let the schedules continue. Setup creates
new tables, adds new columns, runs the numbered migrations in `migrations/`
that have not run yet, and reports both. It never rewrites verdicts, findings
or the log.

A migration that was applied is recorded with a checksum. If its file has been
edited since, setup stops and names it: put the file back and write a new
migration instead. A setup that was cut short is finished by running it again.

When a version changes what Arbiter counts, setup also rebuilds what it has
learned from the confirmed cases it still holds, and reports how many
(`memory_rebuilt`). A case past retention counts only its confirmed cause.

## Rotating secrets and identities

- **Connector addresses, service principal secrets:** put the new value in the
  secret scope. Jobs read the scope at start, so the next run uses it. The app
  holds none of these: it never sends anything itself.
- **The key for explanations** (`ARBITER_EXPLAIN_KEY` in the seal scope, `explain_key` in the app's): change both on the same day and start the app
  again. Earlier explanations no longer count after that and have to be written again.
- **The hashing salt must not be rotated.** People are stored as salted hashes;
  a new salt unlinks every person from their history, their recalls and "My
  feedback". If the salt leaks, treat it as a privacy incident and plan a
  re-hash from the source tables instead.
- **A service principal:** create the new one, run the grants the setup job
  prints for it, change the bundle variable, deploy, then remove the old one.

## Housekeeping

- The retention job deletes raw and redacted turns, findings, reruns and model
  notes older than `privacy.retention_days`, blanks the question text on closed
  cases of that age, trims the attempt log, read alerts, the spend ledger and
  old agent threads, and removes backup copies that are too old. What staff
  typed is blanked after `privacy.staff_notes_days` (365), once its case is
  closed. What a legal hold covers is left alone, and the job's log entry says
  so. The signals and scores of a question go with the question, and the steps of
  belief with the closed case. Kept: verdicts, fixes and their drafts, recalls,
  precedents, the labelled set, the benchmark and the activity log
  (`docs/security.md`).
- The nightly evaluation fails for two different reasons, and the alert says
  which: a case that used to be decided correctly no longer is (a regression:
  look at the last change), or the rules decide more than 8% of the labelled
  cases wrongly (a standing measure: the rules need work, usually after many
  overturned reviews; nothing broke last night).
- Grouping keys are built from the redacted question. Changing `privacy.known_terms`,
  the salt, or upgrading across a version that changes how keys are built
  (this one did: numbers are now part of the key) means new complaints stop
  joining cases, precedents and benchmark items opened under the old keys. Old
  cases still close normally. Make glossary changes early in a pilot, and
  expect one duplicate case per recurring problem after a change.
- `python -m jobs.run redaction_audit` counts stored text that still looks
  like an identifier and lists turn ids for a reviewer to open. It is a lower
  bound: it cannot see a lower-case name. Run it on the first day of real
  data, and have a reviewer read a random sample of a few hundred redacted
  questions as well; that reading is the only real measure.
- **Not automated:** `OPTIMIZE` and `VACUUM`. The `work` table is updated
  several times per case and will collect small files. Schedule a weekly
  `OPTIMIZE` on `work`, `cases`, `fixes` and `settings`, or enable predictive
  optimisation on the two schemas.

## Testing a change

Invented data only; none of it needs a workspace.

| When | Command | What runs |
|---|---|---|
| Before a merge | `python -m jobs.suite gate` | Every test of a changed test file, the quickest tests that run a changed function, and with the time left the tests that reach the most other functions. On four free cores it took 4.2, 4.1 and 3.7 minutes for a change of one function, of the configuration, and of 70 files. It measures the change against `main`, or against the remote's when there is no local one; name another branch with `--since`. |
| Every night, and before a deploy | `python -m jobs.suite night` | Every test, on four processes: 10.3 minutes on four free cores. |
| Every night | `ARBITER_DEEP=1 python -m jobs.suite night` | The same tests with the large generated inputs. The reliability and control proofs alone took nearly five hours of one process on a busy machine. |
| Every night | `python -m jobs.mutate --random 120 --seed <a new number>` | Breaks the product in 120 places drawn by chance and says which breaks no test noticed. |
| After a change to a fault's place | `python -m jobs.mutate --jobs 4` | The known faults of `tests/mutants.yaml`. |

- `tests/record` keeps what one played fortnight leaves in every table, shows on
  every page and sends outside, what is found in eight complaints of every fault
  family, and what is read from some 1,300 statements, conditions and sentences. A
  change shows as lines, from what to what. Read them: `python -m tests.record.build`.
  If all of them are meant, `--write` keeps them (`ARBITER_WRITE_RECORD=1` with the
  tests of `test_workspace_record.py`). The record says that something changed,
  never that it is right, and every meant change of behaviour needs it written again.
- The gate goes by a record of which test runs which line, `tests/map.json.gz`.
  `python -m jobs.suite night --map` writes it again; do that when the gate says
  that it does not know many of the changed functions, and commit it.
- The gate prints what it left out. What depends on configuration, rules or
  fixtures is not in the record: the gate takes tests that name the file, or run
  code that names it, and the night has the rest. It does not build or test the
  interface (`npm run build`).
- A break that survives is either a missing test, code nobody needs, or a place
  where the change makes no difference. `docs/test-honesty.md` holds the rate and a
  reason for every survivor of the last sample; a known fault that survives has its
  reason in `tests/mutants.yaml`.

## Changing the rules

Edit `rules/challenger.yaml`, deploy, and press Compare in Operations. The
challenger is replayed over reviewed cases. Promote it (copy it over
`rules/rules.yaml` with a new version) only if it agrees with reviewers more
often than the champion.

## Incidents, the audit trail and search

### Incidents (System, Incidents)

An incident is not a record anybody writes. It is worked out on every read
(`core/incidents.py`) from the alerts, the activity log, the queue, the fixes,
the agents and the settings, over the last 30 days (90 at most). It opens when
the problem appears and resolves by itself when the problem is gone. Nobody
closes one by hand, and there is no incident table: acknowledging, changing
the owner, notes and remedies are entries in the activity log
(`incident.acknowledged`, `incident.assigned`, `incident.note`,
`incident.remedy`). If the same problem comes back after it resolved, it is a
new episode under the same id and has to be acknowledged again.

Severity:

- **Critical.** Arbiter as a whole is stopped or blind: the stop switch or
  safe mode is on, intake is not reading, or five or more cases or fixes are
  stuck for the same reason at once or failed within one hour of each other
  (an outage, not one bad case).
- **Major.** Specific work failed and will not recover by itself: a case set
  aside, a fix that failed or was interrupted while sending, a suspended
  agent, a worse nightly evaluation, a missed service target, a missed planted
  check or a high overturn rate.
- **Minor.** Degraded, nothing lost: auto mode returned to manual, a send
  waiting for the next worker run, traffic above the design rate, a trust
  drop or another unread alert.

What you can do is listed on each incident. Every button carries out an action
that already exists, with that action's own role check and guards, and is
logged. None of them goes around the stop switch, approvals or roles: a send
retried while the stop switch is on is held, not sent.

| Button | Who | Reason | What it carries out |
|---|---|---|---|
| Retry | admin | optional | `core.queue.retry` for the set-aside cases |
| Send again | approver, admin | required for an interrupted send | `core.approvals.retry_handoff` |
| Send what is waiting | admin | optional | `core.approvals.release_held` |
| Reinstate | admin | required | `agents.friday.agent.reinstate` |
| Release the stop switch | admin | required | `core.controls.set_stop` off, then `release_held` |
| Check the dependencies again | admin | optional | the `pulse` job (this is what lifts safe mode) |
| Run intake now | admin | optional | the `intake` job |
| Work the queue now | admin | optional | the `investigate` job |
| Score again | admin | optional | `core.evals` freeze and run |
| Mark all alerts as seen | admin | optional | `core.approvals.alerts_seen` (every unread alert, not only this incident's) |

Any staff role can read incidents. Acknowledging, assigning and notes are for
admins. A required reason is at least 10 characters.

### Audit trail (System, Audit trail)

The activity log as a table, for governance and admins only. Filter by who,
by the start of the action name (`fix.`, `incident.`), by subject or case id,
by time range and by text in the detail. The address bar holds the filters, so
a filtered view can be sent to a colleague.

Export as CSV or JSON lines carries the same filters, newest first, and stops
at 50,000 rows; narrow the time range and export again for the rest. Every
export is itself logged (`audit.exported`) with who, the filters, how many
entries matched and how many were written.

The log's detail holds ids, counts, values from closed lists, error type
names, settings values and the reasons staff wrote. It does not hold raw
questions, answers or SQL. As a second guard the audit screens replace free
text stored under keys such as `question`, `answer`, `sql` or `draft`, and
anything under a credential key, with `[withheld]`, and say which fields were
withheld. People are shown as they are stored: staff emails, hashed ids for
everyone else.

### Search (Ctrl or Cmd + K, or `/`)

Searches cases (question, id, pattern), fixes (title, id), incidents and
agents; governance and admins also get audit actions. Someone with no role in
Arbiter gets matches from their own feedback only. Recent searches are kept in
the page's memory and are gone on reload.

## Privacy

- Raw questions, answers and SQL live in the restricted schema (`turns`). Only
  named reviewers read them, with their own rights, and each view is logged.
  The app's own identity is never granted that table.
- Typed evidence (findings, reruns) is shown to people who hold a role in
  Arbiter. Someone with no role sees their own feedback and nothing else.
- Redaction is pattern based and cannot recognise every name. See
  `docs/security.md`.
- People are stored as salted hashes. Changing the salt unlinks all history.
- No screen shows a group smaller than `privacy.min_group_size` (5). It can be set
  higher and not lower: with less than five, or with something that is no whole
  number, the app and the jobs refuse to start and say so.
- Belief verdicts are shown by team and topic only. There is no per-person view
  and none should be added.
- The retention job deletes turns older than `privacy.retention_days`, except
  what a legal hold covers.
- Erasing one person: Admin, Privacy, asked for by one admin and approved by
  another. The `erasure` job carries it out at its next run. Which cases a
  person's questions became is kept by hash after the questions are gone, so
  this works past retention too. Cases opened before that was recorded cannot
  be placed; the result says how many there are.
